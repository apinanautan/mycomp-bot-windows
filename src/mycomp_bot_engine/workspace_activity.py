"""Local, bounded workspace observation. No execution or authorization authority.

Only explicit workspace display opt-in exposes arbitrary shell code/output.
Existing job APIs and permission/queue decisions are unchanged. Scope is a
caller label, not proof of project identity. Never log auth context or secrets.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

_CURRENT = contextvars.ContextVar("workspace_call", default=None)
MASK = "[withheld: possible sensitive content]"
# Fail closed for the whole field, including code or output containing a
# credential marker. This is defense in depth, not a general secret detector.
SENSITIVE = re.compile(
    r"(?i)password|passwd|credential|authorization|bearer\s|cookie|"
    r"api.?key|access.?token|refresh.?token|id.?token|client.?secret|"
    r"relay.?key|tunnel.?secret|consent.?token|auth\.json|\.env\b|"
    r"private.?key|secret|-----BEGIN|[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}|"
    r"(?:https?|ssh)://[^/\s]+:[^/\s]+@|[?&](?:key|token|code|sig)="
)
ID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


def safe_text(value: Any, limit: int = 8000) -> str:
    if not isinstance(value, str):
        return ""
    if SENSITIVE.search(value):
        return MASK
    # No ANSI/control sequences in the UI or its clipboard.
    value = "".join(c for c in value if c in "\n\r\t" or ord(c) >= 32)
    return value if len(value) <= limit else value[:limit] + "\n[display truncated]"


def scope_from(metadata: Any) -> dict[str, Any]:
    w = metadata.get("workspace") if isinstance(metadata, dict) else None
    if not isinstance(w, dict):
        return {}
    out = {}
    story, part = w.get("story"), w.get("part")
    if w.get("workflow") == "cc5":
        fields = {"story": story, "actor": w.get("actor"), "step": w.get("step")}
        if all(isinstance(v, str) and ID.fullmatch(v) and not SENSITIVE.search(v)
               for v in fields.values()):
            out.update(workflow="cc5", **fields)
    elif (w.get("workflow") in (None, "iclone")
            and isinstance(story, str) and 0 < len(story) <= 128
            and not any(c in story for c in '/\\:*?"<>|\x00')
            and safe_text(story, 128) == story and type(part) is int and part > 0):
        out.update(story=story, part=part)
    for k in ("run_id", "task_id", "shot"):
        v = w.get(k)
        if isinstance(v, str) and ID.fullmatch(v) and not SENSITIVE.search(v):
            out[k] = v
    for k in ("label", "reason"):
        if isinstance(w.get(k), str):
            out[k] = safe_text(w[k], 300)
    # Explicit disclosure of non-sensitive workspace code, not a permission.
    out["display_safe"] = w.get("display_safe") is True
    return out


def _params(tool: str, a: dict[str, Any]) -> dict[str, Any]:
    p = {}
    for k in ("operation", "action", "tool", "execution", "dry_run", "allow_write", "method"):
        v = a.get(k)
        if type(v) is bool:
            p[k] = v
        elif isinstance(v, str):
            p[k] = safe_text(v, 120)
    if tool == "shell":
        exe = a.get("executable")
        if isinstance(exe, str):
            p["executable"] = safe_text(Path(exe).name, 200)
        p["argument_count"] = len(a.get("arguments") or []) if isinstance(a.get("arguments"), list) else 0
    if tool == "mouse":
        for k in ("x","y","vertical","horizontal","duration_seconds"):
            v=a.get(k)
            if type(v) in (int,float) and abs(v)<1000000:p[k]=v
        for k in ("from_point","to_point"):
            v=a.get(k)
            if isinstance(v,dict):p[k]={axis:v[axis] for axis in ("x","y") if type(v.get(axis)) in (int,float) and abs(v[axis])<1000000}
    if tool == "keyboard":
        if type(a.get("key_code")) is int:p["key_code"]=a["key_code"]
        p["text_supplied"]=isinstance(a.get("text"),str)
    if isinstance(a.get("steps"), list):
        p["step_count"] = len(a["steps"])
        if tool=="batch_execute":
            p["step_kinds"]=[safe_text(x.get("kind",""),40) for x in a["steps"][:12] if isinstance(x,dict)]
    return p


def observe_call(runtime, function, arguments, *, tool_name=None, batch_index=None, client_key=""):
    """Called inside the actual queue worker, after the existing admission gate.
    A skipped call never emits a fictitious command start.
    """
    tool = tool_name or function.__name__
    call_id = uuid.uuid4().hex
    scope = scope_from(arguments.get("metadata"))
    params = _params(tool, arguments)
    parent = _CURRENT.get()
    client_key = client_key or (parent.get("client_key", "") if parent else "")
    linkage = {}
    if batch_index is not None and parent:
        linkage = {"parent_call_id": parent["call_id"], "batch_index": batch_index}
    ctx = {"call_id": call_id, "tool": tool, "scope": scope, "parameters": params, "client_key": client_key, **linkage}
    if tool == "shell" and arguments.get("operation", "run") == "run" and scope.get("display_safe"):
        args = arguments.get("arguments") or []
        # Opt-in does not permit credential logging. Keep the actual argv
        # representation rather than pretending to reconstruct a shell string.
        raw = json.dumps([arguments.get("executable"), *args], ensure_ascii=False)
        cmd = safe_text(raw, 12000)
        ctx["command"] = cmd
        if cmd != MASK and "[display truncated]" not in cmd:
            ctx["fingerprint"] = hashlib.sha256(raw.encode()).hexdigest()
        else:
            # An opted-in command with unsafe or incomplete argv cannot make
            # its potentially unlabelled output safe to display.
            scope["display_safe"] = False
    token = _CURRENT.set(ctx)
    start = time.monotonic()

    def record(event, **fields):
        try:
            runtime._record(event, source="dino_mcp", call_id=call_id, tool=tool,
                            scope=scope, client_key=client_key, dry_run=arguments.get("dry_run") is True, **linkage, **fields)
        except Exception:
            # Observability must never alter execution or retry a real write.
            pass

    try:
        record("workspace_tool_started", parameters=params,
               command=ctx.get("command", ""), fingerprint=ctx.get("fingerprint", ""))
        result = function(**arguments)
        try:
            summary = {}
            if isinstance(result, dict):
                summary["status"] = safe_text(str(result.get("status", result.get("state", "returned"))), 80)
                summary["changed"] = result.get("changed") is True
                jid = result.get("task_id") or result.get("job_id")
                if isinstance(jid, str) and ID.fullmatch(jid):
                    summary["job_id"] = jid
                # Only expose real diagnostic inventory, not arbitrary tool bodies.
                if tool == "diagnostics":
                    rows = result.get("results", [])
                    if rows and isinstance(rows[0], dict):
                        row = rows[0]
                        summary["tools"] = [safe_text(t, 80) for t in row.get("tools", []) if isinstance(t, str)][:100]
                        cat = row.get("skill_catalog") or {}
                        summary["engine_version"] = safe_text(str(cat.get("version", "")), 80)
                if tool == "shell":
                    rows = [result] if "state" in result else result.get("results", [])
                    for row in rows[:1]:
                        if isinstance(row, dict):
                            item = row.get("result", row)
                            if isinstance(item, dict):
                                if type(item.get("exit_code")) is int:
                                    summary["exit_code"] = item["exit_code"]
                                    if item["exit_code"] != 0 and summary["status"] in {"completed", "finished"}:
                                        summary["status"] = "failed"
                                summary["job_state"] = safe_text(str(item.get("state", "")), 80)
                                if summary["job_state"] in {"cancelled", "timed_out", "failed", "interrupted"}:
                                    summary["status"] = summary["job_state"]
                                elif summary["status"] == "finished":
                                    summary["status"] = "completed"
            else:
                summary["status"] = "returned"
            record("workspace_tool_finished", duration_ms=round((time.monotonic()-start)*1000), **summary)
        except Exception as err:
            record("workspace_tool_finished", status="returned", observation_error=type(err).__name__, duration_ms=round((time.monotonic()-start)*1000))
        return result
    except BaseException as err:
        record("workspace_tool_finished", status="raised", error_type=type(err).__name__,
               duration_ms=round((time.monotonic()-start)*1000))
        raise
    finally:
        _CURRENT.reset(token)


def job_context() -> dict[str, Any]:
    ctx = _CURRENT.get()
    return {"workspace": dict(ctx)} if ctx else {}


def display_output(snapshot: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k in ("stdout", "stderr"):
        v = snapshot.get(k, "")
        # The prefix may contain the secret marker after the buffer rolls over.
        out[k] = "[withheld: source output truncated]" if snapshot.get(k+"_truncated") else safe_text(v, 8000)
    out["updated_at"] = time.time()
    return out
