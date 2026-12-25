"""Connect never asks Windows' management service which Windows this is: that answer can take many seconds, and the first
press on Save diagnostics waited for it with the whole window (25 Dec)."""

import ast
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from sharever_connect import device_session, event_log, report_client, windows_version
from sharever_connect.windows_version import computer_name

ROOT = Path(__file__).resolve().parents[1]
SLOW = ("release", "version", "machine", "node", "system", "uname", "platform", "win32_ver", "processor")


def windows(major=10, minor=0, build=26300):
    return mock.patch("sys.getwindowsversion", create=True,
                      return_value=SimpleNamespace(major=major, minor=minor, build=build))


class WindowsVersion(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict("os.environ", {"PROCESSOR_ARCHITECTURE": "AMD64"}))
        os.environ.pop("PROCESSOR_ARCHITEW6432", None)   # put back with the rest
        self.enterContext(mock.patch("platform.uname", side_effect=AssertionError("asked Windows' service")))

    def test_the_words_are_the_ones_python_gives(self):
        with windows():
            self.assertEqual(windows_version.windows_version(), ("11", "10.0.26300", "AMD64"))
        with windows(build=19045):
            self.assertEqual(windows_version.windows_version(), ("10", "10.0.19045", "AMD64"))

    def test_every_text_with_the_version_comes_without_asking(self):
        from sharever_connect.views.diagnostics import DiagnosticsView
        from sharever_connect.views.welcome import report_text
        with windows():
            self.assertEqual(report_client.os_words(), "Windows 11 (10.0.26300)")
            self.assertIn("Windows 11 (10.0.26300)", report_text("It broke."))
            self.assertIn("Windows 11 · AMD64", DiagnosticsView.report_text(SimpleNamespace(results=())))
            target = Path(self.enterContext(tempfile.TemporaryDirectory())) / "diagnostics.zip"
            event_log.collect(target, {})
            with zipfile.ZipFile(target) as made:
                self.assertIn("Windows 11 · AMD64", made.read("report.txt").decode("utf-8"))

    def test_this_pcs_name_comes_without_asking(self):
        with mock.patch("socket.gethostname", return_value="KESTREL-PC"):
            session = device_session.DeviceSession(mock.MagicMock(), mock.MagicMock(), mock.MagicMock())
        self.assertEqual(session.device_name, "KESTREL-PC")
        with mock.patch("socket.gethostname", side_effect=OSError):
            self.assertEqual(computer_name(), "")

    def test_nothing_else_in_connect_asks_it(self):
        found = []
        for folder in ("sharever_connect", "sharever_network"):
            for path in sorted((ROOT / folder).rglob("*.py")):
                if path.name == "windows_version.py" or "tests" in path.parts:
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if (isinstance(node, ast.Attribute) and node.attr in SLOW and isinstance(node.value, ast.Name)
                            and node.value.id == "platform"):
                        found.append(f"{path.name}:{node.lineno}")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
