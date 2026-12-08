import json
from pathlib import Path
import tempfile
import unittest
from mycomp_bot_engine import shared_instructions as shared

class SharedInstructionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def test_default_read_has_no_side_effects(self):
        record=shared.read_shared(self.root)
        self.assertEqual(record["source"],"bundled_default")
        self.assertEqual(record["status"],"ready")
        self.assertIn("diagnostics",record["text"])
        self.assertEqual(list(self.root.iterdir()),[])
        self.assertEqual(shared.save_shared(self.root,record["text"],record["revision"]),record)
        self.assertEqual(list(self.root.iterdir()),[])

    def test_save_reload_and_stale_revision(self):
        original=shared.read_shared(self.root)
        new=shared.save_shared(self.root,"Read the current project state.\r\n",original["revision"])
        self.assertEqual(new["text"],"Read the current project state.\n")
        self.assertEqual(new["source"],"owner")
        self.assertNotEqual(new["revision"],original["revision"])
        self.assertEqual(shared.read_shared(self.root),new)
        with self.assertRaises(ValueError):
            shared.save_shared(self.root,"Stale draft",original["revision"])
        self.assertEqual(shared.read_shared(self.root),new)
        self.assertEqual([p.name for p in self.root.iterdir()],[shared.FILENAME])

    def test_invalid_input_and_corrupt_record(self):
        revision=shared.read_shared(self.root)["revision"]
        for text in ("", "\0", "x"*(shared.MAX_BYTES+1)):
            with self.assertRaises(ValueError):
                shared.save_shared(self.root,text,revision)
        self.assertEqual(list(self.root.iterdir()),[])
        path=self.root/shared.FILENAME
        path.write_bytes(b"\xff")
        self.assertEqual(shared.read_shared(self.root)["status"],"invalid_or_unreadable")
        self.assertIsNone(shared.read_shared(self.root)["text"])
        with self.assertRaises(ValueError):
            shared.save_shared(self.root,"No replacement",revision)
        self.assertEqual(path.read_bytes(),b"\xff")

    def test_failed_atomic_save_preserves_existing_record(self):
        from unittest.mock import patch
        current=shared.read_shared(self.root)
        saved=shared.save_shared(self.root,"Keep original.",current["revision"])
        with patch.object(shared.os,"replace",side_effect=PermissionError("locked fixture")):
            with self.assertRaises(PermissionError):
                shared.save_shared(self.root,"Do not lose previous rules.",saved["revision"])
        self.assertEqual(shared.read_shared(self.root),saved)
        self.assertEqual([p.name for p in self.root.iterdir()],[shared.FILENAME])

    def test_main_and_tray_editor_entrypoints(self):
        root=Path(__file__).resolve().parents[1]
        gui=(root/"windows/MyCompBot.py").read_text(encoding="utf-8")
        self.assertIn('text="Instructions", command=self._show_instructions',gui)
        self.assertIn('pystray.MenuItem("Instructions"',gui)
        self.assertIn("instruction_editor.show(self, APP_DATA)",gui)

    def test_directory_in_place_of_record_is_not_read(self):
        (self.root/shared.FILENAME).mkdir()
        self.assertEqual(shared.read_shared(self.root)["status"],"invalid_or_unreadable")
