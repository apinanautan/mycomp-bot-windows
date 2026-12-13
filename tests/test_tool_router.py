from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from mycomp_bot_engine import tool_router as router
from mycomp_bot_engine.config import Settings
from mycomp_bot_engine.server import build_server


class RouterTests(unittest.TestCase):
    def test_identity_is_not_display_name(self):
        a = router.client_identity(SimpleNamespace(client_id="registered-a"), "normal", "Dot", "Dino")
        b = router.client_identity(SimpleNamespace(client_id="registered-a"), "normal", "Dot", "Other name")
        self.assertEqual(a["client_id"], b["client_id"])
        self.assertEqual(a["client_type"], "Unknown Client")
        self.assertEqual(a["effective_permission"], "normal")
        self.assertFalse(a["type_verified"])
        self.assertNotEqual(a["client_id"], router.client_identity(SimpleNamespace(client_id="registered-b"), "normal")["client_id"])
        self.assertFalse(router.client_identity(SimpleNamespace(client_id="openai-tunnel"), "normal")["learning_key"])

    def test_history_scoped_no_qa(self):
        entries = [{"event":"workspace_tool_finished","client_key":"a","tool":"filesystem","status":"completed"},
                   {"event":"workspace_tool_finished","client_key":"b","tool":"filesystem","status":"failed"},
                   {"event":"workspace_tool_finished","client_key":"a","tool":"filesystem","status":"completed","dry_run":True}]
        self.assertEqual(router.history_stats(entries, "a"), {"filesystem":{"returned_ok":1,"failed":0}})
        self.assertEqual(router.history_stats(entries, ""), {})

    def test_guard_explicit_intent(self):
        a = {"action":"click", "metadata":{"workspace":{"story":"fixture", "part":1,"intent":"iclone.save"}}}
        self.assertEqual(router.guard("mouse", a)["parameters"], {"story":"fixture","part":1,"action":"save_progress"})
        self.assertIsNone(router.guard("mouse", {"action":"click"}))
        self.assertIsNone(router.guard("mouse", {**a,"dry_run":True}))
        self.assertIsNotNone(router.guard("mouse", {**a,"dry_run":True},allow_dry_run=False))
        self.assertIsNone(router.guard("accessibility", {**a,"action":"list_windows"}))

    def test_discovery_hints_and_status(self):
        self.assertEqual(router.infer_intent("\u0e08\u0e31\u0e14\u0e01\u0e25\u0e49\u0e2d\u0e07"),"iclone.camera")
        self.assertEqual(router.infer_intent("\u0e2d\u0e48\u0e32\u0e19\u0e44\u0e1f\u0e25\u0e4c"),"file.read")
        self.assertEqual(router.infer_intent("camera edit and actor pose"),"")
        self.assertEqual(router.probe_state({"status":"completed","results":[{"available":False}]}),"unavailable")
        self.assertEqual(router.probe_state({"status":"completed","results":[{}]}),"status_unknown")
        self.assertEqual(router.probe_state({"status":"completed","results":[{"available":True}]}),"status_reported_ready")
        with self.assertRaises(ValueError):
            router.worksheet_routes({"action":"producer_next","story":"other","part":1},{"story":"fixture","part":1})

    def test_studio_write_refused(self):
        with self.assertRaises(PermissionError):
            router.studio_args("central_work_standard", {"story":"fixture","part":1,"action":"save_progress"})
        with self.assertRaises(PermissionError):
            router.studio_args("scene_command", {"expected_scene":"fixture","ops":["scene"],"edits":[{}]})
        self.assertEqual(router.studio_args("central_work_standard", {"story":"fixture","part":1,"action":"producer_next"})[5], "central_work_standard")

    def test_real_mcp_dispatch_and_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); allowed=root/"allowed"; allowed.mkdir()
            (allowed/"sample.txt").write_text("router fixture",encoding="utf-8")
            data=root/"data"
            server=build_server(Settings(host="127.0.0.1",port=8645,allowed_roots=(allowed,),
                allow_shell=True,allowed_executables=(Path(sys.executable),),data_dir=data,
                capability_dir=data/"caps",redirect_uris=frozenset(),owner_consent_token=None,
                auth_mode="none",permission_level="full"))
            async def call(tool_name, **args):
                return router.decode_result(await server.call_tool(tool_name,args))
            async def scenario():
                found=await call("find_tools",query="filesystem",intent="file.read")
                self.assertEqual(found["status"],"completed",found)
                self.assertEqual(found["results"][0]["tools"][0]["name"],"filesystem")
                self.assertIn("properties",found["results"][0]["tools"][0]["input_schema"])
                via=await call("call_tool",name="filesystem",arguments={"operation":"read","path":str(allowed/"sample.txt")})
                direct=await call("filesystem",operation="read",path=str(allowed/"sample.txt"))
                self.assertEqual(via["status"],"completed",via)
                self.assertEqual(via["results"],direct["results"])
                denied=await call("call_tool",name="filesystem",arguments={"operation":"read","path":str(data/"state.sqlite3")})
                self.assertEqual(denied["status"],"failed",denied)
                recursive=await call("call_tool",name="call_tool",arguments={})
                self.assertEqual(recursive["status"],"failed",recursive)
                invalid=await call("call_tool",name="filesystem",arguments={"operation":"NO_SUCH_OP"})
                self.assertEqual(invalid["status"],"failed",invalid)
                meta={"workspace":{"story":"fixture","part":1,"intent":"iclone.save"}}
                g=await call("mouse",action="click",x=10,y=10,metadata=meta)
                self.assertEqual(g["error"]["code"],"ROUTE_REQUIRED",g)
                self.assertFalse(g["changed"])
                b=await call("batch_execute",steps=[{"kind":"mouse","action":"click","x":10,"y":10,"metadata":meta}],stop_on_error=True)
                self.assertFalse(b["results"][0]["ok"],b)
                self.assertFalse(b["changed"])
                # A batch dry_run field is not a supported input dry run.
                bd=await call("batch_execute",steps=[{"kind":"mouse","action":"click","x":10,"y":10,"dry_run":True,"metadata":meta}],stop_on_error=True)
                self.assertFalse(bd["results"][0]["ok"],bd)
                self.assertFalse(bd["changed"])
                records=server._mycomp_resources.runtime.logs()["entries"]
                self.assertTrue(any(x.get("event")=="workspace_tool_guarded" for x in records))
                self.assertTrue(any(x.get("event")=="workspace_tool_finished" and x.get("tool")=="filesystem" for x in records))
                studio=allowed/"studio"; (studio/"scripts").mkdir(parents=True); (studio/"mcp_server").mkdir()
                (studio/"scripts"/"workspace_tool_catalog.py").write_text(
                    'import json; print(json.dumps({"read_only":True,"tools":[{"id":"mcp:story:central_work_standard","status":"source","title":"central_work_standard"}]}))',
                    encoding="utf-8")
                (studio/"mcp_server"/"server.py").write_text(
                    'import json,sys; p=json.loads(sys.argv[3]); print(json.dumps({"received":sys.argv[2],"params":p,**p,"status":"work_required","step":7,"candidate_routes":["scene_command"],"next_call":{"tool":"central_work_standard","arguments":{"action":"resume"}}}))',
                    encoding="utf-8")
                spec={"root":str(studio),"python":sys.executable}
                disc=await call("find_tools",query="camera",studio=spec)
                self.assertEqual(disc["status"],"completed",disc)
                self.assertEqual(disc["results"][0]["studio"]["status"],"catalogue_read",disc)
                result=await call("call_tool",name="studio.central_work_standard",arguments={"story":"fixture","part":1,"action":"producer_next"},studio=spec)
                self.assertEqual(result["results"][0]["data"]["params"]["action"],"producer_next",result)
                scoped=await call("find_tools",studio=spec,studio_scope={"story":"fixture","part":1})
                self.assertEqual(scoped["status"],"completed",scoped)
                self.assertEqual(scoped["results"][0]["worksheet"]["packet"]["candidate_routes"],["scene_command"])
                self.assertFalse(scoped["results"][0]["worksheet"]["qa_verified"])
                blocked=await call("call_tool",name="studio.central_work_standard",arguments={"story":"fixture","part":1,"action":"save_progress"},studio=spec)
                self.assertEqual(blocked["status"],"failed",blocked)
            try:
                asyncio.run(scenario())
            finally:
                server._mycomp_resources.close()


if __name__ == "__main__":
    unittest.main()
