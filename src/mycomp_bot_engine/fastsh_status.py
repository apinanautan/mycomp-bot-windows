"""Discover the owner-staged fastsh binary without running it or granting permissions."""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

VERSION = "1.4.2"
SHA256 = "a4435c43490ac7dd9c8f8644166f06325aeccb93dbf196e2f2a34d83a495b134"
SIZE = 15497216


def fastsh_status(data_dir: Path, *, shell_enabled: bool, full_control: bool) -> dict:
    """Read only; no installation, execution, PATH changes, or separate MCP endpoint."""
    if os.name != "nt":
        return {"status": "unsupported_platform"}
    if not shell_enabled or not full_control:
        return {"status": "unavailable", "reason": "existing full-control shell permission required"}
    try:
        base = data_dir.resolve(strict=True)
        root = base / "fastsh"
        exe = root / "fastsh.exe"
        # Do not follow junctions/symlinks outside the owner-staged directory.
        if root.resolve(strict=True) != root or exe.resolve(strict=True) != exe:
            return {"status": "unverified_binary"}
        info = exe.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != SIZE:
            return {"status": "unverified_binary"}
        with exe.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != SHA256:
            return {"status": "unverified_binary"}
    except FileNotFoundError:
        return {"status": "not_installed"}
    except (OSError, RuntimeError):
        return {"status": "unreadable"}
    return {
        "status": "verified_binary", "version": VERSION, "executable": str(exe),
        "route": "shell", "usage": "Use explicit fastsh batch arguments only for independent authorized commands.",
        "limits": "Keep batch_read for file reads; sequential existing Python/CC5/iClone routes for scene changes. No raw external MCP, session daemon, global hooks, or permission changes. Binary verification is not a runtime benchmark.",
    }
