"""On-demand discovery, routing hints and explicit intent guard.

The original MCP schema, executor, permissions and project worksheet remain
authoritative. A returned command is not verified scene quality.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .schema import TOOL_NAMES

DIRECT_NAMES = frozenset(TOOL_NAMES) - {"find_tools", "call_tool", "ai_iclone"}
CLIENT_TYPES = ("ChatGPT", "Dot", "Codex", "Workspace Agent", "External Agent", "Unknown Client")
SHARED_IDS = {"openai-tunnel", "mycomp-bot-local-client", "local-owner"}
OPTIONAL_PROBES = {
    "iclone_native": {"action": "status"},
    "blender_mcp": {"operation": "status"},
    "rustwtm": {"action": "status"},
    "safe_hair": {"action": "status"},
    "gen_image": {"action": "status"},
}
INTENTS = {
    "file.read": ("filesystem", "batch_read"),
    "file.search": ("filesystem",),
    "browser.read": ("dom_cdp",),
    "iclone.inspect": ("iclone_native",),
    "iclone.selection": ("iclone_native",),
    "iclone.timeline": ("iclone_native",),
    "iclone.save": ("studio.central_work_standard",),
    "iclone.camera": ("studio.scene_command", "studio.central_work_standard"),
    "iclone.pose": ("studio.scene_command", "studio.central_work_standard"),
    "iclone.placement": ("studio.central_work_standard",),
    "blender.inspect": ("blender_mcp",),
    "system.inspect": ("rustwtm", "diagnostics"),
}
STUDIO_ACTIONS = {"iclone.save": "save_progress", "iclone.camera": "producer_next",
                  "iclone.pose": "producer_next", "iclone.placement": "producer_next"}
STUDIO_CATALOG_QUERIES = {"iclone.camera": "scene_command", "iclone.pose": "scene_command",
                          "iclone.save": "central_work_standard", "iclone.placement": "central_work_standard"}
GUI_INPUT = {"mouse", "keyboard", "accessibility", "windows_automation"}
UI_READ = {"status", "list_windows", "observe", "observe_summary", "observe_changes",
           "inspect_elements", "find_element", "wait_until"}
STORY_READ_OPS = {"scene", "actors", "cameras", "props", "cuts", "camera_lens",
                  "actor_rig", "camera_keys", "accupose_catalog", "accupose_ui", "pose_controls"}
STORY_NAMES = {"central_work_standard", "scene_command", "skill_info", "plugin_capabilities"}
MIN_LEVEL = {"mouse": "elevated", "keyboard": "elevated", "applescript": "elevated",
             "windows_automation": "full"}

def client_identity(token: Any, permission: str, claimed_type: str = "", display_name: str = "") -> dict:
    cid = getattr(token, "client_id", None)
    unique = isinstance(cid, str) and bool(cid) and cid not in SHARED_IDS
    key = hashlib.sha256(cid.encode("utf-8")).hexdigest() if unique else ""
    return {"client_type": "Unknown Client", "client_id": key[:24] or None,
            "identity_scope": "oauth_registration" if unique else "shared_or_local_channel",
            "claimed_type": claimed_type if claimed_type in CLIENT_TYPES else "Unknown Client",
            "display_name": display_name[:80], "type_verified": False, "display_name_verified": False,
            "owner_id": None, "owner_isolation_verified": False, "machine_id": None,
            "effective_permission": permission, "connection_status": "request_received",
            "learning_key": key, "delegation_available": False}

def workspace_intent(args: dict) -> str:
    metadata = args.get("metadata")
    w = metadata.get("workspace") if isinstance(metadata, dict) else None
    i = w.get("intent") if isinstance(w, dict) else None
    return i if isinstance(i, str) and i in INTENTS else ""

def guard(tool: str, args: dict, *, allow_dry_run: bool = True) -> dict | None:
    i = workspace_intent(args)
    if i not in STUDIO_ACTIONS or tool not in GUI_INPUT or (allow_dry_run and args.get("dry_run") is True):
        return None
    if tool == "accessibility" and args.get("action") in UI_READ and not args.get("steps"):
        return None
    w = args["metadata"]["workspace"]
    story, part = w.get("story"), w.get("part")
    if not isinstance(story, str) or not story.strip() or type(part) is not int or part < 1:
        return None
    return {"intent": i, "suggested_tool": "studio.central_work_standard",
            "parameters": {"story": story, "part": part, "action": STUDIO_ACTIONS[i]},
            "requires_existing_worksheet": True,
            "execution_route": "call_tool(query=..., arguments=exact scoped typed task, execute=True) or original gated Story Tools; no inferred authorization",
            "reason": "Explicit production intent requires the existing worksheet. Check runtime and approval; no GUI action executed."}

def history_stats(entries, key):
    if not key:
        return {}
    stats = {}
    for e in entries:
        if not isinstance(e, dict) or e.get("event") != "workspace_tool_finished" or e.get("client_key") != key:
            continue
        name, status = e.get("tool"), e.get("status")
        if not isinstance(name, str) or name not in DIRECT_NAMES or e.get("dry_run") is True:
            continue
        if status not in {"completed", "failed", "raised", "cancelled", "timed_out", "interrupted"}:
            continue
        x = stats.setdefault(name, {"returned_ok": 0, "failed": 0})
        x["returned_ok" if status == "completed" else "failed"] += 1
    return stats

# Language aliases are discovery hints, never authorization or a GUI guard.
# Unicode escapes keep the source portable across Windows shell code pages.
QUERY_ALIASES = {
    "file.read": ("read file", "\u0e2d\u0e48\u0e32\u0e19\u0e44\u0e1f\u0e25\u0e4c"),
    "file.search": ("find file", "\u0e04\u0e49\u0e19\u0e2b\u0e32\u0e44\u0e1f\u0e25\u0e4c"),
    "iclone.camera": ("camera motion", "camera edit", "adjust camera", "set camera", "\u0e1b\u0e23\u0e31\u0e1a\u0e01\u0e25\u0e49\u0e2d\u0e07", "\u0e08\u0e31\u0e14\u0e01\u0e25\u0e49\u0e2d\u0e07"),
    "iclone.pose": ("actor pose", "adjust pose", "set pose", "\u0e1b\u0e23\u0e31\u0e1a\u0e17\u0e48\u0e32", "\u0e08\u0e31\u0e14\u0e17\u0e48\u0e32"),
    "iclone.inspect": ("inspect scene", "\u0e2d\u0e48\u0e32\u0e19\u0e09\u0e32\u0e01"),
    "iclone.timeline": ("inspect timeline", "\u0e15\u0e23\u0e27\u0e08\u0e44\u0e17\u0e21\u0e4c\u0e44\u0e25\u0e19\u0e4c"),
    "iclone.save": ("save iclone", "save progress", "save project", "save_progress", "\u0e40\u0e0b\u0e1f\u0e07\u0e32\u0e19", "\u0e1a\u0e31\u0e19\u0e17\u0e36\u0e01\u0e07\u0e32\u0e19", "\u0e40\u0e0b\u0e1f iclone", "\u0e1a\u0e31\u0e19\u0e17\u0e36\u0e01 iclone"),
    "iclone.placement": ("actor placement", "\u0e27\u0e32\u0e07\u0e15\u0e31\u0e27\u0e25\u0e30\u0e04\u0e23"),
    "blender.inspect": ("inspect blender", "\u0e15\u0e23\u0e27\u0e08 blender"),
}

def infer_intent(query):
    q = query.casefold()
    matches = [i for i, aliases in QUERY_ALIASES.items() if any(a in q for a in aliases)]
    return matches[0] if len(matches) == 1 else ""

def probe_state(result):
    if result.get("status") != "completed":
        return "status_failed"
    rows = result.get("results")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return "status_unknown"
    # Only explicit adapter booleans count as evidence; no exit-0 readiness.
    r = rows[0]
    if r.get("available") is False or r.get("connected") is False or r.get("ready") is False:
        return "unavailable"
    if r.get("available") is True or r.get("connected") is True or r.get("ready") is True:
        return "status_reported_ready"
    return "status_unknown"

def worksheet_routes(data, scope):
    if not isinstance(data, dict) or data.get("action") != "producer_next":
        raise ValueError("Existing worksheet did not return a producer_next packet")
    if data.get("story") != scope.get("story") or data.get("part") != scope.get("part"):
        raise ValueError("Worksheet returned a different story or part")
    # Preserve actual gate outputs as data; no independent QA/approval.
    return {k: data.get(k) for k in ("story", "part", "status", "step", "next_required_step",
            "candidate_routes", "next_call", "whole_part_continuation", "current_blockers",
            "delivery_preflight_issues", "exact_shots", "instruction", "progress_key")}

def words(s):
    return set(re.findall(r"[\w.-]+", s.casefold()))

def discover(tools, query, intent, allows, shell_enabled, stats, limit):
    terms, q = words(query), query.strip().casefold()
    preferred = INTENTS.get(intent, ())
    out = []
    for t in tools:
        name = t.name
        if name not in DIRECT_NAMES or not allows(MIN_LEVEL.get(name, "normal")):
            continue
        if name == "shell" and not shell_enabled:
            continue
        desc = t.description or ""
        score = 100 - preferred.index(name)*5 if name in preferred else 0
        score += 60 if q == name.casefold() else 0
        score += 3 * len(terms & words(name + " " + desc))
        if (terms or preferred) and not score:
            continue
        if name in GUI_INPUT:
            score -= 2
        h = stats.get(name, {})
        tie = min(3, h.get("returned_ok", 0)) - min(3, h.get("failed", 0))
        out.append((score, tie, name, {"name": name, "description": desc,
            "input_schema": t.inputSchema, "registration": "live_mcp_schema",
            "runtime_status": "status_required" if name in OPTIONAL_PROBES else "registered_not_execution_proof",
            "probe": OPTIONAL_PROBES.get(name), "permission": "original_tool_checks_apply",
            "observed_transport_results": h, "qa_verified": False}))
    out.sort(key=lambda row: (-row[0], -row[1], row[2]))
    return [row[3] for row in out[:limit]]

def studio_args(name, params):
    # Candidate adapter deliberately read-only, no production approval here.
    if name not in STORY_NAMES or not isinstance(params, dict):
        raise ValueError("Unknown Studio route")
    if name == "central_work_standard":
        if set(params) - {"story", "part", "action", "shot", "detail"}:
            raise ValueError("Unreviewed worksheet fields")
        if params.get("action") not in {"inspect", "producer_next"}:
            raise PermissionError("Candidate supports worksheet reads only; use original gated production route")
        if not isinstance(params.get("story"), str) or not params["story"].strip() or type(params.get("part")) is not int or params["part"] < 1:
            raise ValueError("Exact story and positive part required")
    elif name == "scene_command":
        if set(params) - {"expected_scene", "ops", "timeout_ms", "dry_run"}:
            raise PermissionError("Candidate supports scene reads only")
        if not isinstance(params.get("expected_scene"), str) or not params["expected_scene"].strip():
            raise ValueError("Exact scene required")
        ops = params.get("ops")
        if not isinstance(ops, list) or not ops or not all(isinstance(x, str) and x in STORY_READ_OPS for x in ops):
            raise ValueError("Select reviewed scene read operations")
        if params.get("dry_run", True) is not True:
            raise PermissionError("Scene reads require dry_run=true")
        params = {**params, "dry_run": True}
    elif name == "skill_info":
        if set(params) - {"section"} or not isinstance(params.get("section", "index"), str):
            raise ValueError("Invalid skill section")
    elif params:
        raise ValueError("plugin_capabilities takes no parameters")
    return ["-B", "-X", "utf8", "mcp_server/server.py", "--cli", name,
            json.dumps(params, ensure_ascii=True, separators=(",", ":"))]

def catalog_rows(data, limit):
    if not isinstance(data, dict) or data.get("read_only") is not True or not isinstance(data.get("tools"), list):
        raise ValueError("Invalid Studio catalogue response")
    rows = []
    for r in data["tools"]:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or r["id"].startswith("source:"):
            continue
        rows.append({k: r.get(k) for k in ("id", "title", "category", "status", "mode", "command", "purpose")})
        rows[-1]["qa_verified"] = False
        rows[-1]["adapter_read_supported"] = r["id"].startswith("mcp:story:") and r["id"].split(":")[-1] in STORY_NAMES
        if len(rows) >= limit:
            break
    return rows


def default_studio_roots(roots):
    """Only fixed existing locations under the owner's allowed roots."""
    from pathlib import Path
    candidates = set()
    for r in roots:
        base = Path(r).resolve()
        for path in (base, base / "iClone Story Pipeline"):
            try:
                path = path.resolve(strict=True)
                if not path.is_relative_to(base):
                    continue
                if all((path / name).is_file() for name in
                       ("mcp_server/server.py", "mcp_server/batch_execution.py",
                        "scripts/workspace_tool_catalog.py", "AGENTS.md")):
                    candidates.add(path)
            except (OSError, RuntimeError):
                continue
    return sorted(candidates)

