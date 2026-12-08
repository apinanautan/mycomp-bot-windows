"""iClone OpenPlugin loader for the fixed-operation Dino RLPy bridge."""
import importlib.util
import json
from pathlib import Path

rl_plugin_info = {"ap": "iClone", "ap_version": "8.0"}
_bridge = None
_root = None


def initialize_plugin():
    global _bridge, _root
    folder = Path(__file__).resolve().parent
    config = json.loads((folder / "bridge_config.json").read_text(encoding="utf-8"))
    if set(config) != {"runtime_root", "allow_write"} or not isinstance(config["allow_write"], bool):
        raise ValueError("invalid Dino Native Bridge local configuration")
    root = Path(config["runtime_root"])
    if not root.is_absolute() or root.name != "iclone-native" or root.parent.name != "runtime":
        raise ValueError("Dino Native Bridge requires a local runtime/iclone-native folder")
    spec = importlib.util.spec_from_file_location("dino_iclone_native", str(folder / "iclone_native.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    info = module.start(root, allow_write=config["allow_write"])
    _bridge, _root = module, root
    print("Dino Native Bridge ready (read/write=%s, PID=%s)" % (info["allow_write"], info["pid"]))


def uninitialize_plugin():
    global _bridge, _root
    if _bridge is not None:
        _bridge.stop(_root)
    _bridge = _root = None
