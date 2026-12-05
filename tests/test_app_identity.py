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
