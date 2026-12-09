import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from mycomp_bot_engine.safe_hair import run_safe_hair, runtime_paths


class SafeHairTests(unittest.TestCase):
    def test_missing_scope_and_generated_output(self):
        with tempfile.TemporaryDirectory() as td:
            data=Path(td)
            self.assertEqual(run_safe_hair(data,"status")["status"],"runtime_missing")
            with self.assertRaises(PermissionError):
                run_safe_hair(data,"generate","face.png")
            paths=runtime_paths(data)
            root=paths.pop("root")
            for p in paths.values():
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(b"fixture")
            self.assertEqual(run_safe_hair(data,"status")["status"],"runtime_present_unverified")
            with self.assertRaises(ValueError):
                run_safe_hair(data,"generate","../face.png",True)
            (root/"input").mkdir()
            (root/"input/face.png").write_bytes(bytes.fromhex("89504e470d0a1a0a"))
            def mock_inference(args, **kw):
                self.assertEqual(args[1:3],["-m","safe_hair.infer_wild"])
                self.assertEqual(kw["env"]["HF_HUB_OFFLINE"],"1")
                Path(args[-1],"hair.obj").write_text("v 0 0 0")
                return SimpleNamespace(returncode=0)
            with patch("mycomp_bot_engine.safe_hair.subprocess.run",side_effect=mock_inference):
                result=run_safe_hair(data,"generate","face.png",True)
            self.assertEqual(result["files"],["hair.obj"])
            self.assertFalse(result["cc5_imported"])
