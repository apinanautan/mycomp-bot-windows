"""One local owner-shared instruction record; never execute its contents."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import tempfile

FILENAME = "agent-instructions.txt"
MAX_BYTES = 8192
DEFAULT_TEXT = """กฎกลางสำหรับ AI ที่ใช้ Dino

1. ก่อนเริ่มงาน เรียก diagnostics จาก Dino ที่เชื่อมอยู่ ตรวจเครื่องและรุ่นจริง เทียบรายการ MCP กับเครื่องมือที่เรียกได้ ตรวจ status ของตัวเสริมก่อนใช้งาน อย่าเดาว่าของที่อยู่ในซอร์สพร้อมใช้แล้ว
2. ก่อนทำงานต่อ อ่าน STATE.md หรือ HANDOFF.md ของโปรเจกต์ที่ตรงกับงานจากตำแหน่งเดิม ใช้ผู้แก้ไขงานจริงเพียงตัวเดียว ไม่รบกวนงานของ AI ตัวอื่น
3. ใช้เครื่องมือสำเร็จรูปและซอร์สที่ตรวจแล้วก่อนเขียนโค้ดใหม่ รวมคำสั่งอ่านที่ไม่กระทบกัน ลดการเรียกซ้ำและไฟล์ชั่วคราว ไม่เพิ่มระบบที่ซ้ำซ้อน
4. แยกข้อมูลที่ตรวจจริง ผลทดสอบจำลอง สิ่งที่ยังไม่ได้ทดสอบ และข้อขัดข้องอย่างชัดเจน ตรวจผลหลังเปลี่ยนแปลง ห้ามรายงานสำเร็จโดยไม่มีหลักฐานจริง
5. บันทึกเป้าหมาย ไฟล์ที่เปลี่ยน ผลตรวจ หลักฐาน ข้อขัดข้อง และขั้นถัดไปลงสถานะงานเดิม ห้ามสร้างสำเนาสถานะหรือไฟล์สำรองโดยไม่จำเป็น
6. ไม่ปิดโปรแกรม ลบหรือย้ายงาน เปลี่ยนสิทธิ์ หรือติดตั้งตัวเสริมโดยพลการ ไม่ใส่ข้อมูลลับในกฎหรือบันทึกงาน
7. งาน iClone ให้ตรวจ FPS คีย์เฟรม เวลาในฉากและคลิป และผลโมชั่นจริง ใช้ API ที่รองรับ ทดสอบการแก้ไขในฉากทดลองก่อนงานผลิต
"""

def _safe_kind(path: Path, directory: bool) -> None:
    st = path.lstat()
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        raise ValueError("Redirected instruction path is not supported")
    if not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)):
        raise ValueError("Invalid instruction path type")

def _directory(path: Path) -> Path:
    directory = Path(os.path.abspath(path))
    for part in (directory, *directory.parents):
        _safe_kind(part, True)
    return directory

def _validate(text: str) -> bytes:
    if not isinstance(text, str):
        raise ValueError("Instructions must be text")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip() or any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in text):
        raise ValueError("Instructions must be nonempty plain text")
    data = text.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("Instructions exceed 8192 UTF-8 bytes")
    return data

def _result(text: str, source: str) -> dict:
    data = _validate(text)
    revision = hashlib.sha256(source.encode("ascii") + b"\0" + data).hexdigest()
    return {"status": "ready", "source": source, "revision": revision, "text": data.decode("utf-8")}

def read_shared(directory: Path) -> dict:
    """Read the current record, or the bundled default. No writes or secret reads."""
    try:
        directory = _directory(directory)
        path = directory / FILENAME
        _safe_kind(path, False)
        with path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("Instructions exceed size limit")
        return _result(data.decode("utf-8"), "owner")
    except FileNotFoundError:
        return _result(DEFAULT_TEXT, "bundled_default")
    except (OSError, ValueError):
        # Do not silently substitute a default for an invalid owner record.
        return {"status": "invalid_or_unreadable", "source": "unverified", "revision": None, "text": None}

def save_shared(directory: Path, text: str, expected_revision: str) -> dict:
    """Local editor only. Optimistic revision check and same-directory atomic replacement."""
    data = _validate(text)
    directory = _directory(directory)
    previous = read_shared(directory)
    if previous["status"] != "ready" or previous["revision"] != expected_revision:
        raise ValueError("Instructions changed or cannot be read; reload before saving")
    if previous["text"].encode("utf-8") == data:
        return previous
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".agent-instructions-", suffix=".tmp", delete=False) as handle:
            temp = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if read_shared(directory)["revision"] != expected_revision:
            raise ValueError("Instructions changed; reload before saving")
        os.replace(temp, directory / FILENAME)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return read_shared(directory)
