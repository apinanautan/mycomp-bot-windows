"""Typed, local iClone RLPy bridge. No arbitrary code, paths or remote listeners.

This module also runs inside iClone's embedded Python; keep it compatible with
Python 3.7 and import RLPy/PySide2 only when starting the in-app timer.
"""
import builtins
import json
import math
import os
import re
import time
import uuid
from pathlib import Path

PROTOCOL = 1
READ = frozenset(("status", "scene", "selection", "timeline", "list_objects", "inspect",
                  "camera_info", "light_info", "materials", "motion_info", "animation_keys", "motion_layer_keys"))
WRITE = frozenset(("select_object", "set_time", "activate_camera", "clone_camera",
                   "camera_set_lens", "camera_aim", "camera_switch_key",
                   "object_set_position", "light_set_multiplier", "motion_set_transition"))
KINDS = ("avatar", "prop", "camera", "light")
MAX_OBJECTS = 200
MAX_JSON = 1024 * 1024
FIELDS = {
    "status": (), "scene": (), "selection": (), "timeline": (),
    "list_objects": ("kind", "limit", "offset"),
    "inspect": ("kind", "name"), "camera_info": ("name", "seconds"),
    "light_info": ("name", "seconds"), "materials": ("kind", "name", "limit", "offset"),
    "motion_info": ("name", "component", "limit", "offset"),
    "animation_keys": ("kind", "name", "limit", "offset", "frames"),
    "motion_layer_keys": ("name", "clip_index", "limit", "offset"),
    "select_object": ("kind", "name"), "set_time": ("seconds",),
    "activate_camera": ("name",), "clone_camera": ("name", "new_name"),
    "camera_set_lens": ("name", "seconds", "focal_length_mm"),
    "camera_aim": ("name", "seconds", "position_cm", "target_cm"),
    "camera_switch_key": ("name", "seconds"),
    "object_set_position": ("kind", "name", "seconds", "position_cm"),
    "light_set_multiplier": ("name", "seconds", "multiplier"),
    "motion_set_transition": ("name", "component", "clip_index", "transition_seconds"),
}
ID_RE = re.compile(r"[0-9a-f]{32}\Z")


