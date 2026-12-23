"""Clean up old backups logs what it freed and returns it (it used a logger that didn't exist, so the
NameError hid the result and the "tidied" toast never came)."""

import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect.ark_hosting import ArkHosting


class TidyLogTests(unittest.TestCase):
    def test_tidy_returns_and_logs_the_freed_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            host = ArkHosting(Path(folder) / "host.json", lambda _: None)
            host.worlds["w"] = SimpleNamespace(key="w", install=folder)
            with (patch("sharever_connect.ark_hosting.install_lock", side_effect=lambda _: nullcontext()),
                  patch("sharever_connect.world_saves.tidy", return_value=3 * 1024**2),
                  self.assertLogs("sharever_connect.ark_hosting", "INFO") as logs):
                self.assertEqual(host.tidy_backups("w"), 3 * 1024**2)
            self.assertIn("3 MB freed (code B10)", logs.output[-1])


if __name__ == "__main__":
    unittest.main()
