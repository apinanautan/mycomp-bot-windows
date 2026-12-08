"""Prepare an opt-in Dino preview without stopping the old app or changing connections."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from windows.app_update import install_managed_release, version_tuple


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-directory", type=Path,
                        default=Path(os.getenv("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "MyComp Bot")
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("MyComp Bot Windows preview requires Windows")
    if sys.version_info < (3, 11):
        parser.error("Python 3.11+ is required; use an installed Python 3.11+")
    if not args.data_directory.is_absolute():
        parser.error("data directory must be absolute")
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    version_tuple(version)
    data = args.data_directory.resolve()
    target = data / "versions" / ("v" + version)
    print("Preview source:", ROOT)
    print("Managed destination:", target)
    print("Existing settings and running processes will not be changed.")
    if args.plan:
        return
    logs = data / "updates"
    logs.mkdir(parents=True, exist_ok=True)
    with (logs / ("preview-" + version + ".log")).open("a", encoding="utf-8") as log:
        # sys._base_executable points at the installed interpreter, not a venv wrapper.
        installed = install_managed_release(ROOT, data, Path(sys._base_executable), log)
    launcher = installed / "Start MyComp Bot (Tray).bat"
    if not launcher.is_file():
        raise RuntimeError("Installed source is missing its normal launcher")
    print("Preview prepared:", installed)
    print("At a safe point, exit the old MyComp Bot from its tray, then run:")
    print(launcher)
    print("To return to the previous version, exit the preview and launch the older version folder.")
    print("Do not run both hosts simultaneously. No OAuth, Tunnel or Tailscale configuration was changed.")


if __name__ == "__main__":
    main()