def exact_scope(story, part):
    if (not isinstance(story, str) or not 0 < len(story.strip()) <= 128 or
            story in (".", "..") or any(c in story for c in '/\\:*?"<>|\x00')
            or type(part) is not int or part < 1):
        raise ValueError("Exact existing story and positive part required")
    return {"story": story, "part": part}

def production_request(query, params, execute=False):
    """Translate one recognized task to the EXISTING gated Story Tools batch.

    Text is only a routing hint, not a source of object IDs, motion keys,
    scope, approval or permission. An actual mutation needs explicit typed
    arguments and execute=True. No arbitrary CLI, render or implicit retry.
    """
    intent = infer_intent(query)
    if execute and (re.search(r"\b(?:not|never|don't|do not)\s+(?:save|adjust|set|edit|create|move)\b", query.casefold())
                    or any(x in query for x in ("\u0e2b\u0e49\u0e32\u0e21", "\u0e2d\u0e22\u0e48\u0e32", "\u0e44\u0e21\u0e48\u0e15\u0e49\u0e2d\u0e07"))):
        raise ValueError("Negative or ambiguous task text is not an execution request")
    if intent not in STUDIO_ACTIONS:
        raise ValueError("No single supported production intent; use find_tools")
    if not isinstance(params, dict) or set(params) - {
        "story", "part", "shot", "expected_scene", "edits", "workspace"
    }:
        raise ValueError("Only reviewed production task fields are accepted")
    scope = exact_scope(params.get("story"), params.get("part"))
    extra = set(params) - {"story", "part", "workspace"}
    if intent == "iclone.save":
        if extra:
            raise ValueError("Progress save is exact-part only")
        item = {"action": "save_progress"}
    elif not params.get("edits"):
        if execute:
            raise ValueError("No typed edits supplied; read the worksheet and live IDs first")
        if extra:
            raise ValueError("Provide complete typed edits or just the exact part")
        return intent, {"action": "producer_next", **scope}
    else:
        if intent == "iclone.placement":
            raise ValueError("Placement uses the existing worksheet/registered actor placement tool")
        shot, scene, edits = params.get("shot"), params.get("expected_scene"), params.get("edits")
        if not isinstance(shot, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", shot):
            raise ValueError("One exact shot ID required")
        if not isinstance(scene, str) or not scene.strip() or len(scene)>512:
            raise ValueError("Exact expected scene title required")
        kinds = {"camera_create", "camera_set_keys"} if intent == "iclone.camera" else {"pose_set_keys", "pose_adjust_keys"}
        if not isinstance(edits, list) or not 1 <= len(edits) <= 12 or not all(
                isinstance(e, dict) and e.get("op") in kinds for e in edits):
            raise ValueError("One camera or pose operation family per scoped batch")
        item = {"action": "scene_command", "shot": shot, "edits": edits, "dry_run": False}
    batch = {"steps": [item], "dry_run": not execute}
    if intent != "iclone.save":
        batch["expected_scene"] = params["expected_scene"]
    result = {**scope, "action": "execute_batch", "batch": batch}
    if "workspace" in params:
        if not isinstance(params["workspace"], dict):
            raise ValueError("Invalid existing workspace receipt fields")
        result["workspace"] = params["workspace"]
    if len(json.dumps(result, ensure_ascii=True)) > 12000:
        raise ValueError("Task payload exceeds safe command bound; use existing Story Tools for larger batches")
    return intent, result

def production_argv(params):
    # Only the internal typed production_request builder can select this route.
    return ["-B", "-X", "utf8", "mcp_server/server.py", "--cli",
            "central_work_standard", json.dumps(params, ensure_ascii=True, separators=(",", ":"))]

def production_result(report, params):
    if not isinstance(report, dict) or report.get("story") != params["story"] or report.get("part") != params["part"] or report.get("action") != params["action"]:
        raise ValueError("Original worksheet result has wrong identity; do not retry")
    if params["action"] == "producer_next":
        return "read_only", True
    if params["batch"]["dry_run"]:
        ok = report.get("status") == "validated" and report.get("executed") == 0 and report.get("dry_run") is True
        return ("validated" if ok else "blocked_or_unverified"), ok
    steps = report.get("steps")
    planned = params["batch"]["steps"][0]
    if not (report.get("status") == "completed" and report.get("dry_run") is False
            and report.get("executed") == 1 and isinstance(steps, list) and len(steps)==1
            and isinstance(steps[0], dict)):
        return "blocked_or_unverified", False
    row = steps[0]
    if (row.get("status") != "completed" or row.get("action") != planned["action"]
            or row.get("shot", "") != planned.get("shot", "")):
        return "blocked_or_unverified", False
    result = row.get("result")
    if not isinstance(result, dict):
        return "blocked_or_unverified", False
    if planned["action"] == "save_progress":
        live = result.get("live")
        ok = (result.get("story") == params["story"] and result.get("part") == params["part"]
              and isinstance(live, dict) and live.get("verified") is True
              and live.get("status") in {"already_saved", "saved_progress"})
    else:
        gate, review = result.get("central_worksheet"), row.get("repair_check")
        ok = (result.get("status") == "ok" and isinstance(gate, dict) and isinstance(review, dict)
              and gate.get("story") == review.get("story") == params["story"]
              and gate.get("part") == review.get("part") == params["part"]
              and gate.get("shot") == planned["shot"] and review.get("scoped_verified") is True)
    return ("returned_reviewed_step" if ok else "blocked_or_unverified"), ok


def decode_result(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], dict):
        return raw[1]
    content = raw[0] if isinstance(raw, tuple) else raw
    if isinstance(content, (list, tuple)) and len(content) == 1 and hasattr(content[0], "text"):
        result = json.loads(content[0].text)
        if isinstance(result, dict):
            return result
    raise ValueError("No structured result; do not retry an uncertain action")
