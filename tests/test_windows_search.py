"""Regression coverage for the bounded Windows filesystem walk."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from mycomp_bot_engine.filesystem import Filesystem


class WindowsSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / "workspace"
        self.root.mkdir()

    def put(self, name, text="needle\n"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        return path

    def search(self, fs=None, **kwargs):
        return (fs or Filesystem((self.root,)))._search_nt(
            ".", "needle", detailed=True, include=kwargs.pop("include", []),
            exclude=kwargs.pop("exclude", []), max_results=kwargs.pop("max_results", 100)
        )

    def test_prunes_excluded_subtree_before_consuming_file_budget(self):
        for i in range(30):
            self.put(f"generated/nested/{i}.py")
        self.put("src/main.py")
        fs = Filesystem((self.root,), max_search_files=5)
        result = self.search(fs, exclude=["generated/**"], include=["*.py"])
        self.assertEqual([m["relative_path"] for m in result["matches"]], ["src/main.py"])
        self.assertEqual(result["inspected_files"], 1)
        self.assertEqual(result["inspected_directories"], 1)
        self.assertFalse(result["truncated"])

    def test_file_exclusion_does_not_prune_siblings(self):
        self.put("src/x")
        self.put("src/main.py")
        result = self.search(exclude=["src/x"])
        self.assertEqual([m["relative_path"] for m in result["matches"]], ["src/main.py"])

    def test_depth_limit_still_searches_siblings(self):
        self.put("src/main.py")
        self.put("src/deep/hidden.py")
        self.put("root.py")
        result = self.search(Filesystem((self.root,), max_search_depth=1))
        self.assertEqual({m["relative_path"] for m in result["matches"]}, {"src/main.py", "root.py"})
        self.assertTrue(result["truncated"])

    def test_protected_tree_and_file_limits(self):
        self.put("control/private.txt")
        self.put("src/large.py", "needle" * 20)
        self.put("src/small.py", "needle\r\nneedle")
        fs = Filesystem((self.root,), protected_paths=(self.root / "control",), max_read_bytes=32)
        result = self.search(fs)
        self.assertEqual([(m["relative_path"], m["line"]) for m in result["matches"]],
                         [("src/small.py", 1), ("src/small.py", 2)])
        self.assertEqual(result["inspected_directories"], 1)

    def test_result_and_directory_caps(self):
        self.put("a/one.py", "needle\nneedle")
        self.put("b/two.py")
        result = self.search(max_results=1)
        self.assertEqual(len(result["matches"]), 1)
        self.assertTrue(result["truncated"])
        result = self.search(Filesystem((self.root,), max_search_directories=1))
        self.assertEqual(result["inspected_directories"], 1)
        self.assertTrue(result["truncated"])

    def test_external_symlink_is_not_read(self):
        outside = self.root.parent / "outside.txt"
        outside.write_text("needle", encoding="utf-8")
        try:
            (self.root / "alias.txt").symlink_to(outside)
        except OSError as error:
            self.skipTest(f"symlinks unavailable: {error}")
        self.put("real.txt")
        result = self.search()
        self.assertEqual([m["relative_path"] for m in result["matches"]], ["real.txt"])

    @unittest.skipUnless(os.name == "nt", "NTFS junction test")
    def test_external_junction_is_not_traversed(self):
        outside = self.root.parent / "outside-dir"
        outside.mkdir()
        (outside / "private.txt").write_text("needle", encoding="utf-8")
        junction = self.root / "alias"
        completed = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
            capture_output=True, check=False,
        )
        if completed.returncode:
            self.skipTest("NTFS junction creation unavailable")
        self.addCleanup(os.rmdir, junction)
        self.put("real.txt")
        result = self.search()
        self.assertEqual([m["relative_path"] for m in result["matches"]], ["real.txt"])
        self.assertEqual(result["inspected_directories"], 0)


if __name__ == "__main__":
    unittest.main()
