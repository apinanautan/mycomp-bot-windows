"""Optional SAFE-Hair worker; local non-commercial research only."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from uuid import uuid4


RUNTIME_FILES = {
    "source": "SAFE-Hair/pyproject.toml",
    "checkpoint": "SAFE-Hair/checkpoints/safehair_hair20k.pt",
    "curl_bank": "SAFE-Hair/checkpoints/curl_bank.npz",
    "template": "SAFE-Hair/assets/usc_template.npz",
}
WINDOWS_PYTHON = ".venv/Scripts/python.exe"


def runtime_paths(data_dir: Path) -> dict[str, Path]:
    root = (data_dir / "safe-hair").resolve()
    if not root.is_relative_to(data_dir.resolve()):
        raise PermissionError("SAFE-Hair runtime must be inside MyComp Bot data")
    py = root / (WINDOWS_PYTHON if os.name == "nt" else ".venv/bin/python")
    return {"root": root, "python": py, **{key: root / name for key, name in RUNTIME_FILES.items()}}


def run_safe_hair(data_dir: Path, action: str, image: str | None = None,
                  research_only: bool = False) -> dict:
    paths = runtime_paths(data_dir)
    root = paths.pop("root")
    missing = [name for name, p in paths.items() if not p.is_file() or not p.stat().st_size]
    if action == "status":
        return {"status": "runtime_missing" if missing else "runtime_present_unverified",
                "missing": missing, "purpose": "non-commercial research only"}
    if action != "generate":
        raise ValueError("Unknown SAFE-Hair action")
    if not research_only:
        raise PermissionError("SAFE-Hair requires explicit non-commercial research scope")
    if missing:
        raise RuntimeError("SAFE-Hair runtime missing: " + ", ".join(missing))
    if not isinstance(image, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\.(?:png|jpe?g)", image, re.I):
        raise ValueError("Use a PNG/JPEG basename staged in SAFE-Hair input")
    inputs = root / "input"
    if inputs.resolve() != inputs:
        raise PermissionError("SAFE-Hair input cannot be a symlink")
    source = (inputs / image).resolve(strict=True)
    if source.parent != inputs or not source.is_file() or not 0 < source.stat().st_size <= 20 * 1024**2:
        raise ValueError("Input must be a staged image up to 20 MiB")
    with source.open("rb") as stream:
        magic = stream.read(8)
    png = source.suffix.lower() == ".png"
    if (png and magic != bytes.fromhex("89504e470d0a1a0a")) or (not png and not magic.startswith(bytes.fromhex("ffd8ff"))):
        raise ValueError("Input header does not match the image type")
    outputs = root / "output"
    if outputs.resolve() != outputs:
        raise PermissionError("SAFE-Hair output cannot be a symlink")
    job = outputs / uuid4().hex
    job.mkdir(parents=True, exist_ok=False)
    project = paths["source"].parent
    keys = {"SYSTEMROOT","WINDIR","SYSTEMDRIVE","USERPROFILE","HOME","APPDATA","LOCALAPPDATA",
            "TEMP","TMP","PATH","PATHEXT","COMSPEC"}
    env = {k:v for k,v in os.environ.items() if k.upper() in keys}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONNOUSERSITE="1")
    with (job/"inference.log").open("wb") as log:
        result = subprocess.run([str(paths["python"]), "-m", "safe_hair.infer_wild",
            "--ckpt", str(paths["checkpoint"]), "--image", str(source), "--out", str(job)],
            cwd=project, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            timeout=240, check=False)
    if result.returncode != 0:
        raise RuntimeError("SAFE-Hair inference failed; local job ID: "+job.name)
    meshes = [p.name for p in job.iterdir() if p.suffix.lower() in {".obj",".ply",".hair",".data"}
              and p.is_file() and not p.is_symlink() and p.stat().st_size > 0]
    if not meshes:
        raise RuntimeError("SAFE-Hair returned no 3D hair file; local job ID: "+job.name)
    return {"status":"generated","job_id":job.name,"files":sorted(meshes),"output_dir":str(job),
            "purpose":"non-commercial research only","cc5_imported":False}
