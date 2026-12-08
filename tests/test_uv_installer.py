import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from windows import app_update as update

class UvInstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"release"
        self.venv=self.root/".venv"
        (self.venv/"Scripts").mkdir(parents=True)
        (self.venv/"Scripts/python.exe").touch()
        (self.venv/"pyvenv.cfg").write_text("test fixture")
        (self.root/"requirements.lock").write_text("# fixture")
        self.data=Path(self.tmp.name)/"data"
        self.log=io.StringIO()
        self.uv=Path(self.tmp.name)/"uv.exe"
        self.uv.write_bytes(b"fixture")
    def test_verified_existing_uv_reused_without_download(self):
        with patch.object(update.os,"name","nt"), patch.object(update.platform,"machine",return_value="AMD64"), patch.object(update.shutil,"which",return_value=str(self.uv)), patch.object(update,"UV_EXE_SHA256",hashlib.sha256(b"fixture").hexdigest()), patch.object(update.urllib.request,"urlopen") as network:
            self.assertEqual(update.ensure_uv(self.data,self.log),self.uv)
        network.assert_not_called()
        self.assertFalse(self.data.exists())
    def test_install_targets_only_own_venv_and_records_backend(self):
        with patch.object(update,"ensure_uv",return_value=self.uv),patch.object(update.subprocess,"run") as run:
            update.install_dependencies(self.root,self.log,app_data=self.data)
        commands=[call.args[0] for call in run.call_args_list]
        self.assertEqual(len(commands),3)
        for cmd in commands:
            self.assertEqual(cmd[0],str(self.uv))
            self.assertIn("--no-python-downloads",cmd)
            self.assertIn(str(self.venv/"Scripts/python.exe"),cmd)
            self.assertIn(str(self.data/"uv-cache"),cmd)
        self.assertIn("--require-hashes",commands[0])
        self.assertIn("--no-deps",commands[1])
        self.assertEqual(commands[2][1:3],["pip","check"])
        report=json.loads((self.venv/"mycomp-package-manager.json").read_text())
        self.assertEqual(report["backend"],"uv")
        self.assertEqual(report["lock_sha256"],hashlib.sha256(b"# fixture").hexdigest())
    def test_uv_failure_does_not_fall_back_or_leave_success_receipt(self):
        receipt=self.venv/"mycomp-package-manager.json"
        receipt.write_text("{}")
        with patch.object(update,"ensure_uv",return_value=self.uv),patch.object(update.subprocess,"run",side_effect=subprocess.CalledProcessError(1,["uv"])) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                update.install_dependencies(self.root,self.log,app_data=self.data)
        run.assert_called_once()
        self.assertFalse(receipt.exists())
    def test_pip_only_when_uv_unavailable(self):
        with patch.object(update,"ensure_uv",return_value=None),patch.object(update.subprocess,"run") as run:
            update.install_dependencies(self.root,self.log,app_data=self.data)
        self.assertEqual(len(run.call_args_list),2)
        self.assertIn("--require-hashes",run.call_args_list[0].args[0])
        self.assertEqual(json.loads((self.venv/"mycomp-package-manager.json").read_text())["backend"],"pip")
    def test_nonvenv_refused_before_preparing_uv(self):
        (self.venv/"pyvenv.cfg").unlink()
        with patch.object(update,"ensure_uv") as ensure:
            with self.assertRaises(ValueError):
                update.install_dependencies(self.root,self.log,app_data=self.data)
        ensure.assert_not_called()
    def test_pinned_bootstrap_extracts_only_executable(self):
        import zipfile
        raw=io.BytesIO()
        with zipfile.ZipFile(raw,"w") as z:
            z.writestr("uv-test/uv.exe",b"fixture")
            z.writestr("uv-test/other.exe",b"do not extract")
        archive=raw.getvalue()
        with patch.object(update.platform,"machine",return_value="AMD64"), patch.object(update.Path,"home",return_value=self.root), patch.object(update.shutil,"which",return_value=None), patch.object(update,"UV_ARCHIVE_SIZE",len(archive)), patch.object(update,"UV_ARCHIVE_SHA256",hashlib.sha256(archive).hexdigest()), patch.object(update,"UV_EXE_SHA256",hashlib.sha256(b"fixture").hexdigest()), patch.object(update.urllib.request,"urlopen",return_value=io.BytesIO(archive)) as network:
            path=update.ensure_uv(self.data,self.log)
            self.assertEqual(path,self.data/"optional-tools"/"uv"/update.UV_VERSION/"uv.exe")
            self.assertEqual(path.read_bytes(),b"fixture")
            self.assertEqual(list(path.parent.iterdir()),[path])
            self.assertEqual(update.ensure_uv(self.data,self.log),path)
            network.assert_called_once()
            path.write_bytes(b"unknown local change")
            self.assertIsNone(update.ensure_uv(self.data,self.log))
            self.assertEqual(path.read_bytes(),b"unknown local change")
            network.assert_called_once()
    def test_lock_hash_continuations_are_uv_compatible(self):
        import re
        lock=(Path(__file__).resolve().parents[1]/"requirements.lock").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"--hash=sha256:[0-9a-f]{64}\\(?=\n)",lock))

    def test_invalid_download_is_not_executed_or_installed(self):
        with patch.object(update.platform,"machine",return_value="AMD64"),patch.object(update,"verified_uv",return_value=False),patch.object(update.urllib.request,"urlopen",return_value=io.BytesIO(b"invalid")):
            self.assertIsNone(update.ensure_uv(self.data,self.log))
        self.assertFalse(self.data.exists())
