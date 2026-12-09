"""Dino RustWTM adapter policy/optional dependency tests. No real processes modified."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from mycomp_bot_engine import rustwtm_mcp as w
from mycomp_bot_engine.config import Settings
from mycomp_bot_engine.server import build_server


class RustWTMTests(unittest.TestCase):
    def test_argument_allowlist(self):
        self.assertEqual(w.validate("list_processes",{}),{"sort":"cpu","limit":20,"name":""})
        self.assertEqual(w.validate("process_tree",{"pid":123}),{"pid":123})
        for action,args in [
            ("end_process",{"pid":123}),("system_overview",{"command":"shell"}),
            ("status",{"path":"untrusted.exe"}),("list_processes",{"sort":"other"}),
            ("list_processes",{"limit":True}),("list_processes",{"limit":101}),
            ("process_tree",{"pid":0}),("process_tree",{"pid":False}),
            ("process_tree",{"pid":123,"allow_control":True})]:
            with self.subTest(action=action,args=args),self.assertRaises(ValueError):
                w.validate(action,args)
    def test_absent_backend_is_optional(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertFalse(w.run_rustwtm(Path(root),"status",{})["available"])
            with self.assertRaises(FileNotFoundError):
                w.run_rustwtm(Path(root),"drives",{})
    def test_changed_binary_not_executed(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root)
            cli=root/"optional-tools"/"rustwtm"/w.VERSION/"wtm.exe"
            cli.parent.mkdir(parents=True)
            cli.write_bytes(b"modified")
            if w.os.name!="nt":
                self.skipTest("Windows-only backend")
            with patch.object(w,"_invoke") as backend:
                with self.assertRaises(PermissionError):
                    w.run_rustwtm(root,"status",{})
                backend.assert_not_called()
    def test_upstream_identity_control_guard_and_failure(self):
        async def invoke(names, error=False, version=w.VERSION.lstrip("v")):
            client=SimpleNamespace(
                initialize=AsyncMock(return_value=SimpleNamespace(serverInfo=SimpleNamespace(name="rustwtm",version=version))),
                list_tools=AsyncMock(return_value=SimpleNamespace(tools=[SimpleNamespace(name=n) for n in names])),
                call_tool=AsyncMock(return_value=SimpleNamespace(isError=error,content=[SimpleNamespace(type="text",text='CPU 1%\nNOT RESPONDING: program.exe (PID 123) "private title"')]))
            )
            @asynccontextmanager
            async def transport(params):
                self.assertEqual(params.args,["mcp"])
                yield None,None
            @asynccontextmanager
            async def session(*args):
                yield client
            with patch.object(w,"stdio_client",transport),patch.object(w,"ClientSession",session):
                return await w._invoke(Path("wtm.exe"),"system_overview",{})
        answer=asyncio.run(invoke(["system_overview"]))
        self.assertTrue(answer["read_only"])
        self.assertNotIn("private title",answer["text"])
        with self.assertRaises(PermissionError):
            asyncio.run(invoke(["system_overview","end_process"]))
        with self.assertRaises(RuntimeError):
            asyncio.run(invoke(["system_overview"],True))
        with self.assertRaises(RuntimeError):
            asyncio.run(invoke(["system_overview"],version="unexpected"))
    def test_mcp_catalog_and_no_implicit_install(self):
        with tempfile.TemporaryDirectory() as home:
            root=Path(home);allowed=root/"allowed";allowed.mkdir()
            data=root/"data"
            server=build_server(Settings(host="127.0.0.1",port=8645,allowed_roots=(allowed,),allow_shell=False,
                allowed_executables=(),data_dir=data,capability_dir=data/"capabilities",redirect_uris=frozenset(),
                owner_consent_token=None,auth_mode="none",permission_level="normal"))
            try:
                catalog={tool.name:tool for tool in asyncio.run(server.list_tools())}
                self.assertEqual(len(catalog),19)
                self.assertEqual(set(catalog["safe_hair"].inputSchema["properties"]["action"]["enum"]),{"status","generate"})
                safe_hair=server._tool_manager.get_tool("safe_hair").fn
                status=asyncio.run(safe_hair(action="status"))
                self.assertEqual(status["results"][0]["status"],"runtime_missing")
                self.assertFalse(status["changed"])
                denied_hair=asyncio.run(safe_hair(action="generate",image="test.png",research_only=True))
                self.assertEqual(denied_hair["error"]["code"],"PERMISSION_DENIED")
                self.assertFalse((data/"safe-hair").exists())
                self.assertEqual(set(catalog["rustwtm"].inputSchema["properties"]["action"]["enum"]),set(w.ACTIONS)|{"status"})
                fn=server._tool_manager.get_tool("rustwtm").fn
                result=asyncio.run(fn(action="status"))
                self.assertEqual(result["status"],"completed")
                self.assertFalse(result["results"][0]["available"])
                self.assertFalse(result["changed"])
                denied=asyncio.run(fn(action="end_process",pid=123))
                self.assertEqual(denied["status"],"failed")
                self.assertFalse(denied["changed"])
                self.assertFalse((data/"optional-tools").exists())
            finally:
                server._mycomp_resources.close()


if __name__=="__main__":
    unittest.main()
