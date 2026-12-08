"""Regression tests for the ohmyrust-derived report-only workspace audit."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

MODULE = Path(__file__).resolve().parents[1] / "scripts" / "ai-workspace-audit.py"
spec = importlib.util.spec_from_file_location("workspace_audit", MODULE)
audit = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = audit
spec.loader.exec_module(audit)


class WorkspaceAuditTests(unittest.TestCase):
    def setUp(self):
        # On Windows, the ordinary temporary directory is inside protected
        # AppData. Use a disposable test folder in this development workspace.
        self.temp = tempfile.TemporaryDirectory(dir=MODULE.parent.parent)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "work"
        self.root.mkdir()
        (self.root / "target").mkdir()
        (self.root / "target" / "blob.bin").write_bytes(b"x" * (1024 * 1024))
        (self.root / "notes.txt").write_bytes(b"keep")

    def test_upstream_one_mb_fixture_and_dry_run(self):
        report = audit.clean_report(self.root)
        self.assertEqual(report["target_mb_before"], 1.0)
        self.assertEqual(report["target_mb_after"], report["target_mb_before"])
        self.assertEqual(report["entries"][0]["name"], "target")
        self.assertTrue(report["measurement_complete"])
        self.assertFalse(report["applied"])
        self.assertEqual(report["measurement"]["files"], 2)
        self.assertEqual((self.root / "notes.txt").read_bytes(), b"keep")
        self.assertEqual((self.root / "target" / "blob.bin").stat().st_size, 1024*1024)

    def test_threshold_and_incomplete_not_green(self):
        self.assertEqual(audit.clean_report(self.root, min_mb=0.5)["status"], "degraded")
        partial = audit.clean_report(self.root, max_entries=1)
        self.assertEqual(partial["status"], "degraded")
        self.assertFalse(partial["measurement_complete"])

    def test_refuse_invalid_threshold_and_missing_path(self):
        for value in (float("nan"), -1, float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                audit.clean_report(self.root, min_mb=value)
        with self.assertRaises(OSError):
            audit.clean_report(self.root / "absent")

    def test_links_do_not_count_external_file(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (outside / "private.bin").write_bytes(b"z" * (2 * 1024 * 1024))
        link = self.root / "link"
        try:
            if os.name == "nt":
                subprocess.run(
                    ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
                )
            else:
                link.symlink_to(outside, target_is_directory=True)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("Cannot make test link on this environment")
        report = audit.clean_report(self.root)
        self.assertEqual(report["target_mb_before"], 1.0)
        self.assertEqual(report["measurement"]["links_skipped"], 1)
        self.assertFalse(report["measurement_complete"])
        with self.assertRaises(ValueError):
            audit.clean_report(link)
        self.assertTrue((outside / "private.bin").exists())
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()

    def test_rustyfiles_review_rules_are_read_only_and_bounded(self):
        import time
        old=time.time()-20*86400
        for name,content in (("old.BAK",b"1234"),("backup.bak",b"12345678"),
                             ("~$draft.bak",b"x"),("pending.tmp",b"x"),
                             ("recent.bak",b"new"),("keep.txt",b"x")):
            path=self.root/name
            path.write_bytes(content)
            if name!="recent.bak":os.utime(path,(old,old))
        before={p.name:(p.read_bytes(),p.stat().st_mtime_ns) for p in self.root.iterdir() if p.is_file()}
        result=audit.clean_report(self.root,review_extensions=["*.bak"],review_older_days=7,review_limit=1)
        preview=result["review"]
        self.assertEqual(preview["matching_files"],2)
        self.assertEqual(preview["matching_bytes"],12)
        self.assertEqual(preview["rows"][0]["path"],"backup.bak")
        self.assertTrue(preview["truncated"])
        self.assertFalse(preview["applied"])
        self.assertTrue(audit.is_partial_download("x.CRDOWNLOAD"))
        self.assertTrue(audit.is_partial_download(".~lock.x"))
        self.assertEqual(audit.ext_of(".gitignore"),"")
        self.assertEqual(before,{p.name:(p.read_bytes(),p.stat().st_mtime_ns) for p in self.root.iterdir() if p.is_file()})
        with self.assertRaises(ValueError):
            audit.clean_report(self.root,review_extensions=["../invalid"])
        with self.assertRaises(ValueError):
            audit.clean_report(Path.home(),review_extensions=["bak"])

    def test_cli_json_and_no_apply(self):
        proc = subprocess.run([sys.executable, str(MODULE), "--cwd", str(self.root), "--json"],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(json.loads(proc.stdout)["applied"])
        proc = subprocess.run([sys.executable, str(MODULE), "--cwd", str(self.root), "--apply"],
                              capture_output=True, text=True, timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertTrue((self.root / "notes.txt").exists())


if __name__ == "__main__":
    unittest.main()
