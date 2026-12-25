"""A folder Windows doesn't let Connect write to is said at once (25 Dec, found on Windows): Python's own tempfile
tried other names for good there, and Start on the name screen froze the window."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import sharever_connect   # noqa: F401  sets how many names are tried
from sharever_connect.device_store import CredentialStorageError, CredentialStore

EVERYONE = "*S-1-1-0"


class DeniedFolderTests(unittest.TestCase):
    def test_a_hundred_names_are_tried_and_no_more(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        for make, call in ((tempfile.mkstemp, "open"), (tempfile.mkdtemp, "mkdir")):
            with self.subTest(call=call), mock.patch.object(tempfile._os, call, side_effect=FileExistsError) as tried:
                with self.assertRaises(OSError):
                    make(dir=folder)
                self.assertEqual(tried.call_count, 100)

    @unittest.skipUnless(os.name == "nt", "Windows permissions")
    def test_a_denied_folder_answers_within_a_second(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "denied"
        folder.mkdir()
        subprocess.run(["icacls", str(folder), "/deny", EVERYONE + ":(WD,AD)"], check=True, capture_output=True)
        try:
            began = time.monotonic()
            store = CredentialStore(folder / "device-v2.dpapi")
            self.assertFalse(store.can_save())
            with self.assertRaises(CredentialStorageError):
                store.save(None)
            for make in (tempfile.mkdtemp, tempfile.mkstemp):
                with self.assertRaises(OSError):
                    make(dir=folder)
            self.assertLess(time.monotonic() - began, 1)
        finally:
            subprocess.run(["icacls", str(folder), "/remove:d", EVERYONE], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
