"""Gen Image using the installed Tidmunz GPT Web relay only."""
from __future__ import annotations

import base64
import io
import json
import os
import re
import urllib.request
from pathlib import Path
from uuid import uuid4

from PIL import Image

MAX_RESPONSE = 34 * 1024 * 1024
RATIOS = {"1:1": "1024x1024", "16:9": "1792x1024", "9:16": "1024x1792"}

def _relay_root() -> str:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise RuntimeError("Tidmunz Studio Windows installation not found")
    p = Path(local)/"Tidmunz Studio"/"snapgen_data"/"chrome_relay.json"
    try:
        with p.open("rb") as f:
            cfg = json.loads(f.read(8193))
        n,key=cfg.get("port"),cfg.get("token")
        if type(n) is not int or not 1 <= n <= 65535 or not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}",key):
            raise ValueError
    except (OSError, ValueError, AttributeError):
        raise RuntimeError("Tidmunz GPT Web relay not configured") from None
    return f"http://127.0.0.1:{n}/{key}"

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def _relay_request(root, path, data, timeout, limit):
    req=urllib.request.Request(root+path, data=None if data is None else json.dumps(data,ensure_ascii=False).encode("utf-8"),
                               headers={"Content-Type":"application/json"})
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),_NoRedirect())
        with opener.open(req,timeout=timeout) as response:
            raw=response.read(limit+1)
        if len(raw)>limit:
            raise ValueError
        obj=json.loads(raw)
        if isinstance(obj,dict):
            return obj
    except urllib.error.HTTPError as exc:
        if data is not None:
            raise RuntimeError(f"GPT Web relay returned HTTP {exc.code}; not retried") from None
        raise RuntimeError("Tidmunz GPT Web health check failed") from None
    except (OSError, ValueError):
        pass
    raise RuntimeError("GPT Web relay did not return a valid result; not retried") from None

def run_gen_image(data_dir: Path, action: str, prompt: str | None, ratio: str) -> dict:
    try:
        root=_relay_root()
        health=_relay_request(root,"/v1/health",None,4,8192)
    except RuntimeError:
        if action=="status":
            return {"provider":"GPT Web via Tidmunz Studio","status":"relay_unavailable"}
        raise
    connected=health.get("engine")=="chrome" and health.get("connected") is True
    if action=="status":
        return {"provider":"GPT Web via Tidmunz Studio","status":"connected" if connected else "browser_not_connected",
                "generation_verified":False}
    if action!="generate" or not isinstance(prompt,str) or not 1<=len(prompt.strip())<=8000 or ratio not in RATIOS:
        raise ValueError("Supply a valid prompt and supported aspect ratio")
    if not connected:
        raise RuntimeError("Tidmunz Studio is not connected to GPT Web")
    answer=_relay_request(root,"/v1/images/generations",{"model":"gpt-image-1","n":1,"size":RATIOS[ratio],
          "aspect_ratio":ratio,"prompt":f"Create one image. Canvas {ratio}.\n\n"+prompt.strip()},180,MAX_RESPONSE)
    entries=answer.get("data")
    if answer.get("engine")!="chrome" or not isinstance(entries,list) or len(entries)!=1 or not isinstance(entries[0],dict):
        raise RuntimeError("No single image verified from GPT Web")
    try:
        contents=base64.b64decode(entries[0]["b64_json"],validate=True)
        with Image.open(io.BytesIO(contents)) as im:
            width,height=im.size
            fmt=im.format
            if fmt not in {"PNG","JPEG","WEBP"} or not 16<=width<=8192 or not 16<=height<=8192:
                raise ValueError
            im.verify()
    except (KeyError,TypeError,ValueError,OSError,Image.DecompressionBombError):
        raise RuntimeError("GPT Web did not return a valid image") from None
    dest=data_dir/"generated-images"
    if dest.resolve().parent!=data_dir.resolve() or dest.resolve().name!=dest.name:
        raise PermissionError("Image output must stay in MyComp Bot storage")
    dest.mkdir(exist_ok=True)
    name=uuid4().hex+{"PNG":".png","JPEG":".jpg","WEBP":".webp"}[fmt]
    path=dest/name
    with path.open("xb") as output:
        output.write(contents)
    return {"provider":"GPT Web via Tidmunz Studio","status":"generated","path":str(path),
            "requested_ratio":ratio,"width":width,"height":height,"bytes":path.stat().st_size}
