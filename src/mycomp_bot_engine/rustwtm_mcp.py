"""Dino-only adapter for the upstream RustWTM stdio MCP server.

Source: https://github.com/RustWTM/RustWTM/tree/v0.41.5
Release commit 7ca2956eb1549094f9887dbeb1669d38314d279d.
Use the verified upstream CLI, not a reimplementation of its Windows sampler.
No governor, service installation, process control, or other AI configuration.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

VERSION = "v0.41.5"
CLI_SHA256 = "fcb828dc4afec3bdfb663caffa78b890deb379e2bcd74f9c4f32b53a8e42a765"
ACTIONS = frozenset({"system_overview", "list_processes", "process_tree", "drives"})
MAX_TEXT = 48000


def validate(action: str, args: dict[str, Any]) -> dict[str, Any]:
    if action not in ACTIONS | {"status"}:
        raise ValueError("Unsupported RustWTM read-only action")
    allowed = {"list_processes": {"sort", "limit", "name"}, "process_tree": {"pid"}}.get(action, set())
    if not isinstance(args, dict) or set(args) - allowed:
        raise ValueError("Unexpected arguments for RustWTM action")
    if action == "list_processes":
        sort = args.get("sort", "cpu")
        limit = args.get("limit", 20)
        name = args.get("name", "")
        if sort not in ("cpu", "memory", "disk", "network"):
            raise ValueError("Unsupported sort")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer from 1 to 100")
        if not isinstance(name, str) or len(name) > 128 or any(ord(c)<32 for c in name):
            raise ValueError("Invalid process name filter")
        return {"sort": sort, "limit": limit, "name": name}
    if action == "process_tree":
        pid = args.get("pid")
        if type(pid) is not int or not 1 <= pid <= 0xFFFFFFFF:
            raise ValueError("A valid positive PID is required")
    return args


def verified_cli(data_dir: Path) -> Path:
    if os.name != "nt":
        raise FileNotFoundError("RustWTM is an optional Windows x64 tool")
    root = Path(data_dir).resolve()
    path = root / "optional-tools" / "rustwtm" / VERSION / "wtm.exe"
    if not path.is_file():
        raise FileNotFoundError("Optional verified RustWTM CLI is not installed")
    if path.resolve() != path or any(p.is_symlink() for p in (path, *path.parents) if p != root):
        raise PermissionError("RustWTM executable path must not redirect")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != CLI_SHA256:
            raise PermissionError("RustWTM executable digest does not match the reviewed release")
    return path


async def _invoke(path: Path, action: str, args: dict[str, Any]) -> dict[str, Any]:
    # Never accept executable paths or flags from a caller.
    # MCP SDK default environment excludes unrelated environment variables.
    parameters = StdioServerParameters(command=str(path), args=["mcp"], cwd=str(path.parent))
    async with asyncio.timeout(20):
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                info = await client.initialize()
                if info.serverInfo.name != "rustwtm" or info.serverInfo.version != VERSION.lstrip("v"):
                    raise RuntimeError("Unexpected RustWTM MCP identity")
                tools = await client.list_tools()
                catalog = {item.name for item in tools.tools}
                if catalog & {"end_process", "suspend_process", "resume_process", "set_priority", "efficiency_mode"}:
                    raise PermissionError("RustWTM unexpectedly exposed control tools")
                if action not in catalog:
                    raise RuntimeError("Requested upstream read-only tool is not available")
                response = await client.call_tool(action, args)
                if response.isError:
                    raise RuntimeError("Upstream RustWTM read failed")
                lines = [item.text for item in response.content if item.type == "text"]
                if not lines:
                    raise RuntimeError("RustWTM returned no text data")
                result = "\n".join(lines)
                if action == "system_overview":
                    # Hung-window titles may contain private document names.
                    result = "\n".join(line.split(' "', 1)[0] if line.startswith("NOT RESPONDING:") else line for line in result.splitlines())
                return {"available": True, "source": "RustWTM " + VERSION, "action": action,
                        "read_only": True, "text": result[:MAX_TEXT],
                        "truncated": len(result) > MAX_TEXT}


def run_rustwtm(data_dir: Path, action: str, arguments: dict[str, Any]) -> dict[str, Any]:
    args = validate(action, arguments)
    try:
        path = verified_cli(data_dir)
    except FileNotFoundError as error:
        if action != "status":
            raise
        return {"available": False, "read_only": True, "source": "RustWTM " + VERSION,
                "reason": str(error), "setup": "scripts/Install-RustWTM.ps1"}
    if action == "status":
        return {"available": True, "read_only": True, "source": "RustWTM " + VERSION,
                "actions": sorted(ACTIONS), "verified_sha256": CLI_SHA256}
    return asyncio.run(_invoke(path, action, args))
