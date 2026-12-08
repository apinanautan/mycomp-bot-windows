"""Local owner editor for shared Dino instructions."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from pathlib import Path
from mycomp_bot_engine.shared_instructions import read_shared, save_shared, MAX_BYTES

def show(owner, directory: Path):
    existing = getattr(owner, "_instructions_window", None)
    if existing is not None and existing.winfo_exists():
        existing.deiconify()
        existing.lift()
        return existing
    window = tk.Toplevel(owner)
    owner._instructions_window = window
    window.title("MyComp Bot - Shared Instructions")
    window.geometry("790x620")
    window.minsize(560,420)
    frame = ttk.Frame(window,padding=12)
    frame.pack(fill="both",expand=True)
    frame.columnconfigure(0,weight=1)
    frame.rowconfigure(2,weight=1)
    ttk.Label(frame,text="กฎกลางสำหรับ AI ที่เชื่อมกับ Dino",font=("Segoe UI",12,"bold")).grid(row=0,column=0,sticky="w")
    ttk.Label(frame,text="ข้อความนี้จะถูกส่งให้ไคลเอนต์ที่เรียก diagnostics ได้ ห้ามใส่ข้อมูลลับ กฎนี้ไม่เพิ่มสิทธิ์หรือแทนที่ข้อจำกัดความปลอดภัย",wraplength=740).grid(row=1,column=0,sticky="ew",pady=(6,10))
    body=ttk.Frame(frame);body.grid(row=2,column=0,sticky="nsew")
    body.columnconfigure(0,weight=1);body.rowconfigure(0,weight=1)
    editor=tk.Text(body,wrap="word",undo=True,font=("Segoe UI",10))
    editor.grid(row=0,column=0,sticky="nsew")
    scroll=ttk.Scrollbar(body,orient="vertical",command=editor.yview)
    scroll.grid(row=0,column=1,sticky="ns");editor.configure(yscrollcommand=scroll.set)
    status=tk.StringVar(master=window)
    ttk.Label(frame,textvariable=status,wraplength=740).grid(row=3,column=0,sticky="ew",pady=(8,4))
    ttk.Label(frame,text="ตรวจสอบข้อมูลจริง: diagnostics (revision และเครื่องมือของเซิร์ฟเวอร์) + Tools / MCP; สถานะโปรเจกต์อยู่ใน STATE.md / HANDOFF.md เดิม ไม่ใช่ประวัติแชตที่ซิงก์อัตโนมัติ",wraplength=740).grid(row=4,column=0,sticky="ew",pady=(0,8))
    buttons=ttk.Frame(frame);buttons.grid(row=5,column=0,sticky="ew")
    current={}
    def text():
        return editor.get("1.0","end-1c")
    def dirty():
        return current.get("status")=="ready" and text()!=current["text"]
    def display(record):
        nonlocal current
        current=record
        editor.configure(state="normal")
        editor.delete("1.0","end")
        if record["status"]=="ready":
            editor.insert("1.0",record["text"])
            editor.edit_reset()
            save_button.configure(state="normal")
            status.set(f"{record['source']} | Revision: {record['revision'][:12]} | ไม่ต้องรีสตาร์ตเพื่ออ่านใหม่")
        else:
            editor.insert("1.0","อ่านไฟล์กฎกลางไม่ได้ โปรดตรวจไฟล์เดิมก่อน ไม่ได้เขียนทับหรือใช้กฎเริ่มต้นแทน")
            editor.configure(state="disabled")
            save_button.configure(state="disabled")
            status.set("Instructions unreadable - no changes made")
    def reload():
        if dirty() and not messagebox.askyesno("Reload","ทิ้งข้อความที่ยังไม่ได้บันทึกหรือไม่",parent=window):
            return
        display(read_shared(directory))
    def save():
        try:
            record=save_shared(directory,text(),current["revision"])
            display(record)
            if record["status"]=="ready":
                status.set(f"บันทึกแล้ว | Revision: {record['revision'][:12]} | AI ต้องเรียก diagnostics ใหม่")
        except (OSError,ValueError,KeyError) as error:
            messagebox.showerror("Save failed",str(error) if isinstance(error,ValueError) else "บันทึกไม่ได้ ตรวจสิทธิ์และไฟล์เดิม",parent=window)
    def copy():
        # Explicit user action; copy saved instructions, not an unsaved draft.
        if current.get("status")=="ready":
            window.clipboard_clear()
            window.clipboard_append(current["text"])
    def close():
        if dirty() and not messagebox.askyesno("Close","ปิดโดยไม่บันทึกข้อความที่แก้ไขหรือไม่",parent=window):
            return
        owner._instructions_window=None
        window.destroy()
    save_button=ttk.Button(buttons,text="Save",command=save)
    save_button.pack(side="left",padx=(0,8))
    ttk.Button(buttons,text="Reload",command=reload).pack(side="left",padx=(0,8))
    ttk.Button(buttons,text="Copy saved rules",command=copy).pack(side="left")
    ttk.Button(buttons,text="Close",command=close).pack(side="right")
    window.protocol("WM_DELETE_WINDOW",close)
    display(read_shared(directory))
    return window
