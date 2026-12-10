import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from mycomp_bot_engine import fastsh_status as f


class FastshStatusTests(unittest.TestCase):
    def test_owner_staged_binary_and_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = b"verified test fixture"
            with patch.object(f, "SIZE", len(data)), patch.object(f, "SHA256", hashlib.sha256(data).hexdigest()):
                if f.os.name != "nt":
                    self.assertEqual(f.fastsh_status(root, shell_enabled=True, full_control=True)["status"], "unsupported_platform")
                    return
                self.assertEqual(f.fastsh_status(root, shell_enabled=True, full_control=True)["status"], "not_installed")
                for a, b in ((False, True), (True, False), (False, False)):
                    self.assertEqual(f.fastsh_status(root, shell_enabled=a, full_control=b), {"status": "unavailable", "reason": "existing full-control shell permission required"})
                exe = root / "fastsh" / "fastsh.exe"
                exe.parent.mkdir()
                exe.write_bytes(data)
                result = f.fastsh_status(root, shell_enabled=True, full_control=True)
                self.assertEqual(result["status"], "verified_binary")
                self.assertEqual(result["route"], "shell")
                self.assertEqual(Path(result["executable"]), exe.resolve())
                self.assertEqual(f.fastsh_status(root, shell_enabled=True, full_control=False)["status"], "unavailable")
                exe.write_bytes(b"x" * len(data))
                self.assertEqual(f.fastsh_status(root, shell_enabled=True, full_control=True)["status"], "unverified_binary")
                exe.write_bytes(b"x")
                self.assertEqual(f.fastsh_status(root, shell_enabled=True, full_control=True)["status"], "unverified_binary")


if __name__ == "__main__":
    unittest.main()