def _number(value, low, high, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError("%s must be a finite number between %s and %s" % (name, low, high))
    return float(value)


def _integer(value, low, high, name):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError("%s must be an integer between %s and %s" % (name, low, high))
    return value


def _name(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 250 or any(ord(c) < 32 for c in value):
        raise ValueError("exact nonempty object name required (max 250 characters)")
    return value


def validate(action, args):
    if not isinstance(action, str) or action not in FIELDS or not isinstance(args, dict):
        raise ValueError("unsupported iClone action")
    if set(args) - set(FIELDS[action]):
        raise ValueError("unexpected parameters for " + action)
    out = dict(args)
    if "kind" in FIELDS[action]:
        if out.get("kind") not in KINDS:
            raise ValueError("kind must be avatar, prop, camera or light")
    for key in ("name", "new_name"):
        if key in FIELDS[action]:
            out[key] = _name(out.get(key))
    if "seconds" in FIELDS[action]:
        out["seconds"] = _number(out["seconds"], 0, 86400, "seconds") if out.get("seconds") is not None else None
        if action in WRITE and out["seconds"] is None:
            raise ValueError("write action requires explicit seconds")
    if "limit" in FIELDS[action]:
        out["limit"] = _integer(out.get("limit", 50), 1, MAX_OBJECTS, "limit")
        out["offset"] = _integer(out.get("offset", 0), 0, 1000000, "offset")
    if action in ("animation_keys", "motion_layer_keys") and out["limit"] > 50:
        raise ValueError("animation key page limit is 50")
    if action == "animation_keys":
        frames = out.get("frames", [])
        if not isinstance(frames, list) or len(frames) > 32:
            raise ValueError("frames must be a list of at most 32 frame indices")
        frames = [_integer(f, 0, 10000000, "frame") for f in frames]
        if len(set(frames)) != len(frames):
            raise ValueError("duplicate frame indices")
        out["frames"] = frames
    for field in ("position_cm", "target_cm"):
        if field in FIELDS[action]:
            value = out.get(field)
            if not isinstance(value, list) or len(value) != 3:
                raise ValueError(field + " must contain exactly 3 coordinates")
            out[field] = [_number(x, -1000000, 1000000, field) for x in value]
    if action == "camera_aim" and sum((x-y)**2 for x,y in zip(out["position_cm"], out["target_cm"])) < 0.000001:
        raise ValueError("camera and target positions must differ")
    if "focal_length_mm" in FIELDS[action]:
        out["focal_length_mm"] = _number(out.get("focal_length_mm"), 2.5, 3500, "focal_length_mm")
    if "multiplier" in FIELDS[action]:
        out["multiplier"] = _number(out.get("multiplier"), 0, 100, "multiplier")
    if "component" in FIELDS[action]:
        out["component"] = out.get("component", "body")
        if out["component"] not in ("body", "face", "viseme"):
            raise ValueError("component must be body, face or viseme")
    if "clip_index" in FIELDS[action]:
        out["clip_index"] = _integer(out.get("clip_index"), 0, 100000, "clip_index")
    if "transition_seconds" in FIELDS[action]:
        out["transition_seconds"] = _number(out.get("transition_seconds"), 0, 60, "transition_seconds")
    return out


def _atomic(path, value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(data) > MAX_JSON:
        raise ValueError("iClone response exceeds the bounded JSON size")
    temporary = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_bytes(data)
        os.replace(str(temporary), str(path))
    finally:
        if temporary.exists():
            temporary.unlink()


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_JSON:
        raise ValueError("invalid or oversized bridge JSON")
    with path.open("rb") as handle:
        data = handle.read(MAX_JSON + 1)
    if len(data) > MAX_JSON:
        raise ValueError("oversized bridge JSON")
    return json.loads(data.decode("utf-8"))


class NativeBridgeError(RuntimeError):
    """A request may already have been applied; never automatically replay."""


def _ready(root):
    try:
        state = _read(root / "ready.json")
        stamp = state.get("heartbeat", 0)
        if (state.get("protocol") != PROTOCOL or not ID_RE.fullmatch(str(state.get("session", "")))
                or not isinstance(state.get("pid"), int) or state["pid"] <= 0
                or not isinstance(stamp, (int, float)) or not 0 <= time.time() - stamp <= 12):
            raise ValueError("stale or incompatible heartbeat")
        return state
    except (OSError, ValueError, TypeError, AttributeError):
        raise ConnectionError("Native iClone bridge is not ready; load the trusted OpenPlugin and check its heartbeat")


def request(root, action, args, timeout=15, allow_write=False, expected_session=None):
    """Called by the policy-checked Dino tool. Root is server-owned, never user-supplied."""
    args = validate(action, args)
    timeout = _number(timeout, 0.5, 60, "timeout_seconds")
    root = Path(root).resolve()
    if (root.parent / "ui-stop-request.json").exists():
        raise PermissionError("owner stopped desktop control")
    state = _ready(root)
    mutating = action in WRITE
    if mutating and (allow_write is not True or not state.get("allow_write")
                     or expected_session != state["session"]):
        raise PermissionError("native write requires allow_write=true, an enabled in-app bridge, and the current session ID")
    for dirname in ("requests", "responses"):
        d = root / dirname
        if not d.is_dir() or d.is_symlink() or d.resolve().parent != root:
            raise ConnectionError("native bridge directory is unavailable")
    # Never accept paths, scripts, Python expressions or request IDs from the caller.
    rid = uuid.uuid4().hex
    req = root / "requests" / (rid + ".json")
    res = root / "responses" / (rid + ".json")
    _atomic(req, {"protocol": PROTOCOL, "id": rid, "session": state["session"], "action": action,
                  "arguments": args, "allow_write": bool(mutating and allow_write), "expires": time.time() + timeout})
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if res.is_file():
                value = _read(res)
                if value.get("id") != rid or value.get("session") != state["session"] or value.get("protocol") != PROTOCOL:
                    raise NativeBridgeError("response identity mismatch; inspect state before retrying")
                if not value.get("ok"):
                    raise NativeBridgeError(str(value.get("error", "iClone action failed")))
                return {"session": state["session"], "pid": state["pid"], "action": action, "write_enabled": bool(state.get("allow_write")), "data": value["data"]}
            time.sleep(0.05)
        raise NativeBridgeError("native iClone request timed out; it may have executed. Inspect state before retrying")
    finally:
        for path in (req, res):
            try:
                path.unlink()
            except FileNotFoundError:
                pass


def _rows(rl, kind):
    if kind == "avatar":
        return list(rl.RScene.GetAvatars())
    if kind == "prop":
        return list(rl.RScene.GetProps())
    if kind == "camera":
        return list(rl.RScene.GetCameras())
    if kind == "light":
        return list(rl.RScene.FindObjects(rl.EObjectType_Light))
    raise ValueError("unknown object kind")


def _object(rl, kind, name):
    found = [obj for obj in _rows(rl, kind) if obj.GetName() == name]
    if len(found) != 1:
        raise ValueError("expected one exact %s named %r; found %s" % (kind, name, len(found)))
    return found[0]


def _summary(obj):
    return {"name": obj.GetName(), "type": type(obj).__name__}


def _vector(v, axes="xyz"):
    return [float(getattr(v, k)) for k in axes]


def _transform(tr):
    return {"position_cm": _vector(tr.T()), "rotation_quaternion_xyzw": _vector(tr.R(), "xyzw"),
            "scale": _vector(tr.S())}


def _seconds(t):
    return float(t.ToFloat()) / 6000.0


def _time(rl, seconds):
    return rl.RGlobal.GetTime() if seconds is None else rl.RTime.FromValue(int(round(seconds * 6000)))


def _frame_index(rl, t):
    fps = rl.RGlobal.GetFps()
    if hasattr(rl, "GetFrameIndex"):
        return int(rl.GetFrameIndex(t, fps))
    if hasattr(fps, "GetFrameIndex"):
        return int(fps.GetFrameIndex(t))
    return int(rl.RTime.GetFrameIndex(t, fps))


def _frame_time(rl, frame):
    # iClone 8's native RFps conversion, including fractional project rates.
    fps = rl.RGlobal.GetFps()
    if hasattr(rl, "IndexedFrameTime"):
        t = rl.IndexedFrameTime(frame, fps)
    else:
        t = fps.IndexedFrameTime(frame)
    if _frame_index(rl, t) != frame:
        raise RuntimeError("native frame conversion did not round-trip")
    if _seconds(t) < 0 or _seconds(t) > _seconds(rl.RGlobal.GetProjectLength()) + 1.0/6000:
        raise ValueError("frame outside current project")
    return t


def _timeline(rl):
    g = rl.RGlobal
    fps = g.GetFps()
    now = g.GetTime()
    if hasattr(rl, "GetFrameIndex"):
        frame_index = lambda t: int(rl.GetFrameIndex(t, fps))
    elif hasattr(fps, "GetFrameIndex"):
        frame_index = lambda t: int(fps.GetFrameIndex(t))
    else:
        frame_index = lambda t: int(rl.RTime.GetFrameIndex(t, fps))
    # iClone 8 returns RFps, not an int. Derive the rate over a long interval
    # to preserve fractional project rates without assuming 60 fps.
    rate = (frame_index(_time(rl, 1000)) - frame_index(_time(rl, 0))) / 1000.0
    if hasattr(fps, "ToDouble"):
        try:
            candidate = float(fps.ToDouble())
            if math.isfinite(candidate) and candidate > 0 and abs(candidate-rate) <= 0.0011:
                rate = candidate
        except (TypeError, RuntimeError, ValueError, OverflowError):
            pass
    return {"seconds": _seconds(now), "frame": frame_index(now), "fps": rate,
            "start_seconds": _seconds(g.GetStartTime()), "end_seconds": _seconds(g.GetEndTime()),
            "project_seconds": _seconds(g.GetProjectLength())}


def _check_time(rl, seconds):
    if seconds > _seconds(rl.RGlobal.GetProjectLength()) + 0.001:
        raise ValueError("time exceeds current project duration")


def _page(items, args):
    offset, limit = args["offset"], args["limit"]
    return {"total": len(items), "offset": offset, "items": items[offset:offset+limit],
            "has_more": offset+limit < len(items)}


def _qmul(a, b):
    x, y, z, w = a
    X, Y, Z, W = b
    return (w*X+x*W+y*Z-z*Y, w*Y-x*Z+y*W+z*X, w*Z+x*Y-y*X+z*W, w*W-x*X-y*Y-z*Z)


def _aim(position, target):
    dx, dy, dz = (target[i]-position[i] for i in range(3))
    yaw, pitch = math.atan2(-dx, dy), math.atan2(dz, math.hypot(dx, dy))
    r = math.sqrt(0.5)
    return _qmul((0, 0, math.sin(yaw/2), math.cos(yaw/2)),
                 _qmul((math.sin(pitch/2), 0, 0, math.cos(pitch/2)), (r, 0, 0, r)))


def _clip_component(rl, args):
    a = _object(rl, "avatar", args["name"])
    method = {"body": "GetSkeletonComponent", "face": "GetFaceComponent",
              "viseme": "GetVisemeComponent"}[args["component"]]
    comp = getattr(a, method)()
    if not comp:
        raise ValueError("requested animation component is unavailable")
    return comp


def _require_success(rl, value):
    if value is False or (value is not None and value == rl.RStatus.Failure):
        raise RuntimeError("RLPy reported failure")


def _animation_key_page(rl, ctl, a, clip=None):
    if not ctl:
        raise ValueError("transform controller unavailable")
    count = int(ctl.GetKeyCount())
    if count < 0:
        raise RuntimeError("invalid native key count")
    keys = []
    for index in range(a["offset"], min(count, a["offset"]+a["limit"])):
        key = rl.RTransformKey()
        _require_success(rl, ctl.GetTransformKeyAt(index, key))
        t = key.GetTime()
        scene_time = clip.ClipTimeToSceneTime(t) if clip is not None else t
        row = {"index": index, "seconds": _seconds(t),
               "scene_seconds": _seconds(scene_time), "scene_frame": _frame_index(rl, scene_time),
               "transform": _transform(key.GetTransform())}
        if hasattr(key, "GetTransitionType"):
            row["transition_type"] = str(key.GetTransitionType())
        if hasattr(key, "GetTransitionStrength"):
            row["transition_strength"] = float(key.GetTransitionStrength())
        keys.append(row)
    return {"total": count, "offset": a["offset"], "items": keys,
            "has_more": a["offset"]+a["limit"] < count,
            "time_domain": "clip" if clip is not None else "scene"}


def _clip_metrics(rl, clip, row):
    # Optional documented read APIs can differ by animation component/version.
    unavailable = []
    for field, method in (("clip_length_seconds", "GetClipLength"),
                          ("reported_length_seconds", "GetLength"),
                          ("last_key_time_seconds", "GetLastKeyTime")):
        try:
            row[field] = _seconds(getattr(clip, method)())
        except (AttributeError, TypeError, RuntimeError, ValueError):
            unavailable.append(field)
    try:
        t = clip.ClipTimeToSceneTime(_time(rl, 0))
        row["clip_zero_scene_seconds"] = _seconds(t)
        row["clip_zero_scene_frame"] = _frame_index(rl, t)
    except (AttributeError, TypeError, RuntimeError, ValueError):
        unavailable.append("clip_zero_scene_seconds")
    for field, method in (("speed", "GetSpeed"), ("loop_count", "GetLoopCount"),
                          ("start_offset_seconds", "GetStartOffset")):
        try:
            value = getattr(clip, method)()
            row[field] = (_seconds(value) if field == "start_offset_seconds"
                          else int(value) if field == "loop_count" else float(value))
            if not math.isfinite(row[field]):
                raise ValueError("nonfinite clip metadata")
        except (AttributeError, TypeError, RuntimeError, ValueError, OverflowError):
            row.pop(field, None)
            unavailable.append(field)
    row["unavailable_fields"] = unavailable


def dispatch(rl, action, args):
    """Fixed operations on the iClone main thread. No caller code is executed."""
    a = validate(action, args)
    scene, g = rl.RScene, rl.RGlobal
    if action == "status":
        return {"api": "RLPy", "protocol": PROTOCOL, "actions": sorted(FIELDS)}
    if action == "timeline":
        return _timeline(rl)
    if action == "selection":
        return {"items": [_summary(x) for x in scene.GetSelectedObjects()][:MAX_OBJECTS]}
    if action == "scene":
        current = scene.GetCurrentCamera()
        return {"counts": {k: len(_rows(rl, k)) for k in KINDS},
                "current_camera": current.GetName() if current else None, "timeline": _timeline(rl)}
    if action == "list_objects":
        return _page([_summary(x) for x in _rows(rl, a["kind"])], a)
    if action == "inspect":
        obj = _object(rl, a["kind"], a["name"])
        result = _summary(obj)
        result["world_transform"] = _transform(obj.WorldTransform())
        return result
    if action in ("camera_info", "light_info"):
        obj = _object(rl, "camera" if action == "camera_info" else "light", a["name"])
        t = _time(rl, a["seconds"])
        result = _summary(obj)
        tr = rl.RTransform()
        _require_success(rl, obj.GetControl("Transform").GetValue(t, tr))
        result["local_transform"] = _transform(tr)
        result["seconds"] = _seconds(t)
        if action == "camera_info":
            result["focal_length_mm"] = float(obj.GetFocalLength(t))
        elif hasattr(obj, "GetMultiplier"):
            result["multiplier"] = float(obj.GetMultiplier())
            result["multiplier_seconds"] = _seconds(g.GetTime())
        else:
            result["multiplier"] = None
        return result
    if action == "animation_keys":
        obj = _object(rl, a["kind"], a["name"])
        ctl = obj.GetControl("Transform")
        times = [(frame, _frame_time(rl, frame)) for frame in a["frames"]]
        result = _animation_key_page(rl, ctl, a)
        samples = []
        for frame, t in times:
            tr = rl.RTransform()
            _require_success(rl, ctl.GetValue(t, tr))
            sample = {"scene_frame": frame, "seconds": _seconds(t), "local_transform": _transform(tr)}
            if a["kind"] == "camera":
                sample["focal_length_mm"] = float(obj.GetFocalLength(t))
            samples.append(sample)
        result.update(name=a["name"], kind=a["kind"], samples=samples,
                      fps=_timeline(rl)["fps"], changed=False,
                      note="Object transform track, not evaluated bone pose; no playhead movement.")
        return result
    if action == "motion_layer_keys":
        avatar = _object(rl, "avatar", a["name"])
        comp = avatar.GetSkeletonComponent()
        if not comp or a["clip_index"] >= int(comp.GetClipCount()):
            raise ValueError("body clip index out of range")
        clip = comp.GetClip(a["clip_index"])
        bone = comp.GetRootBone()
        if not clip or not bone:
            raise ValueError("body clip or root bone unavailable")
        ctl = clip.GetControl("Layer", bone)
        if not ctl:
            return {"available": False, "name": a["name"], "clip_index": a["clip_index"],
                    "reason": "root motion layer controller unavailable; not evidence of zero animation"}
        result = _animation_key_page(rl, ctl, a, clip=clip)
        result.update(available=True, name=a["name"], clip_index=a["clip_index"],
                      bone=bone.GetName(), changed=False,
                      note="Root-bone motion layer only, not final IK/FK pose or full body clip.")
        return result
    if action == "materials":
        obj = _object(rl, a["kind"], a["name"])
        comp = obj.GetMaterialComponent()
        if not comp:
            raise ValueError("object has no material component")
        rows = [{"mesh": str(mesh), "material": str(mat)} for mesh in obj.GetMeshNames()
                for mat in comp.GetMaterialNames(mesh)]
        return _page(rows, a)
    if action == "motion_info":
        comp = _clip_component(rl, a)
        count = int(comp.GetClipCount())
        items = []
        for index in range(a["offset"], min(count, a["offset"]+a["limit"])):
            clip = comp.GetClip(index)
            row = {"index": index, "type": type(clip).__name__}
            if hasattr(clip, "GetTransitionRange"):
                row["transition_seconds"] = _seconds(clip.GetTransitionRange())
            _clip_metrics(rl, clip, row)
            items.append(row)
        return {"total": count, "offset": a["offset"], "items": items,
                "has_more": a["offset"]+a["limit"] < count}
    # Mutations require a separately validated current-session permission at the worker.
    if "seconds" in a:
        _check_time(rl, a["seconds"])
    if action == "set_time":
        _require_success(rl, g.SetTime(_time(rl, a["seconds"])))
        return _timeline(rl)
    if action == "select_object":
        obj = _object(rl, a["kind"], a["name"])
        _require_success(rl, scene.SelectObject(obj))
        return {"selected": [_summary(x) for x in scene.GetSelectedObjects()]}
    if action == "motion_set_transition":
        comp = _clip_component(rl, a)
        if a["clip_index"] >= comp.GetClipCount():
            raise ValueError("clip index outside current animation component")
        clip = comp.GetClip(a["clip_index"])
        _require_success(rl, clip.SetTransitionRange(_time(rl, a["transition_seconds"])))
        return {"index": a["clip_index"], "transition_seconds": _seconds(clip.GetTransitionRange())}
    if action == "object_set_position":
        obj = _object(rl, a["kind"], a["name"])
    elif action == "light_set_multiplier":
        obj = _object(rl, "light", a["name"])
    else:
        obj = _object(rl, "camera", a["name"])
    if action == "activate_camera":
        _require_success(rl, scene.SetCurrentCamera(obj))
        current = scene.GetCurrentCamera()
        if not current or current.GetName() != a["name"]:
            raise RuntimeError("active camera readback did not match")
        return {"current_camera": current.GetName()}
    if action == "clone_camera":
        if obj.GetName() == "Preview Camera":
            raise ValueError("choose an existing scene camera, not Preview Camera")
        if any(c.GetName() == a["new_name"] for c in _rows(rl, "camera")):
            raise ValueError("camera name already exists")
        clone = obj.Clone()
        if not clone:
            raise RuntimeError("camera clone failed")
        _require_success(rl, clone.SetName(a["new_name"]))
        return _summary(_object(rl, "camera", a["new_name"]))
    t = _time(rl, a["seconds"])
    if action == "camera_set_lens":
        _require_success(rl, obj.SetFocalLength(t, a["focal_length_mm"]))
        actual = float(obj.GetFocalLength(t))
        if abs(actual-a["focal_length_mm"]) > 0.05:
            raise RuntimeError("lens readback did not match")
        return {"name": a["name"], "seconds": a["seconds"], "focal_length_mm": actual}
    if action == "camera_switch_key":
        _require_success(rl, scene.AddSwitchCameraKey(t, obj))
        return {"name": a["name"], "seconds": a["seconds"], "switch_frames": list(scene.GetSwitchCameraFrameIndexs(g.GetFps()))[:MAX_OBJECTS]}
    if action == "light_set_multiplier":
        _require_success(rl, obj.SetMultiplier(t, a["multiplier"]))
        current_time = _seconds(g.GetTime())
        current_value = float(obj.GetMultiplier()) if hasattr(obj, "GetMultiplier") else None
        at_key = abs(current_time-a["seconds"]) < 0.0001 and current_value is not None
        if at_key and abs(current_value-a["multiplier"]) > 0.001:
            raise RuntimeError("light multiplier readback did not match")
        return {"name": a["name"], "key_seconds": a["seconds"], "requested_multiplier": a["multiplier"],
                "current_multiplier": current_value, "multiplier_seconds": current_time, "verified_at_key": at_key}
    if action in ("camera_aim", "object_set_position"):
        ctl = obj.GetControl("Transform")
        tr = rl.RTransform()
        _require_success(rl, ctl.GetValue(t, tr))
        tr.T().x, tr.T().y, tr.T().z = a["position_cm"]
        if action == "camera_aim":
            tr.R().x, tr.R().y, tr.R().z, tr.R().w = _aim(a["position_cm"], a["target_cm"])
        _require_success(rl, ctl.SetValue(t, tr))
        obj.Update()
        verify = rl.RTransform()
        _require_success(rl, ctl.GetValue(t, verify))
        observed = _transform(verify)
        if any(not math.isfinite(x) or abs(x-y) > 0.01
               for x,y in zip(observed["position_cm"], a["position_cm"])):
            raise RuntimeError("transform position readback did not match")
        if action == "camera_aim":
            desired = _aim(a["position_cm"], a["target_cm"])
            actual = observed["rotation_quaternion_xyzw"]
            norm = math.sqrt(sum(x*x for x in actual))
            if not math.isfinite(norm) or norm < 1e-8 or abs(sum(x*y for x,y in zip(actual, desired))/norm) < 0.99999:
                raise RuntimeError("camera rotation readback did not match")
        return {"name": a["name"], "seconds": a["seconds"], "local_transform": observed,
                "verified_at_key": True}
    raise ValueError("unsupported action")


def start(root, allow_write=False):
    """Install a trusted timer in iClone once. Explicit local opt-in for writes."""
    import RLPy
    from PySide2 import QtCore, QtWidgets
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    incoming, outgoing = root / "requests", root / "responses"
    for d in (incoming, outgoing):
        d.mkdir(exist_ok=True)
        if d.is_symlink() or d.resolve().parent != root:
            raise ValueError("unsafe native bridge directory")
    try:
        active = _ready(root)
    except ConnectionError:
        active = None
    if active and active["pid"] != os.getpid():
        raise RuntimeError("another iClone process already owns the native bridge")
    session = uuid.uuid4().hex
    enabled = allow_write is True
    timers = getattr(builtins, "_dino_native_timers", {})
    old = timers.get(str(root))
    if old:
        old.stop()
    last_heartbeat = [0.0]
    busy = [False]

    def heartbeat():
        now = time.time()
        if now-last_heartbeat[0] >= 1:
            _atomic(root / "ready.json", {"protocol": PROTOCOL, "session": session,
                    "pid": os.getpid(), "heartbeat": now, "allow_write": enabled})
            last_heartbeat[0] = now

    def tick():
        if busy[0]:
            return
        heartbeat()
        if getattr(builtins, "_ic8_job_running", False) or (root.parent / "ui-stop-request.json").exists():
            return
        app = QtWidgets.QApplication.instance()
        if app is None or app.activeModalWidget() is not None:
            return
        for w in app.topLevelWidgets():
            if w.isVisible() and (isinstance(w, QtWidgets.QProgressDialog)
                    or "progressdlg" in w.metaObject().className().lower()):
                return
        paths = sorted(p for p in incoming.glob("*.json") if ID_RE.fullmatch(p.stem))
        if not paths:
            return
        path = paths[0]
        rid = path.stem
        if not ID_RE.fullmatch(rid):
            return
        busy[0] = True
        builtins._ic8_job_running = True
        try:
            response = {"protocol": PROTOCOL, "id": rid, "session": session}
            try:
                req = _read(path)
                if (req.get("id") != rid or req.get("session") != session
                        or req.get("protocol") != PROTOCOL
                        or not time.time() <= req.get("expires", 0) <= time.time()+65):
                    raise ValueError("stale, expired or incompatible native request")
                action = req.get("action")
                if action in WRITE and (not enabled or req.get("allow_write") is not True):
                    raise PermissionError("native bridge is read-only")
                if (root.parent / "ui-stop-request.json").exists():
                    raise PermissionError("owner stopped desktop control")
                result = dispatch(RLPy, action, req.get("arguments"))
                response.update(ok=True, data=result)
            except Exception as exc:
                response.update(ok=False, error=str(exc)[:2000])
            _atomic(outgoing / (rid + ".json"), response)
        finally:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            busy[0] = False
            builtins._ic8_job_running = False

    timer = QtCore.QTimer()
    timer.timeout.connect(tick)
    timers[str(root)] = timer
    builtins._dino_native_timers = timers
    heartbeat()
    timer.start(200)
    return {"session": session, "pid": os.getpid(), "allow_write": enabled}

def stop(root):
    """Stop only this process's native timer, never the existing iClone watcher."""
    root = Path(root).resolve()
    timers = getattr(builtins, "_dino_native_timers", {})
    timer = timers.pop(str(root), None)
    if timer is not None:
        timer.stop()
        try:
            ready = _read(root / "ready.json")
            if ready.get("pid") == os.getpid():
                (root / "ready.json").unlink()
        except (OSError, ValueError, AttributeError):
            pass
