import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect.game_discovery import MANAGED_MARK, MANAGED_MARKER
from sharever_connect.local import Paths
from sharever_connect import uninstall
from sharever_connect.uninstall import UnsafePath, WindowsEnvironment, plan, remove_tree, run


class FakeEnvironment(WindowsEnvironment):
    """Real files in a temp folder; Windows firewall/registry/MSI replaced by in-memory state."""

    def __init__(self, paths, *, running=False, rules=(), autostart=(), msi=None, firewall_ok=True, network=None):
        super().__init__(paths, network=network)
        self.running = running
        self.rules = list(rules)
        self.autostart = list(autostart)
        self.msi = msi
        self.firewall_ok = firewall_ok
        self.scheduled = None

    def hosting_running(self):
        if isinstance(self.running, Exception):
            raise self.running
        return self.running

    def firewall_rules(self):
        return list(self.rules)

    def remove_firewall_rules(self, names):
        if self.firewall_ok:
            self.rules.clear()
        return self.firewall_ok

    def autostart_entries(self):
        return list(self.autostart)

    def remove_autostart(self, name):
        self.autostart.remove(name)

    def msi_install(self):
        return self.msi

    def schedule_after_exit(self, targets, product_code):
        self.scheduled = (list(targets), product_code)
        return True


def write(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class UninstallTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.paths = Paths(self.base / "LocalAppData/Sharever/Connect")
        self.paths.create()
        write(self.paths.state / "device-v2.dpapi", b"sealed")
        write(self.paths.state / "commands-v2.sqlite3", b"journal")
        write(self.paths.state / "preferences.json", b"{}")
        write(self.paths.logs / "connect.jsonl", b"{}\n")
        # Default managed server folder inside Connect's folder, plus one the user chose elsewhere.
        self.inside = self.managed(self.paths.root / "hosting")
        self.elsewhere = self.managed(self.base / "Games/ShareverServer")
        (self.paths.state / "game-folders.json").write_text(
            json.dumps({"version": 1, "manual": [], "hosting": str(self.elsewhere)}), encoding="utf-8")
        # Things that must never be touched.
        self.steam = write(self.base / "Steam/steamapps/common/ARK/ShooterGame.exe")
        self.unmarked = write(self.base / "Games/NotManaged/world.ark")
        self.neighbour = write(self.base / "LocalAppData/Sharever/Other/keep.txt")

    def managed(self, root):
        write(root / "server/ShooterGame/Saved/SavedArks/TheIsland.ark", b"world")
        (root / MANAGED_MARKER).write_text(json.dumps(MANAGED_MARK), encoding="utf-8")
        return root

    def env(self, **options):
        return FakeEnvironment(self.paths, **options)

    def assert_untouched(self):
        for path in (self.steam, self.unmarked, self.neighbour):
            self.assertTrue(path.exists(), path)

    def test_plan_measures_items_and_keeps_worlds_by_default_choice(self):
        items = plan(True, env=self.env(rules=["Sharever Connect Local ARK abc"]))
        kinds = {item.kind: item for item in items}
        self.assertEqual(kinds["credentials"].size_bytes, len(b"sealed"))
        self.assertTrue(kinds["credentials"].will_remove)
        servers = [item for item in items if item.kind == "server"]
        self.assertEqual({Path(item.path) for item in servers}, {self.inside, self.elsewhere})
        self.assertTrue(all(not item.will_remove and item.size_bytes > 0 for item in servers))
        self.assertIn("firewall", kinds)
        self.assertTrue(all(item.will_remove for item in plan(False, env=self.env()) if item.kind == "server"))
        self.assertTrue((self.paths.state / "device-v2.dpapi").exists())  # planning changes nothing

    def test_running_world_blocks_everything(self):
        for running in (True, RuntimeError("unknown")):
            with self.subTest(running=running):
                results = run(False, env=self.env(running=running))
                self.assertEqual([(r.step, r.ok) for r in results], [("hosting", False)])
                self.assertTrue((self.paths.state / "device-v2.dpapi").exists())
                self.assertTrue(self.inside.exists() and self.elsewhere.exists())

    def test_keep_worlds_removes_connect_data_but_not_server_folders(self):
        env = self.env(rules=["Sharever Connect Local ARK abc"], autostart=["Sharever Connect"])
        results = {r.step: r for r in run(True, env=env)}
        self.assertTrue(all(r.ok is not False for r in results.values()), results)
        self.assertFalse((self.paths.state).exists())
        self.assertFalse((self.paths.logs).exists())
        self.assertTrue((self.inside / "server/ShooterGame/Saved/SavedArks/TheIsland.ark").exists())
        self.assertTrue((self.elsewhere / "server/ShooterGame/Saved/SavedArks/TheIsland.ark").exists())
        self.assertIn(str(self.elsewhere), results["servers"].detail)
        self.assertEqual(env.rules, [])
        self.assertEqual(env.autostart, [])
        self.assertIn("sharever.app/app/devices", results["device"].detail)
        self.assert_untouched()

    def test_delete_worlds_removes_marked_folders_and_connect_folder(self):
        env = self.env(msi=("{11111111-2222-3333-4444-555555555555}", self.base / "Programs/Sharever Connect"))
        results = {r.step: r for r in run(False, env=env)}
        self.assertTrue(results["servers"].ok)
        self.assertFalse(self.inside.exists())
        self.assertFalse(self.elsewhere.exists())
        self.assertFalse(self.paths.root.exists())
        self.assertIsNone(results["program"].ok)  # Windows Installer finishes after exit
        self.assertEqual(env.scheduled[1], "{11111111-2222-3333-4444-555555555555}")
        self.assert_untouched()

    @unittest.skipUnless(os.name == "nt", "Windows keeps open files from being deleted")
    def test_connect_own_open_log_is_finished_after_exit_not_claimed_done(self):
        env = self.env()
        with open(self.paths.logs / "connect.jsonl", "ab"):
            results = {r.step: r for r in run(False, env=env)}
        self.assertIsNone(results["app_data"].ok)
        targets, product = env.scheduled
        self.assertIn(("tree", self.paths.logs), targets)
        self.assertIn(("empty", self.paths.root), targets)
        self.assertIsNone(product)
        self.assertFalse((self.paths.state / "device-v2.dpapi").exists())

    def network(self):
        folder = self.base / "AppData/Roaming/Sharever/Network"
        for name in ("identity.json", "api-token", "netd.log", "netd.log.1"):
            write(folder / name, b"secret")
        return folder

    def test_sharever_network_folder_is_planned_and_removed(self):
        folder = self.network()
        env = self.env(network=folder)
        items = [item for item in plan(True, env=env) if item.kind == "network"]
        self.assertEqual([(Path(item.path), item.size_bytes, item.will_remove) for item in items],
                         [(folder, 4 * len(b"secret"), True)])
        results = {r.step: r for r in run(True, env=env)}
        self.assertIs(results["network"].ok, True)
        self.assertFalse(folder.exists())
        self.assertFalse(folder.parent.exists())  # the empty Sharever folder in AppData goes too
        self.assert_untouched()

    def test_sharever_network_is_kept_out_of_test_and_missing_folders(self):
        self.assertIsNone(WindowsEnvironment(self.paths).network_root())  # never the real %APPDATA%
        results = {r.step: r for r in run(True, env=self.env())}
        self.assertIs(results["network"].ok, True)
        self.assertNotIn("network", {item.kind for item in plan(True, env=self.env())})

    @unittest.skipUnless(os.name == "nt", "Windows keeps open files from being deleted")
    def test_open_netd_log_is_finished_after_exit(self):
        folder = self.network()
        env = self.env(network=folder)
        with open(folder / "netd.log", "ab"):
            results = {r.step: r for r in run(True, env=env)}
        self.assertIsNone(results["network"].ok)
        self.assertFalse((folder / "identity.json").exists())
        self.assertFalse((folder / "api-token").exists())
        targets, _ = env.scheduled
        self.assertIn(("file", folder / "netd.log"), targets)
        self.assertIn(("empty", folder), targets)

    def test_failed_firewall_removal_is_reported_not_claimed(self):
        results = {r.step: r for r in run(True, env=self.env(rules=["Sharever Connect Local ARK abc"],
                                                              firewall_ok=False))}
        self.assertIs(results["firewall"].ok, False)

    def test_unmarked_or_steam_folders_are_never_managed(self):
        (self.paths.state / "game-folders.json").write_text(
            json.dumps({"hosting": str(self.unmarked.parent)}), encoding="utf-8")
        steam_like = self.managed(self.base / "SteamLib")
        (steam_like / "steamapps").mkdir()
        (self.paths.state / "ark-local-worlds.json").write_text(
            json.dumps({"worlds": [{"install": str(steam_like)}]}), encoding="utf-8")
        self.assertEqual(self.env().managed_roots(), [self.inside])

    def test_remove_tree_refuses_outside_roots(self):
        with self.assertRaises(UnsafePath):
            remove_tree(self.steam, [self.paths.root])
        self.assertTrue(self.steam.exists())

    @unittest.skipUnless(os.name == "nt", "Windows junction check")
    def test_junction_inside_connect_folder_is_unlinked_not_followed(self):
        target = write(self.base / "Precious/save.ark")
        junction = self.paths.state / "link"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target.parent)],
                              capture_output=True, check=False)
        if made.returncode:
            self.skipTest("Could not create a junction")
        results = {r.step: r for r in run(True, env=self.env())}
        self.assertIsNot(results["app_data"].ok, False)
        self.assertFalse(junction.exists())
        self.assertTrue(target.exists())


