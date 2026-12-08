"""Regression tests for typed desktop input and truthful failure reporting."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from mycomp_bot_engine.config import Settings
from mycomp_bot_engine.server import build_server

class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.allowed=self.root/"allowed";self.allowed.mkdir()
    def server(self,level):
        data=self.root/level
        s=build_server(Settings(host="127.0.0.1",port=8645,allowed_roots=(self.allowed,),
             allow_shell=False,allowed_executables=(),data_dir=data,capability_dir=data/"capabilities",
             redirect_uris=frozenset(),owner_consent_token=None,auth_mode="none",permission_level=level))
        self.addCleanup(s._mycomp_resources.close);return s
    def call(self,s,tool,**kw):return asyncio.run(s._tool_manager.get_tool(tool).fn(**kw))
    def test_normal_cannot_smuggle_actions_in_parameters(self):
        s=self.server("normal")
        with patch.object(s._mycomp_resources.capabilities,"execute") as bridge:
            for name,args in [("dom_cdp",{"action":"evaluate","parameters":{"action":"status","expression":"x"}}),
                              ("accessibility",{"action":"click","parameters":{"action":"status"}}),
                              ("batch_execute",{"steps":[{"kind":"accessibility","action":"status","steps":[{"action":"click"}]}]})]:
                with self.subTest(name=name):
                    r=self.call(s,name,**args);self.assertEqual(r["status"],"failed")
            bridge.assert_not_called()
    def test_batch_keyboard_mouse_denied_for_normal(self):
        s=self.server("normal")
        with patch.object(s._mycomp_resources.capabilities,"execute") as bridge:
            result=self.call(s,"batch_execute",steps=[{"kind":"keyboard","action":"press_key","key":"Tab"},{"kind":"mouse","action":"click","x":10,"y":20}])
            self.assertEqual(result["status"],"failed",result);bridge.assert_not_called()
    def test_batch_keyboard_mouse_use_same_permission_and_backend(self):
        s=self.server("elevated")
        with patch.object(s._mycomp_resources.capabilities,"execute",return_value={"ok":True,"result":{"ok":True}}) as bridge:
            result=self.call(s,"batch_execute",steps=[{"kind":"keyboard","action":"press_key","key":"Tab"},{"kind":"mouse","action":"click","x":10,"y":20}])
            self.assertEqual(result["status"],"completed",result);self.assertTrue(result["changed"]);self.assertEqual(bridge.call_count,2)
    def test_input_failure_not_success(self):
        s=self.server("elevated")
        with patch.object(s._mycomp_resources.capabilities,"execute",return_value={"ok":True,"result":{"ok":False,"error":"failed"}}):
            r=self.call(s,"keyboard",action="press_key",key="Tab");self.assertEqual(r["status"],"failed")
            r=self.call(s,"mouse",action="click",x=10,y=20);self.assertEqual(r["status"],"failed")
    def test_host_nested_window_and_ocr_fail_closed(self):
        from windows import MyCompBot as app
        instance=app.MyCompBot.__new__(app.MyCompBot)
        instance.automation=MagicMock();instance.capture=MagicMock()
        bounds={"x":10,"y":20,"width":100,"height":200}
        instance.automation.execute.return_value={"windows":[{"handle":123,"bounds":bounds}]}
        instance.capture.capture.return_value={"path":"qa.png"}
        result=instance._execute_ui({"action":"capture_window","window":{"handle":123}})
        self.assertEqual(result["window"]["handle"],123)
        instance.capture.capture.reset_mock()
        instance.automation.execute.return_value={"windows":[]}
        with self.assertRaises(ValueError):instance._execute_ui({"action":"ocr","window":{"handle":123}})
        instance.capture.capture.assert_not_called()

if __name__=="__main__":unittest.main()
