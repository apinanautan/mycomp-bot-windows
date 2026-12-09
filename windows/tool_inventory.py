"""Read-only inventory of this installed Dino build; no new MCP permissions."""
from __future__ import annotations

import ast
import hashlib
import http.client
import json
from pathlib import Path
import queue
import re
import stat
import threading
import time
import webbrowser

NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
DETAILS = {
    "api": "เรียก HTTP API ตามสิทธิ์และนโยบายเครือข่าย",
    "shell": "เรียกคำสั่งในเครื่องตามรายการและสิทธิ์ที่อนุญาต",
    "dom_cdp": "ควบคุมเบราว์เซอร์ผ่าน DevTools",
    "applescript": "เครื่องมือ macOS ไม่รองรับบน Windows",
    "accessibility": "อ่านและควบคุมหน้าต่างด้วย Windows UI Automation",
    "keyboard": "ควบคุมแป้นพิมพ์ตามสิทธิ์",
    "mouse": "ควบคุมเมาส์ตามสิทธิ์",
    "vision": "จับภาพและตรวจสอบหน้าจอ",
    "filesystem": "อ่านและจัดการไฟล์ในพื้นที่ที่อนุญาต",
    "batch_read": "อ่านหลายไฟล์พร้อมกัน",
    "batch_execute": "รวมคำสั่งที่ผ่านการตรวจสิทธิ์",
    "diagnostics": "ตรวจรายชื่อ MCP และเวอร์ชันสกิลของเซิร์ฟเวอร์จริง",
    "windows_automation": "ควบคุม Windows ตามสิทธิ์ Full",
    "blender_mcp": "เชื่อม Blender ผ่าน Add-on ที่รองรับ",
    "ai_iclone": "ช่องเดิมที่เลิกใช้งานแล้ว ไม่เปิด Ai-iclone.exe",
    "iclone_native": "อ่านข้อมูล iClone 8 ผ่าน RLPy; รุ่น Stable ยังปิดคำสั่งแก้ฉาก",
    "safe_hair": "สร้างผม 3D จากภาพ; ใช้เฉพาะทดสอบแบบไม่เชิงพาณิชย์",
    "gen_image": "Gen Image: สร้างภาพผ่าน GPT Web ผ่าน Tidmunz Studio เท่านั้น",
    "rustwtm": "ตรวจ CPU, RAM, Disk และโปรเซสด้วย CLI ต้นฉบับแบบอ่านอย่างเดียว",
}


def ordinary(path: Path) -> bool:
    try:
        st = path.lstat()
        return not stat.S_ISLNK(st.st_mode) and not (
            getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except OSError:
        return False


def bounded_bytes(path: Path, maximum: int) -> bytes:
    if not ordinary(path) or not path.is_file():
        raise ValueError("Not an ordinary local file")
    with path.open("rb") as f:
        data = f.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError("Inventory file exceeds limit")
    return data


def literals(path: Path, keys: set[str]) -> dict:
    # Read the installation's canonical simple constants without executing source.
    result = {}
    for node in ast.parse(bounded_bytes(path, 262144).decode("utf-8")).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in keys:
                    result[target.id] = ast.literal_eval(node.value)
    return result


def health_probe() -> dict:
    conn = http.client.HTTPConnection("127.0.0.1", 8645, timeout=2)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        data = response.read(8193)
        if response.status != 200 or len(data) > 8192:
            return {}
        result = json.loads(data)
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError, http.client.HTTPException):
        return {}
    finally:
        conn.close()


def native_state(root: Path, data: Path) -> str:
    runtime = data / "runtime"
    bridge = runtime / "iclone-native"
    try:
        if not all(ordinary(x) and x.is_dir() for x in (data, runtime, bridge)):
            return "Bridge not detected"
        if (runtime / "ui-stop-request.json").exists():
            return "Owner stopped control"
        ready = json.loads(bounded_bytes(bridge / "ready.json", 32768))
        protocol = literals(root / "src/mycomp_bot_engine/iclone_native.py", {"PROTOCOL"})["PROTOCOL"]
        if (ready.get("protocol") != protocol or type(ready.get("pid")) is not int
                or ready["pid"] <= 0 or not re.fullmatch(r"[0-9a-f]{32}", str(ready.get("session", "")))
                or not 0 <= time.time() - float(ready["heartbeat"]) <= 12):
            return "Bridge stale / incompatible"
        return "Heartbeat found; API unverified"
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        return "Bridge not ready / unverified"


