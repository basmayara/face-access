"""Tests for the saved, encrypted Gmail App Password."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import secret_store  # noqa: E402

FAKE = "abcdefghijklmnop"


@unittest.skipUnless(sys.platform == "win32", "DPAPI is Windows only")
class SecretStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "folder" / "secret.bin"
        patcher = patch.object(secret_store, "SECRET_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_password_is_saved_encrypted_and_read_back(self):
        secret_store.save_password(FAKE)

        self.assertNotIn(FAKE.encode(), self.path.read_bytes())
        self.assertEqual(secret_store.load_password(), FAKE)

    def test_missing_or_damaged_file_gives_no_password(self):
        self.assertEqual(secret_store.load_password(), "")
        self.path.parent.mkdir()
        self.path.write_bytes(b"damaged")
        self.assertEqual(secret_store.load_password(), "")

    def test_saved_password_wins_over_windows_variable(self):
        secret_store.save_password(FAKE)
        with patch.dict(os.environ, {"SMTP_PASSWORD": "old-value"}):
            self.assertEqual(secret_store.load_into_environment(), FAKE)
            self.assertEqual(os.environ["SMTP_PASSWORD"], FAKE)

    def test_invalid_windows_variable_is_ignored(self):
        with patch.dict(os.environ, {"SMTP_PASSWORD": "not-an-app-password"}):
            self.assertEqual(secret_store.load_into_environment(), "")
            self.assertNotIn("SMTP_PASSWORD", os.environ)


if __name__ == "__main__":
    unittest.main()
