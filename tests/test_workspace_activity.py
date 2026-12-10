import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from mycomp_bot_engine.database import Database
from mycomp_bot_engine.jobs import Shell
from mycomp_bot_engine.workspace_activity import observe_call, safe_text, scope_from, MASK

class Sink:
    def __init__(self): self.events=[]
    def _record(self,event,**kw): self.events.append((event,kw))

class WorkspaceActivityTests(unittest.TestCase):
    def test_redaction_and_scope(self):
        self.assertEqual(safe_text("Authorization: Bearer ABC"),MASK)
        self.assertEqual(safe_text("read auth.json"),MASK)
        self.assertEqual(scope_from({"workspace":{"story":"../bad","part":1}}).get("story"),None)
        self.assertEqual(scope_from({"workspace":{"story":"Film","part":7,"display_safe":True}})["part"],7)

    def test_cc5_scope_uses_selected_actor_and_step_without_iclone_part(self):
        w = {"workflow": "cc5", "story": "story_sample", "actor": "actor_sample", "step": "fit"}
        self.assertEqual(scope_from({"workspace": w}), {**w, "display_safe": False})
        for bad in ("../other", "access_token", None):
            invalid = scope_from({"workspace": {**w, "actor": bad, "part": 7}})
            self.assertNotIn("actor", invalid)
            self.assertNotIn("story", invalid)
            self.assertNotIn("part", invalid)
        self.assertNotIn("part", scope_from({"workspace": {**w, "part": 7}}))
        self.assertNotIn("story", scope_from({"workspace": {"workflow":"unknown","story":"Film","part":7}}))

    def test_nonzero_exit_is_failure_in_workspace_not_a_changed_tool_response(self):
        sink = Sink()
        def shell(**kwargs):
            return {"status": "completed", "results": [{"result": {"state": "finished", "exit_code": 7}}]}
        result = observe_call(sink, shell, {})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(sink.events[-1][1]["status"], "failed")
        self.assertEqual(sink.events[-1][1]["exit_code"], 7)

    def test_observed_result_and_secret_not_copied(self):
        sink=Sink()
        def shell(**kwargs):return {"status":"completed","task_id":"abc","results":[{"result":{"exit_code":0,"state":"finished"}}]}
        r=observe_call(sink,shell,{"executable":"python","arguments":["-c","print('hello')"],"metadata":{"workspace":{"story":"Film","part":7,"display_safe":True}}})
        self.assertEqual(r["task_id"],"abc")
        self.assertIn("print('hello')",sink.events[0][1]["command"])
        self.assertEqual(sink.events[-1][1]["exit_code"],0)
        sink=Sink()
        observe_call(sink,shell,{"executable":"python","arguments":["--password","FAKE-SENSITIVE-VALUE"],"metadata":{"workspace":{"display_safe":True}}})
        self.assertNotIn("FAKE-SENSITIVE-VALUE",json.dumps(sink.events))
        self.assertEqual(sink.events[0][1]["command"],MASK)

    def test_real_child_live_output_then_finish(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);db=Database(root/"state")
            runner=Shell(True,(),db,65536)
            sink=Sink()
            try:
                def shell(**kwargs):
                    launched=runner.run("background",[sys.executable,"-u","-c",
                        "import time; print('workspace-live-probe',flush=True); time.sleep(1.8); print('done',flush=True)"],root,unrestricted=True)
                    return {"status":"completed","task_id":launched["job_id"]}
                res=observe_call(sink,shell,{"executable":sys.executable,"arguments":["-u","-c","safe diagnostic"],"metadata":{"workspace":{"story":"Film","part":7,"display_safe":True}}})
                jid=res["task_id"];deadline=time.monotonic()+1.5;live=None
                while time.monotonic()<deadline:
                    row=db.job(jid)
                    if row["state"]=="running" and "workspace-live-probe" in row.get("workspace_display",{}).get("stdout",""):
                        live=row;break
                    time.sleep(.05)
                self.assertIsNotNone(live,"Actual flushed output must be visible while process is running")
                self.assertEqual(live["workspace"]["scope"]["part"],7)
                self.assertEqual(live["workspace"]["call_id"],sink.events[0][1]["call_id"])
                row=runner.control("wait",jid,timeout_seconds=5)
                self.assertEqual(row["state"],"finished")
                self.assertEqual(row["exit_code"],0)
                self.assertIn("done",row["workspace_display"]["stdout"])
                self.assertGreater(row["finished_at"],row["started"])
                print("LIVE_CHILD_PROOF",jid,"running output observed; exit",row["exit_code"])
            finally:
                runner.shutdown();db.close()

    def test_no_opt_in_no_code(self):
        sink=Sink()
        def shell(**kwargs):return {"status":"completed"}
        observe_call(sink,shell,{"executable":"python","arguments":["-c","PRIVATE_TEXT"]})
        self.assertNotIn("PRIVATE_TEXT",json.dumps(sink.events))


    def test_observer_failure_does_not_replay_or_change_result(self):
        class BrokenSink:
            def _record(self,*a,**kw):raise RuntimeError("observer unavailable")
        called=[]
        def tool(**kwargs):
            called.append(True)
            return {"status":"completed","results":None}
        self.assertEqual(observe_call(BrokenSink(),tool,{}),{"status":"completed","results":None})
        self.assertEqual(called,[True])

    def test_real_mcp_dispatch_and_live_job(self):
        import asyncio
        from mycomp_bot_engine.config import Settings
        from mycomp_bot_engine.server import build_server
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);allowed=root/"allowed";allowed.mkdir()
            data=root/"state"
            server=build_server(Settings(host="127.0.0.1",port=8645,
                allowed_roots=(allowed,),allow_shell=True,allowed_executables=(Path(sys.executable),),
                data_dir=data,capability_dir=data/"capabilities",redirect_uris=frozenset(),
                owner_consent_token=None,auth_mode="none",permission_level="full"))
            res=server._mycomp_resources
            async def call(name,**kw):
                result=await server.call_tool(name,kw)
                if isinstance(result,dict):return result
                return json.loads(result[0][0].text)
            async def scenario():
                diag=await call("diagnostics")
                self.assertEqual(diag["status"],"completed")
                launch=await call("shell",executable=sys.executable,arguments=["-u","-c","import time; print('mcp-live-proof',flush=True); time.sleep(2.5); print('finish',flush=True)"],cwd=str(allowed),execution="background",metadata={"workspace":{"workflow":"cc5","story":"story_sample","actor":"actor_sample","step":"fit","display_safe":True,"run_id":"smoke","task_id":"python"}})
                self.assertEqual(launch["status"],"completed",launch)
                jid=launch["task_id"];deadline=time.monotonic()+2
                while time.monotonic()<deadline:
                    row=res.database.job(jid)
                    if row["state"]=="running" and "mcp-live-proof" in row.get("workspace_display",{}).get("stdout",""):break
                    await asyncio.sleep(.05)
                else:self.fail("Actual MCP child live output not observed")
                row=await asyncio.to_thread(res.shell.control,"wait",jid,timeout_seconds=5)
                self.assertEqual(row["state"],"finished");self.assertEqual(row["exit_code"],0)
                self.assertIn("finish",row["workspace_display"]["stdout"])
                records=[json.loads(x) for x in (data/"runtime/engine.log").read_text(encoding="utf-8").splitlines()]
                starts=[x for x in records if x.get("event")=="workspace_tool_started" and x.get("tool")=="shell"]
                self.assertEqual(row["workspace"]["call_id"],starts[-1]["call_id"])
                self.assertEqual(row["workspace"]["scope"]["actor"],"actor_sample")
                self.assertEqual(starts[-1]["scope"]["step"],"fit")
                self.assertTrue(any(x.get("tool")=="diagnostics" and x.get("event")=="workspace_tool_finished" for x in records))
                print("MCP_LIVE_PROOF",jid,"exit=0")
            try:asyncio.run(scenario())
            finally:res.close()

    def test_batch_children_have_independent_workspace_receipts(self):
        import asyncio
        from mycomp_bot_engine.config import Settings
        from mycomp_bot_engine.server import build_server
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            allowed = root / "ไทย เว้นวรรค"
            allowed.mkdir()
            data = root / "state"
            server = build_server(Settings(host="127.0.0.1", port=8645,
                allowed_roots=(allowed,), allow_shell=True,
                allowed_executables=(Path(sys.executable),), data_dir=data,
                capability_dir=data/"capabilities", redirect_uris=frozenset(),
                owner_consent_token=None, auth_mode="none", permission_level="full"))
            res = server._mycomp_resources
            def step(actor, code):
                return {"kind": "shell", "executable": sys.executable,
                    "arguments": ["-X", "utf8", "-c", code],
                    "cwd": str(allowed), "execution": "foreground",
                    "metadata": {"workspace": {"workflow": "cc5",
                        "story": "qa_story", "actor": actor, "step": "fit",
                        "display_safe": True}}}
            async def scenario():
                raw = await server.call_tool("batch_execute", {
                    "steps": [step("actor_a", "print('ทดสอบหนึ่ง')"),
                              step("actor_b", "import sys; print('ทดสอบสอง'); sys.exit(7)"),
                              step("actor_c", "print('not-run')")],
                    "stop_on_error": True})
                result = raw if isinstance(raw, dict) else json.loads(raw[0][0].text)
                self.assertEqual(len(result["results"]), 2, result)
                self.assertTrue(result["results"][0]["ok"])
                self.assertFalse(result["results"][1]["ok"])
                events = [json.loads(line) for line in
                    (data/"runtime/engine.log").read_text(encoding="utf-8").splitlines()]
                parent = next(e for e in events if e.get("event") == "workspace_tool_started"
                              and e.get("tool") == "batch_execute")
                starts = [e for e in events if e.get("event") == "workspace_tool_started"
                          and e.get("parent_call_id") == parent["call_id"]]
                ends = [e for e in events if e.get("event") == "workspace_tool_finished"
                        and e.get("parent_call_id") == parent["call_id"]]
                self.assertEqual([e["batch_index"] for e in starts], [0, 1])
                self.assertEqual([e["scope"]["actor"] for e in starts], ["actor_a", "actor_b"])
                self.assertEqual([e["status"] for e in ends], ["completed", "failed"])
                self.assertEqual([e["exit_code"] for e in ends], [0, 7])
                for start, end, actor, msg in zip(starts, ends, ("actor_a","actor_b"),
                                                  ("ทดสอบหนึ่ง","ทดสอบสอง")):
                    row = res.database.job(end["job_id"])
                    self.assertEqual(row["workspace"]["call_id"], start["call_id"])
                    self.assertEqual(row["workspace"]["scope"]["actor"], actor)
                    self.assertIn(msg, row["workspace_display"]["stdout"])
                    self.assertGreaterEqual(row["finished_at"], row["started"])
                print("BATCH_CHILD_PROOF", [e["job_id"] for e in ends])
            try: asyncio.run(scenario())
            finally: res.close()

    def test_cancel_retains_live_output_and_terminal_timestamp(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); db = Database(root/"state")
            runner = Shell(True, (), db, 65536)
            sink = Sink()
            try:
                def shell(**kwargs):
                    return runner.run("background", [sys.executable, "-u", "-c",
                        "import time; print('cancel-proof',flush=True); time.sleep(20)"],
                        root, unrestricted=True)
                args = {"executable": sys.executable, "arguments": ["-c", "safe test"],
                        "metadata": {"workspace": {"story": "Film", "part": 2,
                                                  "display_safe": True}}}
                jid = observe_call(sink, shell, args)["job_id"]
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    row = db.job(jid)
                    if "cancel-proof" in row.get("workspace_display",{}).get("stdout",""):
                        break
                    time.sleep(.05)
                else: self.fail("cancel test did not observe actual live output")
                runner.control("cancel", jid, unrestricted=True)
                row = db.job(jid)
                self.assertEqual(row["state"], "cancelled")
                self.assertGreaterEqual(row["finished_at"], row["started"])
                self.assertIn("cancel-proof", row["workspace_display"]["stdout"])
                self.assertEqual(row["workspace"]["scope"]["part"], 2)
                print("CANCEL_PROOF", jid)
            finally:
                runner.shutdown(); db.close()

    def test_masked_command_never_enables_output_display(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); db = Database(root/"state")
            runner = Shell(True, (), db, 65536)
            sink = Sink()
            try:
                def shell(**kwargs):
                    return runner.run("foreground", [sys.executable, "-c",
                        "print('harmless fixture')"], root, unrestricted=True)
                args = {"executable": sys.executable,
                        "arguments": ["--password", "fixture-only"],
                        "metadata": {"workspace": {"story": "Film", "part": 2,
                                                  "display_safe": True}}}
                result = observe_call(sink, shell, args)
                row = db.job(result["job_id"])
                self.assertEqual(row["workspace"]["command"], MASK)
                self.assertFalse(row["workspace"]["scope"]["display_safe"])
                self.assertNotIn("workspace_display", row)
                self.assertEqual(row["exit_code"], 0)
            finally:
                runner.shutdown(); db.close()

    def test_foreground_timeout_preserves_scoped_receipt_without_replay(self):
        import sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); db = Database(root/"state")
            runner = Shell(True, (), db, 65536)
            sink = Sink(); invoked = []
            try:
                def shell(**kwargs):
                    invoked.append(True)
                    return runner.run("foreground", [sys.executable, "-u", "-c",
                        "import time; print('timeout-proof',flush=True); time.sleep(20)"],
                        root, timeout_seconds=.8, unrestricted=True)
                args = {"executable": sys.executable, "arguments": ["-c", "safe test"],
                        "metadata": {"workspace": {"workflow":"cc5","story":"qa_story",
                            "actor":"qa_actor","step":"fit","display_safe":True}}}
                with self.assertRaises(TimeoutError):
                    observe_call(sink, shell, args)
                with closing(sqlite3.connect(db.path)) as c:
                    ids = c.execute("SELECT id FROM jobs WHERE state='timed_out'").fetchall()
                self.assertEqual(len(ids),1)
                row = db.job(ids[0][0])
                self.assertEqual(row["workspace"]["scope"]["actor"],"qa_actor")
                self.assertGreaterEqual(row["finished_at"],row["started"])
                self.assertIn("timeout-proof",row["workspace_display"]["stdout"])
                self.assertEqual(invoked,[True])
                print("TIMEOUT_PROOF",ids[0][0])
            finally:
                runner.shutdown(); db.close()

    def test_auto_route_keeps_scope_and_withholds_truncated_source(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); db = Database(root/"state")
            runner = Shell(True, (), db, 4096)
            sink = Sink()
            try:
                def shell(**kwargs):
                    return runner.run("auto", [sys.executable,"-X","utf8","-u","-c",
                        "import time,sys; time.sleep(.6); print('A'*20000); print('ตรวจสอบ',file=sys.stderr)"],
                        root,timeout_seconds=.01,unrestricted=True)
                args = {"executable":sys.executable,"arguments":["-c","safe test"],
                        "metadata":{"workspace":{"story":"Film","part":2,"display_safe":True}}}
                started = observe_call(sink,shell,args)
                jid = started["job_id"]
                self.assertEqual(started["state"],"running")
                row = runner.control("wait",jid,timeout_seconds=5)
                self.assertEqual(row["state"],"finished")
                self.assertEqual(row["exit_code"],0)
                self.assertTrue(row["stdout_truncated"])
                self.assertEqual(row["workspace_display"]["stdout"],"[withheld: source output truncated]")
                self.assertIn("ตรวจสอบ",row["workspace_display"]["stderr"])
                self.assertEqual(row["workspace"]["scope"]["part"],2)
                print("AUTO_TRUNCATION_PROOF",jid)
            finally:
                runner.shutdown(); db.close()

if __name__=="__main__":unittest.main()
