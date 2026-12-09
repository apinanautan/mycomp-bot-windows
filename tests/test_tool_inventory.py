import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from windows import tool_inventory as inv
from mycomp_bot_engine.schema import TOOL_NAMES

ROOT=Path(__file__).resolve().parents[1]

class ToolInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name)
    def test_catalog_and_non_ready_dependencies(self):
        health={"status":"ok","service":"mycomp-bot","pid":42}
        result=inv.collect(ROOT,self.data,42,health=health)
        self.assertEqual(result["mcp_count"],len(TOOL_NAMES))
        rows={r[1]:r for r in result["rows"] if r[0]=="MCP"}
        self.assertEqual(set(rows),set(TOOL_NAMES))
        self.assertEqual(rows["ai_iclone"][2],"Retired")
        self.assertEqual(rows["applescript"][2],"Unsupported on Windows")
        self.assertIn("not installed",rows["rustwtm"][2])
        self.assertIn("not detected",rows["iclone_native"][2])
        self.assertTrue(result["engine_responding"])
        self.assertFalse(inv.collect(ROOT,self.data,43,health=health)["engine_responding"])
        self.assertEqual(list(self.data.iterdir()),[])
        self.assertIn("not the GPT",inv.report_text(result))
        self.assertIn("\nMCP | api",inv.report_text(result))
    def test_optional_ready_metadata_and_no_capability_execution(self):
        native=self.data/"runtime"/"iclone-native"
        native.mkdir(parents=True)
        (native/"ready.json").write_text(json.dumps({"protocol":1,"pid":123,"session":"a"*32,"heartbeat":time.time(),"allow_write":False}))
        caps=self.data/"capabilities";caps.mkdir()
        (caps/"valid_tool.py").write_text("raise RuntimeError('must not execute')")
        (caps/"valid_tool.py.bak").write_text("backup")
        (caps/"bad-name.py").write_text("backup")
        result=inv.collect(ROOT,self.data,health={})
        self.assertTrue(any(r[0]=="Capability" and r[1]=="valid_tool" for r in result["rows"]))
        self.assertFalse(any(r[1]=="bad-name" for r in result["rows"]))
        self.assertEqual(inv.native_state(ROOT,self.data),"Heartbeat found; API unverified")
        (native.parent/"ui-stop-request.json").touch()
        self.assertEqual(inv.native_state(ROOT,self.data),"Owner stopped control")
    def test_cli_hash_state_and_no_execution(self):
        exe=self.data/"optional-tools"/"rustwtm"/"v0.41.5"/"wtm.exe"
        exe.parent.mkdir(parents=True);exe.write_bytes(b"fixture")
        digest=hashlib.sha256(b"fixture").hexdigest()
        with patch.object(inv,"literals",return_value={"VERSION":"v0.41.5","CLI_SHA256":digest}):
            self.assertEqual(inv.rustwtm_state(ROOT,self.data),"Checksum matches; call unverified")
            exe.write_bytes(b"changed")
            self.assertEqual(inv.rustwtm_state(ROOT,self.data),"CLI checksum mismatch")
    def test_uv_inventory_reports_only_matching_completed_receipt(self):
        fixture=self.data/"app"
        (fixture/"src/mycomp_bot_engine").mkdir(parents=True)
        (fixture/"skills").mkdir()
        (fixture/".venv").mkdir()
        (fixture/"VERSION").write_text("1.1.76")
        (fixture/"src/mycomp_bot_engine/schema.py").write_text("TOOL_NAMES = ('diagnostics',)")
        lock=fixture/"requirements.lock"
        lock.write_bytes(b"locked fixture")
        def uv_status():
            return next(r[2] for r in inv.collect(fixture,self.data,health={})["rows"] if r[1]=="uv / package installer")
        self.assertIn("no completed",uv_status())
        receipt={"backend":"uv","uv_version":"0.12.21","lock_sha256":hashlib.sha256(lock.read_bytes()).hexdigest(),"seconds":3.5}
        (fixture/".venv/mycomp-package-manager.json").write_text(json.dumps(receipt))
        self.assertEqual(uv_status(),"Last install: uv 0.12.21 (3.50s)")
        self.assertEqual(inv.collect(fixture,self.data,health={})["version"], "1.1.76")
        lock.write_bytes(b"changed")
        self.assertIn("no completed",uv_status())

    def test_safe_hair_reuses_existing_runtime_without_launching(self):
        from mycomp_bot_engine.safe_hair import RUNTIME_FILES, WINDOWS_PYTHON
        names = {"python": WINDOWS_PYTHON, **RUNTIME_FILES}
        self.assertEqual(inv.safe_hair_missing(ROOT, self.data), list(names))
        for relative in names.values():
            target = self.data / "safe-hair" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fixture")
        self.assertEqual(inv.safe_hair_missing(ROOT, self.data), [])
        result = inv.collect(ROOT, self.data, health={})
        self.assertIn("ทดสอบเท่านั้น", next(r[2] for r in result["rows"] if r[1] == "safe_hair"))

    def test_main_and_tray_entries(self):
        gui=(ROOT/"windows/MyCompBot.py").read_text(encoding="utf-8")
        self.assertIn('text="Tools / MCP", command=self._show_tool_inventory',gui)
        self.assertIn('pystray.MenuItem("Tools / MCP"',gui)
        self.assertIn("tool_inventory.show(self, ROOT, APP_DATA",gui)
