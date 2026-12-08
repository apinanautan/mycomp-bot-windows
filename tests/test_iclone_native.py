"""Contract tests with a simulated RLPy scene; no installed iClone project is touched."""
import asyncio
import builtins
import json
import math
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from mycomp_bot_engine import iclone_native as n
from mycomp_bot_engine.config import Settings
from mycomp_bot_engine.server import build_server

class Time:
    def __init__(self, v): self.v=v
    def ToFloat(self): return float(self.v)
    @classmethod
    def FromValue(cls,v): return cls(v)
    @staticmethod
    def GetFrameIndex(t,fps): return round(t.v/6000*fps)

class Transform:
    def __init__(self):
        self.t=SimpleNamespace(x=0.,y=0.,z=0.)
        self.r=SimpleNamespace(x=0.,y=0.,z=0.,w=1.)
        self.s=SimpleNamespace(x=1.,y=1.,z=1.)
    def T(self): return self.t
    def R(self): return self.r
    def S(self): return self.s
    def copy(self,other):
        for attr in ("t","r","s"):
            vars(getattr(self,attr)).update(vars(getattr(other,attr)))

class Key:
    def __init__(self): self.time=Time(0); self.tr=Transform()
    def GetTime(self): return self.time
    def GetTransform(self): return self.tr
    def GetTransitionType(self): return "linear"
    def GetTransitionStrength(self): return 50.0


class Control:
    def __init__(self): self.tr=Transform()
    def GetKeyCount(self): return 2
    def GetTransformKeyAt(self,index,key):
        key.time=Time(index*6000);key.tr.copy(self.tr);return 1
    def GetValue(self,t,tr): tr.copy(self.tr); return 1
    def SetValue(self,t,tr): self.tr.copy(tr); return 1

class Clip:
    def __init__(self): self.transition=Time(0)
    def GetTransitionRange(self): return self.transition
    def SetTransitionRange(self,t): self.transition=t; return 1
    def GetClipLength(self): return Time(12000)
    def GetSpeed(self): return 1.25
    def GetLoopCount(self): return 2
    def GetStartOffset(self): return Time(1500)
    def GetLength(self): return Time(9000)
    def GetLastKeyTime(self): return Time(9000)
    def ClipTimeToSceneTime(self,t): return Time(t.v+6000)
    def GetControl(self,key,bone): return Control()

class Component:
    def __init__(self): self.clips=[Clip(),Clip()]
    def GetClipCount(self): return len(self.clips)
    def GetClip(self,i): return self.clips[i]
    def GetRootBone(self): return SimpleNamespace(GetName=lambda:"Root")

class Obj:
    def __init__(self,name,group):
        self.name=name; self.group=group; self.control=Control(); self.lens=50.;self.multiplier=1.;self.comp=Component()
    def GetName(self): return self.name
    def SetName(self,name): self.name=name;return 1
    def GetControl(self,name): return self.control
    def WorldTransform(self): return self.control.tr
    def GetFocalLength(self,t): return self.lens
    def SetFocalLength(self,t,v): self.lens=v;return 1
    def GetMultiplier(self): return self.multiplier
    def SetMultiplier(self,t,v): self.multiplier=v;return 1
    def Update(self): pass
    def Clone(self):
        new=Obj(self.name,self.group);self.group.append(new);return new
    def GetMeshNames(self): return ["mesh"]
    def GetMaterialComponent(self): return SimpleNamespace(GetMaterialNames=lambda mesh:["skin","cloth"])
    def GetSkeletonComponent(self): return self.comp
    def GetFaceComponent(self): return self.comp
    def GetVisemeComponent(self): return self.comp

def fake_rl():
    actors=[];props=[];cams=[];lights=[]
    for name,group in [("Actor",actors),("Prop",props),("Cam",cams),("Light",lights)]:
        group.append(Obj(name,group))
    state={"camera":cams[0],"time":Time(6000),"selection":[],"switch":[]}
    def put(key,val): state[key]=val;return 1
    def switch(t,obj): state["switch"].append(Time.GetFrameIndex(t,60));return 1
    scene=SimpleNamespace(GetAvatars=lambda:actors,GetProps=lambda:props,GetCameras=lambda:cams,
        FindObjects=lambda typ:lights,GetSelectedObjects=lambda:state["selection"],
        GetCurrentCamera=lambda:state["camera"],SelectObject=lambda o:put("selection",[o]),
        SetCurrentCamera=lambda o:put("camera",o),AddSwitchCameraKey=switch,
        GetSwitchCameraFrameIndexs=lambda fps:state["switch"])
    class Fps:
        def GetFrameIndex(self,t): return round(t.v/6000*60)
    fps=Fps()
    g=SimpleNamespace(GetTime=lambda:state["time"],GetFps=lambda:fps,
        GetStartTime=lambda:Time(0),GetEndTime=lambda:Time(60000),GetProjectLength=lambda:Time(60000),
        SetTime=lambda t:put("time",t))
    return SimpleNamespace(RScene=scene,RGlobal=g,RTime=Time,RTransform=Transform,
        RStatus=SimpleNamespace(Success=1,Failure=-1),EObjectType_Light=7,
        GetFrameIndex=lambda t,fps:fps.GetFrameIndex(t),
        IndexedFrameTime=lambda frame,fps:Time(round(frame*6000/60)),RTransformKey=Key)

class NativeContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"runtime"/"iclone-native"
        self.rl=fake_rl()
    def test_all_twenty_actions(self):
        examples={
          "status":{},"scene":{},"selection":{},"timeline":{},
          "list_objects":{"kind":"avatar"},"inspect":{"kind":"prop","name":"Prop"},
          "camera_info":{"name":"Cam"},"light_info":{"name":"Light"},
          "materials":{"kind":"avatar","name":"Actor"},"motion_info":{"name":"Actor"},
          "animation_keys":{"kind":"camera","name":"Cam","frames":[0,30,60]},
          "motion_layer_keys":{"name":"Actor","clip_index":0},
          "select_object":{"kind":"avatar","name":"Actor"},"set_time":{"seconds":2},
          "activate_camera":{"name":"Cam"},"clone_camera":{"name":"Cam","new_name":"Cam2"},
          "camera_set_lens":{"name":"Cam","seconds":1,"focal_length_mm":85},
          "camera_aim":{"name":"Cam","seconds":1,"position_cm":[0,-100,150],"target_cm":[0,0,150]},
          "camera_switch_key":{"name":"Cam","seconds":2},
          "object_set_position":{"kind":"prop","name":"Prop","seconds":1,"position_cm":[1,2,3]},
          "light_set_multiplier":{"name":"Light","seconds":1,"multiplier":0.5},
          "motion_set_transition":{"name":"Actor","clip_index":1,"transition_seconds":0.3}}
        self.assertEqual(set(examples),set(n.FIELDS))
        for action,args in examples.items():
            with self.subTest(action=action):
                val=n.dispatch(self.rl,action,args)
                self.assertIsInstance(val,dict)
                json.dumps(val,allow_nan=False)
        self.assertEqual(n.dispatch(self.rl,"camera_info",{"name":"Cam"})["focal_length_mm"],85)
        self.assertEqual(n.dispatch(self.rl,"inspect",{"kind":"prop","name":"Prop"})["world_transform"]["position_cm"],[1.,2.,3.])
        self.assertEqual(n.dispatch(self.rl,"timeline",{})["frame"],120)
        self.assertEqual(n.dispatch(self.rl,"timeline",{})["fps"],60.0)
        light=n.dispatch(self.rl,"light_info",{"name":"Light","seconds":1})
        self.assertEqual(light["multiplier"],0.5)
        self.assertEqual(light["multiplier_seconds"],2.0)
        self.assertEqual(n.dispatch(self.rl,"motion_info",{"name":"Actor"})["items"][1]["transition_seconds"],0.3)
    def test_animation_keys_sample_without_moving_playhead(self):
        before=n._timeline(self.rl)
        report=n.dispatch(self.rl,"animation_keys",{"kind":"camera","name":"Cam","limit":1,"offset":1,"frames":[0,30,60]})
        self.assertEqual(report["total"],2)
        self.assertEqual(report["items"][0]["scene_frame"],60)
        self.assertEqual([s["seconds"] for s in report["samples"]],[0,0.5,1])
        self.assertEqual(n._timeline(self.rl),before)
        clip=n.dispatch(self.rl,"motion_info",{"name":"Actor","limit":1})["items"][0]
        self.assertEqual(clip["clip_length_seconds"],2)
        self.assertEqual(clip["clip_zero_scene_frame"],60)
        self.assertEqual(clip["speed"],1.25)
        self.assertEqual(clip["loop_count"],2)
        self.assertEqual(clip["start_offset_seconds"],0.25)
        layer=n.dispatch(self.rl,"motion_layer_keys",{"name":"Actor","clip_index":0})
        self.assertEqual(layer["items"][1]["scene_frame"],120)
        self.assertEqual(layer["time_domain"],"clip")
        self.assertEqual(n._timeline(self.rl),before)
        for frames in ([True],[1,1],list(range(33)),[-1],[601]):
            with self.assertRaises(ValueError):
                n.dispatch(self.rl,"animation_keys",{"kind":"camera","name":"Cam","frames":frames})

    def test_native_frame_conversion_at_supported_rates(self):
        for fps in (24, 25, 30, 60, 120):
            with self.subTest(fps=fps):
                self.rl.RGlobal.GetFps=lambda:fps
                self.rl.GetFrameIndex=lambda t,r:round(t.v*r/6000)
                self.rl.IndexedFrameTime=lambda frame,r:Time(round(frame*6000/r))
                self.assertEqual(n._seconds(n._frame_time(self.rl,fps)),1.0)
                self.assertEqual(n._frame_index(self.rl,n._frame_time(self.rl,fps+1)),fps+1)

    def test_reject_transform_write_that_silently_does_nothing(self):
        control=self.rl.RScene.GetProps()[0].control
        control.SetValue=lambda t,tr:1
        with self.assertRaisesRegex(RuntimeError,"position readback"):
            n.dispatch(self.rl,"object_set_position",{"kind":"prop","name":"Prop","seconds":1,"position_cm":[10,20,30]})

    def test_validation_is_idempotent(self):
        for action,args in [("camera_info",{"name":"Cam"}),("light_info",{"name":"Light"}),("list_objects",{"kind":"prop"}),("motion_info",{"name":"Actor"})]:
            once=n.validate(action,args);self.assertEqual(n.validate(action,once),once)
    def test_invalid_parameters_and_ambiguous_targets(self):
        for action,args in [("exec",{}),("status",{"script":"x"}),("camera_set_lens",{"name":"Cam","seconds":0,"focal_length_mm":float("nan")}),
                            ("camera_aim",{"name":"Cam","seconds":0,"position_cm":[0,0,0],"target_cm":[0,0,0]}),("set_time",{"seconds":True})]:
            with self.subTest(action=action),self.assertRaises(ValueError):n.validate(action,args)
        self.rl.RScene.GetCameras()[0].Clone()
        with self.assertRaises(ValueError):n.dispatch(self.rl,"camera_info",{"name":"Cam"})
        with self.assertRaises(ValueError):n.dispatch(self.rl,"set_time",{"seconds":11})
    def test_stale_heartbeat_and_stop(self):
        self.root.mkdir(parents=True)
        n._atomic(self.root/"ready.json",{"protocol":1,"session":"a"*32,"heartbeat":time.time()-30,"pid":10})
        with self.assertRaises(ConnectionError): n.request(self.root,"status",{})
        (self.root.parent/"ui-stop-request.json").touch()
        with self.assertRaises(PermissionError):n.request(self.root,"status",{})
    def test_timeout_has_no_automatic_replay(self):
        self.root.mkdir(parents=True)
        for d in ("requests","responses"):(self.root/d).mkdir()
        n._atomic(self.root/"ready.json",{"protocol":1,"session":"a"*32,"heartbeat":time.time(),"pid":10,"allow_write":True})
        with self.assertRaises(n.NativeBridgeError):n.request(self.root,"set_time",{"seconds":1},timeout=.5,allow_write=True,expected_session="a"*32)
        self.assertEqual(list((self.root/"requests").glob("*.json")),[])
    def test_wrong_session_and_readonly_gate(self):
        self.root.mkdir(parents=True)
        n._atomic(self.root/"ready.json",{"protocol":1,"session":"a"*32,"heartbeat":time.time(),"pid":10,"allow_write":False})
        with self.assertRaises(PermissionError):n.request(self.root,"set_time",{"seconds":1},allow_write=True,expected_session="a"*32)
        n._atomic(self.root/"ready.json",{"protocol":1,"session":"a"*32,"heartbeat":time.time(),"pid":10,"allow_write":True})
        with self.assertRaises(PermissionError):n.request(self.root,"set_time",{"seconds":1},allow_write=True,expected_session="b"*32)
    def test_worker_request_response_and_worker_write_guard(self):
        class Timer:
            def __init__(self):self.timeout=SimpleNamespace(connect=lambda f:setattr(self,"tick",f))
            def start(self,i):pass
            def stop(self):pass
        app=SimpleNamespace(activeModalWidget=lambda:None,topLevelWidgets=lambda:[])
        qt=SimpleNamespace(QtCore=SimpleNamespace(QTimer=Timer),QtWidgets=SimpleNamespace(QApplication=SimpleNamespace(instance=lambda:app),QProgressDialog=type("Progress",(),{})))
        with patch.dict(sys.modules,{"RLPy":self.rl,"PySide2":qt}),patch.object(builtins,"_dino_native_timers",{},create=True),patch.object(builtins,"_ic8_job_running",False,create=True):
            ready=n.start(self.root,allow_write=False)
            timer=builtins._dino_native_timers[str(self.root.resolve())]
            result={}
            def call():
                try:result["value"]=n.request(self.root,"camera_info",{"name":"Cam"},timeout=2)
                except Exception as e:result["error"]=repr(e)
            thread=threading.Thread(target=call);thread.start()
            while thread.is_alive():
                timer.tick();time.sleep(.01)
            thread.join()
            self.assertEqual(result.get("value",{}).get("data",{}).get("focal_length_mm"),50.,result)
            rid="b"*32
            n._atomic(self.root/"requests"/(rid+".json"),{"protocol":1,"id":rid,"session":ready["session"],"action":"set_time","arguments":{"seconds":2},"allow_write":True,"expires":time.time()+2})
            timer.tick()
            denied=n._read(self.root/"responses"/(rid+".json"))
            self.assertFalse(denied["ok"]);self.assertIn("read-only",denied["error"])
            self.assertEqual(n.dispatch(self.rl,"timeline",{})["seconds"],1.)
    def test_missing_optional_iclone_does_not_break_other_tools(self):
        home=Path(self.tmp.name); allowed=home/"allowed";allowed.mkdir()
        data=home/"no-iclone"
        server=build_server(Settings(host="127.0.0.1",port=8645,allowed_roots=(allowed,),allow_shell=False,
            allowed_executables=(),data_dir=data,capability_dir=data/"capabilities",redirect_uris=frozenset(),
            owner_consent_token=None,auth_mode="none",permission_level="normal"))
        try:
            tool=server._tool_manager.get_tool("iclone_native").fn
            result=asyncio.run(tool(action="status"))
            self.assertEqual(result["status"],"completed")
            self.assertFalse(result["results"][0]["available"])
            self.assertFalse(result["changed"])
            self.assertFalse((data/"runtime"/"iclone-native").exists())
            diagnostic=asyncio.run(server._tool_manager.get_tool("diagnostics").fn())
            self.assertEqual(diagnostic["status"],"completed")
        finally:
            server._mycomp_resources.close()

    def test_mcp_surface_and_policy(self):
        home=Path(self.tmp.name);allow=home/"allowed";allow.mkdir()
        def make(level):
            data=home/level
            return build_server(Settings(host="127.0.0.1",port=8645,allowed_roots=(allow,),allow_shell=False,
                allowed_executables=(),data_dir=data,capability_dir=data/"capabilities",redirect_uris=frozenset(),
                owner_consent_token=None,auth_mode="none",permission_level=level))
        for level in ("normal","elevated","full"):
            srv=make(level)
            try:
                tools={t.name:t for t in asyncio.run(srv.list_tools())}
                self.assertEqual(len(tools),17)
                self.assertEqual(set(tools["iclone_native"].inputSchema["properties"]["action"]["enum"]),set(n.FIELDS))
                fn=srv._tool_manager.get_tool("iclone_native").fn
                with patch.object(n,"request",return_value={"data":{"ok":True}}) as req:
                    read=asyncio.run(fn(action="scene"));self.assertEqual(read["status"],"completed")
                    denied=asyncio.run(fn(action="set_time",seconds=2));self.assertEqual(denied["status"],"failed")
                    before=req.call_count
                    write=asyncio.run(fn(action="set_time",seconds=2,allow_write=True,expected_session="a"*32))
                    self.assertEqual(write["status"],"failed")
                    self.assertFalse(write["changed"])
                    self.assertEqual(req.call_count,before)
                    status=asyncio.run(fn(action="status"))
                    self.assertEqual(status["status"],"completed")
                    self.assertFalse(status["results"][0]["write_enabled"])
                    self.assertFalse(req.call_args.kwargs["allow_write"])
                    req.return_value={"data":{"actions":["status","scene","motion_info","set_time"]}}
                    legacy=asyncio.run(fn(action="status"))["results"][0]
                    self.assertEqual(legacy["supported_read_actions"],["motion_info","scene","status"])
                    self.assertIn("animation_keys",legacy["unavailable_read_actions"])
                    self.assertIn("set_time",legacy["disabled_write_actions"])
                    self.assertNotIn("set_time",legacy["data"]["actions"])
                    req.return_value={"data":{"actions":sorted(n.FIELDS)}}
                    modern=asyncio.run(fn(action="status"))["results"][0]
                    self.assertEqual(modern["experimental_read_actions"],["animation_keys","motion_layer_keys"])
                    self.assertEqual(set(modern["supported_read_actions"]),n.READ)
                with patch.object(n,"request",side_effect=n.NativeBridgeError("uncertain")):
                    fail=asyncio.run(fn(action="scene"));self.assertEqual(fail["status"],"failed");self.assertFalse(fail["error"]["retryable"])
            finally:srv._mycomp_resources.close()

if __name__=="__main__":unittest.main()
