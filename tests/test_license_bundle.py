"""Every installer carries the GPL-3.0 text, Connect's NOTICE and the third-party license texts (21 Dec: copying
them was a manual build step). Qt for Python's texts are the LGPL-3.0 it is used under, not the commercial one."""

import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LICENSES = ROOT / "packaging" / "Third-party licenses"
WIX = "{http://schemas.microsoft.com/wix/2006/wi}"


def make_payload(payload):
    """The folders and files make-msi.py counts on, all empty."""
    for name in ("Sharever Connect.exe", "network/sharever-netd.exe", "_internal/python312.dll",
                 "_internal/PySide6/plugins/tls/qschannelbackend.dll",
                 "_internal/PySide6/plugins/tls/qopensslbackend.dll", "_internal/sharever_connect/assets/sharever.ico",
                 "_internal/sharever_connect/assets/hero/hero.jpg", "_internal/sharever_connect/assets/scenes/tour.jpg"):
        (payload / name).parent.mkdir(parents=True, exist_ok=True)
        (payload / name).write_bytes(b"")


class LicenseBundleTests(unittest.TestCase):
    def build(self, folder, extra=()):
        payload = Path(folder) / "payload"
        make_payload(payload)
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

    def test_an_update_removes_exactly_the_named_files_of_older_versions(self):
        """24 Dec: 8 files of older installers stayed in Connect's folder after every update, two old OpenSSL
        libraries among them, which Qt went on loading."""
        with tempfile.TemporaryDirectory() as folder:
            result, payload, out = self.build(folder)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            root = ET.parse(out).getroot()
            shipped = {Path(item.get("Source")).relative_to(payload.resolve()).as_posix()
                       for item in root.iter(WIX + "File")}
        found = set()

        def walk(node, place):
            for item in node:
                if item.tag == WIX + "Directory":
                    inside = item.get("Id") == "INSTALLFOLDER" or place is not None
                    walk(item, None if not inside else "" if place is None else f"{place}{item.get('Name')}/")
                elif item.tag == WIX + "Component":
                    for gone in item.iter(WIX + "RemoveFile"):
                        if gone.get("On") == "install":
                            self.assertIsNotNone(place, "never outside Connect's own folder")
                            self.assertIsNone(gone.get("Property") or gone.get("Directory"))
                            found.add(place + gone.get("Name"))

        walk(root.find(WIX + "Product"), None)
        hero = "_internal/sharever_connect/assets/hero/signin-scene-"
        self.assertEqual(found, {
            "_internal/libcrypto-3-x64.dll", "_internal/libssl-3-x64.dll",
            "_internal/PySide6/plugins/tls/qopensslbackend.dll",
            "_internal/sharever_connect/assets/ark-creatures-v1.json", "_internal/sharever_connect/assets/sharever-mark.svg",
            hero + "1920.jpg", hero + "2880.jpg", hero + "3840.jpg",
            *(f"_internal/sharever_connect/assets/hero/art-{page}-dusk@{size}x.png"
              for page in ("home", "support") for size in ("1", "1.5", "2", "3")),   # 0.5.2's
            *(f"_internal/sharever_connect/assets/scenes/vote-{game}.jpg"
              for game in ("minecraft", "palworld", "terraria", "valheim")),
            "Third-party licenses/pyside6_essentials-6.12.1-LicenseRef-Qt-Commercial.txt.txt",
            "Third-party licenses/shiboken6-6.12.1-LicenseRef-Qt-Commercial.txt.txt"})
        self.assertFalse([name for name in found if "*" in name or "?" in name], "by name, never by pattern")
        self.assertEqual(found & shipped, set())
        self.assertIn("_internal/PySide6/plugins/tls/qschannelbackend.dll", shipped)

    def test_a_file_that_is_shipped_again_stops_the_build(self):
        with tempfile.TemporaryDirectory() as folder:
            result, _payload, _out = self.build(folder, extra=("_internal/sharever_connect/assets/sharever-mark.svg",))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"shipped again", result.stderr)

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

    def test_the_build_script_refuses_another_sources_engine(self):
        """0.5.8 to 0.5.10 were built with the engine file of 0.5.0: nothing in it had changed, but nothing said so."""
        script = (ROOT / "packaging" / "build.ps1").read_text(encoding="utf-8")
        pattern = re.search(r"\[regex\]::Match\(.*'(\(\?m\).*?)'\)\.Groups", script).group(1)
        source = (ROOT / "sharever_network" / "netd" / "main.go").read_text(encoding="utf-8")
        self.assertRegex(re.search(pattern, source).group(1), r"^\d+\.\d+\.\d+$")
        self.assertLess(script.index("throw \"$Netd is"), script.index("PyInstaller --noconfirm"))


if __name__ == "__main__":
    unittest.main()
