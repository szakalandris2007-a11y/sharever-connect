"""Connect's Windows identity (taskbar and notifications), with a fake registry and shell32."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from sharever_connect import app_identity

ROOT = Path(__file__).resolve().parents[1]


class FakeKey:
    def __init__(self, registry, path):
        self.registry, self.path = registry, path

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeRegistry:
    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ = "HKCU", 2, 1

    def __init__(self, fail=None):
        self.keys, self.fail = {}, fail

    def CreateKeyEx(self, root, path, reserved, access):
        if self.fail == "create":
            raise PermissionError
        self.keys.setdefault((root, path), {})
        return FakeKey(self, (root, path))

    def SetValueEx(self, key, name, reserved, kind, value):
        self.keys[key.path][name] = value

    def DeleteKey(self, root, path):
        if self.fail == "delete":
            raise PermissionError
        if (root, path) not in self.keys:
            raise FileNotFoundError
        del self.keys[(root, path)]


class AppIdentityTests(unittest.TestCase):
    def test_register_writes_name_and_icon_and_unregister_removes_them(self):
        registry = FakeRegistry()
        with TemporaryDirectory() as folder:
            icon = Path(folder) / "sharever.ico"
            icon.write_bytes(b"ico")
            self.assertTrue(app_identity.register(icon, registry))
            values = registry.keys[("HKCU", r"Software\Classes\AppUserModelId\Sharever.Connect")]
            self.assertEqual(values, {"DisplayName": "Sharever Connect", "IconUri": str(icon)})
        self.assertTrue(app_identity.unregister(registry))
        self.assertEqual(registry.keys, {})
        self.assertTrue(app_identity.unregister(registry))  # already gone

    def test_missing_icon_still_names_notifications(self):
        registry = FakeRegistry()
        self.assertTrue(app_identity.register(Path("relative.ico"), registry))
        self.assertEqual(list(registry.keys.values()), [{"DisplayName": "Sharever Connect"}])

    def test_registry_errors_are_reported_not_raised(self):
        self.assertFalse(app_identity.register(Path("x.ico"), FakeRegistry(fail="create")))
        registry = FakeRegistry(fail="delete")
        self.assertFalse(app_identity.unregister(registry))

    def test_process_identity(self):
        calls = []
        windll = SimpleNamespace(shell32=SimpleNamespace(
            SetCurrentProcessExplicitAppUserModelID=lambda value: calls.append(value) or 0))
        self.assertTrue(app_identity.set_process_identity(windll))
        self.assertEqual(calls, ["Sharever.Connect"])
        self.assertFalse(app_identity.set_process_identity(SimpleNamespace()))

    def test_installer_shortcut_carries_the_same_id(self):
        source = (ROOT / "packaging" / "make-msi.py").read_text(encoding="utf-8")
        self.assertIn('Key="System.AppUserModel.ID", Value="%s"' % app_identity.APP_USER_MODEL_ID, source)

    def test_installer_puts_one_shortcut_on_the_desktop_and_one_in_start(self):
        """build13 (the owner): Sharever shows on the desktop like other apps. The generated WiX source has a
        Start menu and a desktop shortcut, each with Connect's icon and id, in components whose GUIDs don't
        change between builds (an upgrade replaces them, uninstall removes them)."""
        import subprocess
        import sys
        import tempfile
        import xml.etree.ElementTree as ET

        def build(folder):
            payload = Path(folder) / "payload"
            (payload / "network").mkdir(parents=True)
            (payload / "Sharever Connect.exe").write_bytes(b"")
            (payload / "network" / "sharever-netd.exe").write_bytes(b"")
            out = Path(folder) / "connect.wxs"
            icon = ROOT / "sharever_connect" / "assets" / "sharever.ico"
            subprocess.run([sys.executable, "-I", str(ROOT / "packaging" / "make-msi.py"), str(payload), str(out),
                            str(icon)], check=True, capture_output=True)
            return ET.parse(out).getroot()

        wix = "{http://schemas.microsoft.com/wix/2006/wi}"
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            first, second = build(one), build(two)
        guids = []
        for root in (first, second):
            places = {}
            for directory in root.iter(wix + "Directory"):
                for owner in directory.findall(wix + "Component"):
                    for link in owner.findall(wix + "Shortcut"):
                        self.assertNotIn(directory.get("Id"), places, "one shortcut a place")
                        places[directory.get("Id")] = link
            self.assertEqual(set(places), {"ProgramMenuFolder", "DesktopFolder"})
            for link in places.values():
                self.assertEqual(link.get("Name"), "Sharever Connect")
                self.assertEqual(link.get("Icon"), "ConnectIcon")
                self.assertEqual(link.get("Target"), "[INSTALLFOLDER]Sharever Connect.exe")
            guids.append(sorted(c.get("Guid") for d in root.iter(wix + "Directory")
                                if d.get("Id") in places for c in d.findall(wix + "Component")))
            self.assertIsNotNone(root.find(f".//{wix}MajorUpgrade"))
        self.assertEqual(guids[0], guids[1], "the same components in every build: an upgrade never doubles them")