def rustwtm_state(root: Path, data: Path) -> str:
    try:
        values = literals(root / "src/mycomp_bot_engine/rustwtm_mcp.py", {"VERSION", "CLI_SHA256"})
        version, digest = values["VERSION"], values["CLI_SHA256"]
        if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            return "Bundled metadata invalid"
        parts = [data, data/"optional-tools", data/"optional-tools"/"rustwtm",
                 data/"optional-tools"/"rustwtm"/version]
        if not all(ordinary(p) and p.is_dir() for p in parts):
            return "Optional CLI not installed"
        exe = parts[-1]/"wtm.exe"
        if not ordinary(exe) or not exe.is_file():
            return "Optional CLI not installed"
        if exe.stat().st_size > 40000000:
            return "CLI verification failed"
        with exe.open("rb") as f:
            actual = hashlib.file_digest(f, "sha256").hexdigest()
        return "Checksum matches; call unverified" if actual == digest else "CLI checksum mismatch"
    except (OSError, ValueError, TypeError, KeyError):
        return "CLI status unverified"


SAFE_HAIR_GUIDE = "https://github.com/SAFE-Hair/Code#checkpoints"


def safe_hair_missing(root: Path, data: Path) -> list[str]:
    values = literals(root / "src/mycomp_bot_engine/safe_hair.py", {"RUNTIME_FILES", "WINDOWS_PYTHON"})
    runtime = data / "safe-hair"
    missing = []
    for name, relative in {"python": values["WINDOWS_PYTHON"], **values["RUNTIME_FILES"]}.items():
        path = runtime / relative
        try:
            local = all(ordinary(parent) for parent in path.parents if parent == data or parent.is_relative_to(data))
            if not local or not ordinary(path) or not path.is_file() or path.stat().st_size <= 0:
                missing.append(name)
        except OSError:
            missing.append(name)
    return missing


