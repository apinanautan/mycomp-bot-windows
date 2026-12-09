import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from mycomp_bot_engine import gen_image as g

class GenImageTests(unittest.TestCase):
    def test_status_and_single_verified_web_result(self):
        with tempfile.TemporaryDirectory() as d:
            directory=Path(d)
            png=io.BytesIO()
            Image.new("RGB",(32,32),"blue").save(png,format="PNG")
            encoded=base64.b64encode(png.getvalue()).decode()
            health={"engine":"chrome","connected":True}
            answer={"engine":"chrome","data":[{"b64_json":encoded}]}
            with patch.object(g,"_relay_root",return_value="http://127.0.0.1:1/test"), \
                 patch.object(g,"_relay_request",side_effect=[health,health,answer]) as relay:
                self.assertEqual(g.run_gen_image(directory,"status",None,"1:1")["status"],"connected")
                self.assertFalse((directory/"generated-images").exists())
                result=g.run_gen_image(directory,"generate","blue square","1:1")
                self.assertEqual(result["status"],"generated")
                self.assertEqual(Path(result["path"]).read_bytes(),png.getvalue())
                self.assertEqual([c.args[1] for c in relay.call_args_list],
                                 ["/v1/health","/v1/health","/v1/images/generations"])
    def test_disconnect_does_not_submit_or_write(self):
        with tempfile.TemporaryDirectory() as d:
            directory=Path(d)
            with patch.object(g,"_relay_root",return_value="http://127.0.0.1:1/test"), \
                 patch.object(g,"_relay_request",return_value={"engine":"chrome","connected":False}) as relay:
                with self.assertRaises(RuntimeError):
                    g.run_gen_image(directory,"generate","blue square","1:1")
                self.assertEqual(relay.call_count,1)
                self.assertFalse((directory/"generated-images").exists())
