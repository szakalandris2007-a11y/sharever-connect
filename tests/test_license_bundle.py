"""Every installer carries the GPL-3.0 text, Connect's NOTICE and the third-party license texts (21 Dec: copying
them was a manual build step). Qt for Python's texts are the LGPL-3.0 it is used under, not the commercial one."""

import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LICENSES = ROOT / "packaging" / "Third-party licenses"
WIX = "{http://schemas.microsoft.com/wix/2006/wi}"


class LicenseBundleTests(unittest.TestCase):
    def build(self, folder, extra=()):
        payload = Path(folder) / "payload"
        (payload / "network").mkdir(parents=True)
        (payload / "Sharever Connect.exe").write_bytes(b"")
        (payload / "network" / "sharever-netd.exe").write_bytes(b"")
        for name in extra:
            (payload / name).write_bytes(b"")
        out = Path(folder) / "connect.wxs"
        result = subprocess.run([sys.executable, "-I", str(ROOT / "packaging" / "make-msi.py"), str(payload), str(out),
                                 str(ROOT / "sharever_connect" / "assets" / "sharever.ico")], capture_output=True)
        return result, payload, out

    def test_the_installer_always_carries_the_license_texts(self):
        with tempfile.TemporaryDirectory() as folder:
            result, payload, out = self.build(folder)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            sources = {Path(item.get("Source")).relative_to(payload.resolve()).as_posix()
                       for item in ET.parse(out).getroot().iter(WIX + "File")}
        for name in ("GPL-3.0.txt", "LGPL-3.0.txt", "Qt-notice.txt", "Sharever-Connect-LICENSE.txt",
                     "Sharever-Connect-NOTICE.txt", "pyside6_essentials-6.12.1-LGPL-3.0.txt",
                     "shiboken6-6.12.1-LGPL-3.0.txt", "WireGuard-MIT.txt", "Go-BSD-3-Clause.txt"):
            self.assertIn(f"Third-party licenses/{name}", sources)

    def test_a_shipped_wintun_driver_needs_its_license(self):
        with tempfile.TemporaryDirectory() as folder:
            result, _payload, _out = self.build(folder, extra=("wintun.dll",))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Wintun", result.stderr)

    def test_the_repository_has_its_license_notice_and_readme_line(self):
        self.assertEqual((ROOT / "LICENSE").read_bytes(), (LICENSES / "GPL-3.0.txt").read_bytes())
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        self.assertIn("GNU General Public License", notice)
        self.assertIn("https://github.com/szakalandris2007-a11y/sharever-connect", notice)
        self.assertIn("GPL-3.0", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_qt_for_python_carries_the_lgpl_text_under_its_own_name(self):
        lgpl = (LICENSES / "LGPL-3.0.txt").read_text(encoding="utf-8")
        for name in ("pyside6_essentials", "shiboken6"):
            text = (LICENSES / f"{name}-6.12.1-LGPL-3.0.txt").read_text(encoding="utf-8")
            self.assertIn("GNU LESSER GENERAL PUBLIC LICENSE", text)
            self.assertIn(lgpl.strip()[-200:], text)
        self.assertEqual(list(LICENSES.glob("*Qt-Commercial*")), [])

    def test_the_build_script_is_in_the_repository_without_anyones_folders(self):
        script = (ROOT / "packaging" / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("make-msi.py", script)
        self.assertNotIn("Users\\", script)
        self.assertNotIn("AppData", script)


if __name__ == "__main__":
    unittest.main()