def collect(root: Path, data: Path, expected_pid=None, *, health=None) -> dict:
    version = bounded_bytes(root/"VERSION",128).decode("utf-8").strip()
    names = literals(root/"src/mycomp_bot_engine/schema.py",{"TOOL_NAMES"})["TOOL_NAMES"]
    if not isinstance(names,(list,tuple)) or not all(isinstance(n,str) and NAME.fullmatch(n) for n in names) or len(set(names))!=len(names):
        raise ValueError("Invalid bundled catalogue")
    local = health_probe() if health is None else health
    live = bool(type(expected_pid) is int and expected_pid > 0 and local.get("pid")==expected_pid
                and local.get("status")=="ok" and local.get("service")=="mycomp-bot")
    rows = []
    def add(category,name,status,detail):
        rows.append((category,name,status,detail))
    for name in names:
        state = "Bundled; policy applies"
        if name=="applescript":
            state="Unsupported on Windows"
        elif name=="ai_iclone":
            state="Retired"
        elif name=="blender_mcp":
            state="Requires Blender add-on"
        elif name=="iclone_native":
            state=native_state(root,data)
        elif name=="gen_image":
            state="GPT Web via Tidmunz Studio · ตรวจด้วย status"
        elif name=="safe_hair":
            try:
                missing = safe_hair_missing(root, data)
                state = "ชุดรันในเครื่องครบ · ทดสอบเท่านั้น" if not missing else "ยังขาดชุดรัน · เปิดการตั้งค่า SAFE-Hair"
            except (OSError, ValueError, KeyError, SyntaxError, TypeError):
                state = "ตรวจชุดรันไม่ได้"
        elif name=="rustwtm":
            state=rustwtm_state(root,data)
        add("MCP",name,state,DETAILS.get(name,"ดูรายละเอียดจาก schema ของ MCP ที่เชื่อมต่อ"))
    for folder in sorted((root/"skills").iterdir(),key=lambda p:p.name.casefold()):
        if ordinary(folder) and folder.is_dir() and NAME.fullmatch(folder.name) and (
                ordinary(folder/"SKILL.md") or ordinary(folder/"catalog.json")):
            add("Skill",folder.name,"Bundled "+version,"สกิลใน Dino รุ่นนี้ ยังไม่ยืนยันการติดตั้งใน GPT")
    directory=data/"capabilities"
    if ordinary(data) and ordinary(directory) and directory.is_dir():
        for path in sorted(directory.glob("*.py"),key=lambda p:p.name.casefold()):
            if ordinary(path) and path.is_file() and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}",path.stem):
                add("Capability",path.stem,"Source present; activation unverified","พบซอร์สตัวเสริม ไม่ได้รันโค้ดเพื่อตรวจ และไม่ใช่ MCP แยก")
    audit=root/"scripts/ai-workspace-audit.py"
    if ordinary(audit) and audit.is_file():
        add("Local utility","ohmyrust / workspace audit","Read-only script present","ตรวจขนาดพื้นที่พัฒนาที่เลือก ไม่ลบไฟล์")
        add("Local utility","rustyfiles review filters","Adapted read-only source","กรองชื่อ นามสกุล อายุไฟล์ ไม่ย้าย ไม่ลบ ไม่ใช่โปรแกรม rustyfiles เต็มรูปแบบ")
    # A receipt is written only after a completed dependency installation.
    # No uv execution, cache scan, or installation is triggered by inventory.
    package_state = "Integrated; no completed install receipt"
    try:
        venv = root/".venv"
        if not ordinary(venv):
            raise ValueError("No ordinary venv")
        receipt = json.loads(bounded_bytes(venv/"mycomp-package-manager.json",4096))
        lock_digest = hashlib.sha256(bounded_bytes(root/"requirements.lock",2_000_000)).hexdigest()
        if receipt.get("lock_sha256") == lock_digest and receipt.get("backend") in {"uv","pip"}:
            backend = receipt["backend"]
            uv_version = receipt.get("uv_version") if backend == "uv" else ""
            if backend=="uv" and (not isinstance(uv_version,str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",uv_version)):
                raise ValueError("Invalid uv version receipt")
            seconds = receipt.get("seconds")
            if type(seconds) not in (int,float) or not 0<=seconds<=3600:
                raise ValueError("Invalid timing")
            package_state = f"Last install: {backend} {uv_version or ''} ({seconds:.2f}s)"
    except (OSError,ValueError,TypeError,AttributeError):
        pass
    add("Local utility","uv / package installer",package_state,"ใช้ uv ต้นฉบับที่ตรวจ hash แล้วติดตั้ง Python packages ของ Dino เท่านั้น; pip สำรองก่อนเริ่มติดตั้ง ไม่ใช่ MCP เพิ่ม")
    add("Not integrated","Zword","Not registered","ยังไม่มีไฟล์โปรแกรมที่ตรวจสอบและนำมาเรียกผ่าน Dino ได้")
    add("Not integrated","Argus","Not registered","ยังไม่มี backend ที่เชื่อมกับ Dino")
    add("Not integrated","ip-derper","Not registered","ไม่ได้ติดตั้งหรือแก้เส้นทางเครือข่าย")
    return {"version":version,"mcp_count":len(names),"engine_responding":live,"rows":rows}


def report_text(report: dict) -> str:
    head = [f"Dino {report['version']} | bundled MCP: {report['mcp_count']}",
            "Local engine health: " + ("responding (matching PID)" if report["engine_responding"] else "not verified"),
            "This is the local inventory, not the GPT/Codex/Antigravity client catalogue."]
    return "\n".join(head + [" | ".join(row) for row in report["rows"]])


def show(owner, root: Path, data: Path, get_pid):
    import tkinter as tk
    from tkinter import messagebox, ttk
    existing=getattr(owner,"_tool_inventory_window",None)
    if existing is not None and existing.winfo_exists():
        existing.deiconify();existing.lift()
        return existing
    window=tk.Toplevel(owner)
    owner._tool_inventory_window=window
    window.title("MyComp Bot - Tools / MCP")
    window.geometry("900x590")
    window.minsize(640,420)
    frame=ttk.Frame(window,padding=12)
    frame.pack(fill="both",expand=True)
    frame.columnconfigure(0,weight=1);frame.rowconfigure(2,weight=1)
    status=tk.StringVar(master=window,value="กำลังตรวจรายการ...")
    ttk.Label(frame,textvariable=status,wraplength=840).grid(row=0,column=0,sticky="ew",pady=(0,8))
    ttk.Label(frame,text="รายการในเครื่องนี้ ไม่ใช่รายการฝั่ง GPT; สิทธิ์และการเรียกจริงต้องตรวจแยก",wraplength=840).grid(row=1,column=0,sticky="ew",pady=(0,8))
    body=ttk.Frame(frame);body.grid(row=2,column=0,sticky="nsew")
    body.columnconfigure(0,weight=1);body.rowconfigure(0,weight=1)
    tree=ttk.Treeview(body,columns=("category","name","state"),show="headings",selectmode="browse")
    for col,title,width in (("category","ประเภท",130),("name","Tool / Skill",230),("state","สถานะในเครื่อง",380)):
        tree.heading(col,text=title);tree.column(col,width=width,minwidth=85,stretch=True)
    tree.grid(row=0,column=0,sticky="nsew")
    scroll=ttk.Scrollbar(body,orient="vertical",command=tree.yview)
    scroll.grid(row=0,column=1,sticky="ns");tree.configure(yscrollcommand=scroll.set)
    detail=tk.StringVar(master=window,value="เลือกรายการเพื่อดูคำอธิบาย")
    ttk.Label(frame,textvariable=detail,wraplength=840,justify="left").grid(row=3,column=0,sticky="ew",pady=10)
    buttons=ttk.Frame(frame);buttons.grid(row=4,column=0,sticky="ew")
    pending=queue.Queue();current={};busy=False;timer=None;closed=False
    def selected(event=None):
        sel=tree.selection()
        if sel and current:
            detail.set(current["rows"][int(sel[0])][3])
    tree.bind("<<TreeviewSelect>>",selected)
    def copy_report():
        if current:
            window.clipboard_clear();window.clipboard_append(report_text(current))
    def poll():
        nonlocal timer,busy,current
        timer=None
        if closed:return
        try:
            kind,value=pending.get_nowait()
        except queue.Empty:
            timer=window.after(100,poll);return
        busy=False
        refresh_button.configure(state="normal")
        if kind!="ok":
            current={}
            for item in tree.get_children():tree.delete(item)
            copy_button.configure(state="disabled")
            status.set("ตรวจรายการไม่สำเร็จ; ไม่ได้เรียกหรือเปิดเครื่องมือใด")
            return
        current=value
        for item in tree.get_children():tree.delete(item)
        for i,row in enumerate(value["rows"]):tree.insert("","end",iid=str(i),values=row[:3])
        count=sum(1 for r in value["rows"] if r[0]=="Skill")
        engine="ตอบสนอง" if value["engine_responding"] else "ยังไม่ยืนยัน"
        status.set(f"Dino {value['version']} | MCP ที่มากับรุ่น {value['mcp_count']} ตัว | Skills {count} | Engine: {engine}")
        copy_button.configure(state="normal")
        detail.set("เลือกรายการเพื่อดูคำอธิบาย")
    def refresh():
        nonlocal busy,timer
        if busy or closed:return
        busy=True
        refresh_button.configure(state="disabled")
        copy_button.configure(state="disabled")
        status.set("กำลังตรวจรายการ...")
        pid=get_pid()
        def worker():
            try:pending.put(("ok",collect(root,data,pid)))
            except Exception:pending.put(("error",None))
        threading.Thread(target=worker,daemon=True,name="dino-tool-inventory").start()
        timer=window.after(100,poll)
    def hair_setup():
        try:
            missing = safe_hair_missing(root, data)
        except (OSError, ValueError, KeyError, SyntaxError, TypeError):
            messagebox.showerror("SAFE-Hair", "ตรวจชุดรันในเครื่องไม่ได้", parent=window)
            return
        if not missing:
            messagebox.showinfo("SAFE-Hair", "ใช้ชุดที่ติดตั้งในเครื่องนี้ได้เลย ไม่ต้องโหลดซ้ำ\n"
                                "การตรวจนี้ไม่ได้รันสร้างผม ใช้ได้เฉพาะทดสอบแบบไม่เชิงพาณิชย์", parent=window)
            return
        if messagebox.askyesno("SAFE-Hair", "ไฟล์ที่ขาด: " + ", ".join(missing) +
                               "\nชุดนี้ใช้ทดสอบแบบไม่เชิงพาณิชย์เท่านั้น\nเปิดคู่มือจากผู้พัฒนาไหม?", parent=window):
            webbrowser.open(SAFE_HAIR_GUIDE)

    def close():
        nonlocal closed
        closed=True
        if timer is not None:
            try:window.after_cancel(timer)
            except tk.TclError:pass
        owner._tool_inventory_window=None
        window.destroy()
    refresh_button=ttk.Button(buttons,text="Refresh",command=refresh)
    refresh_button.pack(side="left",padx=(0,8))
    copy_button=ttk.Button(buttons,text="คัดลอกรายการ",command=copy_report,state="disabled")
    copy_button.pack(side="left",padx=(0,8))
    if "safe_hair" in literals(root/"src/mycomp_bot_engine/schema.py", {"TOOL_NAMES"})["TOOL_NAMES"]:
        ttk.Button(buttons,text="ตั้งค่า SAFE-Hair",command=hair_setup).pack(side="left")
    ttk.Button(buttons,text="ปิด",command=close).pack(side="right")
    window.protocol("WM_DELETE_WINDOW",close)
    refresh()
    return window
