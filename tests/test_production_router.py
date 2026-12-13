from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mycomp_bot_engine import tool_router as router
from mycomp_bot_engine.config import Settings
from mycomp_bot_engine.server import build_server


class ProductionRouterTests(unittest.TestCase):
    def setUp(self):
        self.scope = {"story": "Fixture", "part": 7}
        self.camera = {**self.scope, "shot":"C01", "expected_scene":"iClone 8 - part7.iProject",
            "edits":[{"op":"camera_create","camera":"C01","scope":[10,40],
                      "keys":[{"frame":10,"position_cm":[0,-200,150],"look_at_cm":[0,0,150],"focal_mm":50}]}]}
        self.pose = {**self.scope,"shot":"C01","expected_scene":"iClone 8 - part7.iProject",
            "edits":[{"op":"pose_set_keys","actor":"A","object_id":"1","clip_index":0,"clip_frames":[0,100],
                      "scope":[20,40],"keys":[{"frame":30,"bone":"CC_Base_Head","rotation_deg":{"Z":8}}]}]}

    def test_normal_task_routes_and_explicit_execute(self):
        self.assertEqual(router.production_request("adjust camera",self.scope)[1],
            {**self.scope,"action":"producer_next"})
        for query, args, action in (("adjust camera",self.camera,"scene_command"),
            ("adjust pose",self.pose,"scene_command"),("save project",self.scope,"save_progress")):
            for execute in (False, True):
                intent,p=router.production_request(query,args,execute)
                self.assertEqual(p["action"],"execute_batch")
                self.assertEqual(p["batch"]["dry_run"],not execute)
                self.assertEqual(p["batch"]["steps"][0]["action"],action)
                self.assertEqual(router.production_argv(p)[5],"central_work_standard")
        with self.assertRaises(ValueError):
            router.production_request("adjust camera",self.scope,True)

    def test_scope_and_operation_family_fail_closed(self):
        for args in ({**self.camera,"part":True},{**self.camera,"story":"../other"},
                     {**self.camera,"shot":""},{**self.camera,"expected_scene":""},
                     {**self.camera,"edits":self.pose["edits"]},
                     {**self.camera,"user_said":"approve"},
                     {**self.camera,"edits":[{"op":"render_approved"}]}):
            with self.assertRaises(ValueError):
                router.production_request("adjust camera",args,True)
        with self.assertRaises(ValueError):
            router.production_request("adjust camera and adjust pose",self.camera,True)
        with self.assertRaises(ValueError):
            router.production_request("render",self.scope,True)
        with self.assertRaises(ValueError):
            router.production_request("save project",self.camera,True)

    def test_result_never_infers_success_or_qa(self):
        _,p=router.production_request("save project",self.scope,True)
        base={**self.scope,"action":"execute_batch","dry_run":False,"executed":1}
        self.assertEqual(router.production_result({**base,"status":"blocked","steps":[{"status":"unverified"}]},p),
                         ("blocked_or_unverified",False))
        self.assertFalse(router.production_result({**base,"status":"completed","steps":[{"status":"applied_pending_review"}]},p)[1])
        self.assertFalse(router.production_result({**base,"status":"completed","steps":[{"status":"completed"}]},p)[1])
        saved={"status":"completed","action":"save_progress","result":{**self.scope,
               "live":{"status":"saved_progress","verified":True}}}
        self.assertTrue(router.production_result({**base,"status":"completed","steps":[saved]},p)[1])
        with self.assertRaises(ValueError):
            router.production_request("do not save project",self.scope,True)
        with self.assertRaises(ValueError):
            router.production_result({**base,"story":"wrong"},p)
        for query, typed in (("adjust camera",self.camera),("adjust pose",self.pose)):
            _,planned=router.production_request(query,typed,True)
            row={"status":"completed","action":"scene_command","shot":"C01",
                 "result":{"status":"ok","central_worksheet":{**self.scope,"shot":"C01"}},
                 "repair_check":{**self.scope,"scoped_verified":True}}
            self.assertTrue(router.production_result({**base,"status":"completed","steps":[row]},planned)[1])
            wrong={**row,"repair_check":{**self.scope,"scoped_verified":False}}
            self.assertFalse(router.production_result({**base,"status":"completed","steps":[wrong]},planned)[1])

    def test_auto_root_and_real_mcp_dispatch_to_fixture(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); allowed=root/"allowed"; allowed.mkdir()
            project=allowed/"iClone Story Pipeline"
            (project/"mcp_server").mkdir(parents=True); (project/"scripts").mkdir()
            (project/"AGENTS.md").write_text("Fixture only",encoding="utf-8")
            (project/"mcp_server"/"batch_execution.py").write_text("# fixture",encoding="utf-8")
            (project/"scripts"/"workspace_tool_catalog.py").write_text(
                'import json; print(json.dumps({"read_only":True,"tools":[]}))',encoding="utf-8")
            (project/"mcp_server"/"server.py").write_text(
                'import json,sys; p=json.loads(sys.argv[3]); b=p.get("batch"); '
                'print(json.dumps({**p,"status":"validated" if b and b["dry_run"] else "completed",'
                '"dry_run":b["dry_run"] if b else None,"executed":0 if not b or b["dry_run"] else 1,'
                '"steps":[{"status":"completed","action":b["steps"][0]["action"],'
                '"result":{"story":p["story"],"part":p["part"],"live":{"status":"saved_progress","verified":True}}}] '
                'if b and not b["dry_run"] else []}))',
                encoding="utf-8")
            self.assertEqual(router.default_studio_roots((allowed,)),[project])
            data=root/"data"
            server=build_server(Settings(host="127.0.0.1",port=8645,allowed_roots=(allowed,),
                allow_shell=True,allowed_executables=(Path(sys.executable),),data_dir=data,
                capability_dir=data/"caps",redirect_uris=frozenset(),owner_consent_token=None,
                auth_mode="none",permission_level="full"))
            async def call(tool_name,**kw): return router.decode_result(await server.call_tool(tool_name,kw))
            async def scenario():
                discovered=await call("find_tools",query="adjust camera")
                self.assertEqual(discovered["status"],"completed",discovered)
                self.assertTrue(discovered["results"][0]["production_route"]["studio_available"])
                diag=await call("diagnostics")
                self.assertTrue(diag["results"][0]["tool_routing"]["task_query"])
                self.assertFalse(diag["results"][0]["tool_routing"]["client_catalogue_verified"])
                for query,args in (("adjust camera",self.camera),("adjust pose",self.pose),("save project",self.scope)):
                    r=await call("call_tool",query=query,arguments=args)
                    self.assertEqual(r["status"],"completed",r)
                    self.assertFalse(r["changed"])
                    self.assertEqual(r["results"][0]["outcome"],"validated")
                    self.assertFalse(r["results"][0]["qa_verified"])
                    self.assertEqual(r["results"][0]["receipt"]["exit_code"],0)
                result=await call("call_tool",query="adjust camera",arguments=self.scope)
                self.assertEqual(result["results"][0]["outcome"],"read_only")
                bad=await call("call_tool",query="adjust camera",arguments=self.scope,execute=True)
                self.assertEqual(bad["status"],"failed",bad)
                with patch.dict(os.environ,{"ICLONE_PROJECT_ROOT":str(allowed/"other")}):
                    wrong_root=await call("call_tool",query="save project",arguments=self.scope)
                    self.assertEqual(wrong_root["status"],"failed",wrong_root)
                    self.assertFalse(wrong_root["changed"])
                with patch("mycomp_bot_engine.server.PermissionPolicy.effective_level",return_value="normal"):
                    no_permission=await call("call_tool",query="save project",arguments=self.scope,execute=True)
                    self.assertEqual(no_permission["status"],"failed",no_permission)
                    self.assertFalse(no_permission["changed"])
                    self.assertEqual(no_permission["error"]["code"],"PERMISSION_DENIED")
                # Execution flag verified with a synthetic child only, not native iClone.
                sim=await call("call_tool",query="save project",arguments=self.scope,execute=True)
                self.assertEqual(sim["status"],"completed",sim)
                self.assertEqual(sim["results"][0]["outcome"],"returned_reviewed_step")
                self.assertFalse(sim["results"][0]["qa_verified"])
            try: asyncio.run(scenario())
            finally: server._mycomp_resources.close()

if __name__ == "__main__":
    unittest.main()