class RemoveLinkTests(unittest.TestCase):
    def test_settings_remove_flow_needs_typed_confirmation_and_keeps_saves(self):
        from unittest.mock import MagicMock, patch

        from PySide6.QtWidgets import QApplication, QLabel, QPushButton

        from sharever_connect.components import apply_theme
        from sharever_connect.local import Preferences
        from sharever_connect.views import settings
        from sharever_connect.views.common import Context

        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        window = MagicMock()
        view = settings.SettingsView(Context(window), Preferences(), lambda *a: None, QLabel())
        links = [b for b in view.findChildren(QPushButton) if b.text() == "Remove Sharever Connect…"]
        self.assertEqual(len(links), 1)

        items = [
            uninstall.Item("Sharever Connect app", "C:/Program Files/Sharever Connect", "program", 200 * 1024**2, True),
            uninstall.Item("ARK server files and world saves", "D:/Sharever", "server", 14 * 1024**3, False),
        ]
        environment = MagicMock()
        environment.hosting_running.return_value = False
        chooser = settings.RemoveDialog(None, MagicMock(plan=MagicMock(return_value=items)), environment)
        self.assertFalse(chooser.delete_saves.isChecked())
        self.assertFalse(chooser.confirm_button.isEnabled())
        chooser.typed.setText("remove")
        self.assertTrue(chooser.confirm_button.isEnabled())
        self.assertIn("D:/Sharever", chooser.saves_note.text())

        with patch.object(uninstall, "run") as removal, \
                patch.object(uninstall, "WindowsEnvironment", return_value=environment), \
                patch.object(uninstall, "plan", return_value=items), \
                patch.object(settings.RemoveDialog, "exec", return_value=0) as shown:  # Cancel / Esc
            links[0].click()
        shown.assert_called_once()
        removal.assert_not_called()
        window.finish_exit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
