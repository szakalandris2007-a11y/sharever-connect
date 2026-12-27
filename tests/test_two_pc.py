"""Fixes from the two-PC test of Connect 0.3.2: deleting worlds, web worlds before their first start,
mods, the server console, the time estimate with mods, and a complete Windows uninstall."""

import os
import subprocess
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import app_identity, uninstall, world_saves
from sharever_connect.ark_hosting import ArkHosting, Ports, Run
from sharever_connect.ark_studio import mod_name, numbered, world_mods
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World, own_world_directory, write_record
from sharever_connect.estimates import Estimate
from sharever_connect.preparation_io import PrepareError
from sharever_connect.server_preparation import Progress

ROOT = Path(__file__).resolve().parents[1]
WEB = "313dd61d-1683-4022-a691-4919f2d121f2"


class Engine(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.install = self.root / "install"
        self.world = World("a" * 32, "TheIsland", "The Island", str(self.install))
        own_world_directory(self.world, allow_create=True)
        (self.world.directory / "TheIsland.ark").write_bytes(b"map-v1")
        (self.world.directory / "1234.arktribe").write_bytes(b"tribe-v1")
        self.observed = []
        self.host = ArkHosting(self.root / "host.json", self.observed.append)
        self.host.worlds[self.world.key] = self.world
        self.host._write(run=None)
        self.enterContext(patch("sharever_connect.ark_hosting.uses_executable", return_value=False))

    def reread(self):
        host = ArkHosting(self.root / "host.json", lambda evidence: None)
        with patch.object(host, "observe"):
            host.restore()
        return host


class DeleteWorldTests(Engine):
    def test_delete_keeps_a_backup_removes_the_world_and_brings_it_back(self):
        self.host.delete_world(self.world.key)
        self.assertNotIn(self.world.key, self.reread().worlds)
        self.assertFalse(self.world.directory.exists())
        kept = world_saves.snapshots(self.world)
        self.assertEqual([item.reason for item in kept], ["pre-delete"])
        self.assertIn("backup is kept", self.observed[-1].message)

        deleted = self.host.deleted_worlds([str(self.install)])
        self.assertEqual([(world.key, seq) for world, _, seq in deleted], [(self.world.key, kept[0].seq)])

        self.host.restore_deleted(str(self.install), self.world.key)
        self.assertIn(self.world.key, self.reread().worlds)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), b"map-v1")
        self.assertTrue(self.host.worlds[self.world.key].has_verified_save)
        self.assertEqual(self.host.deleted_worlds([str(self.install)]), [])

    def test_deleting_a_web_world_releases_its_kept_mod_versions(self):
        from dataclasses import replace

        from sharever_connect.mod_store import ModStore
        other = "5a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
        store = ModStore(self.install / "studio")
        store.protect(WEB, {"839162288": "100"})
        store.protect(other, {"839162288": "90"})
        self.host.delete_world(self.world.key)   # a world of this PC only: nothing is released
        self.assertEqual(store.protected_worlds(), {WEB, other})
        web = replace(self.world, key=uuid.UUID(WEB).hex, studio=True)
        own_world_directory(web, allow_create=True)
        self.host.worlds[web.key] = web
        self.host._write(run=None)
        self.host.delete_world(web.key)
        self.assertEqual(store.protected(), {("839162288", "90"): (other,)})

    def test_a_running_world_is_never_deleted(self):
        self.host._write(run=Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 1.0))
        with self.assertRaisesRegex(PrepareError, "busy saving, starting or stopping"):
            self.host.delete_world(self.world.key)
        self.host._write(run=None)
        with patch("sharever_connect.ark_hosting.uses_executable", return_value=True), \
                self.assertRaisesRegex(PrepareError, "Stop your world"):
            self.host.delete_world(self.world.key)
        self.assertTrue((self.world.directory / "TheIsland.ark").is_file())
        self.assertIn(self.world.key, self.host.worlds)

    def test_a_world_without_saves_is_deleted_and_comes_back_empty(self):
        for item in self.world.directory.glob("*.ar*"):
            item.unlink()
        self.host.delete_world(self.world.key)
        (_, _, seq), = self.host.deleted_worlds([str(self.install)])
        self.assertIsNone(seq)
        self.host.restore_deleted(str(self.install), self.world.key)
        self.assertFalse(self.host.worlds[self.world.key].has_verified_save)

    def test_only_the_world_folder_is_removed(self):
        other = World("c" * 32, "TheIsland", "Other", str(self.install))
        own_world_directory(other, allow_create=True)
        (other.directory / "TheIsland.ark").write_bytes(b"other")
        self.host.worlds[other.key] = other
        self.host.delete_world(self.world.key)
        self.assertEqual((other.directory / "TheIsland.ark").read_bytes(), b"other")

    def test_delete_forever_removes_only_that_deleted_worlds_backups(self):
        other = World("c" * 32, "TheIsland", "Other", str(self.install))
        own_world_directory(other, allow_create=True)
        (other.directory / "TheIsland.ark").write_bytes(b"other")
        self.host.worlds[other.key] = other
        with self.assertRaisesRegex(PrepareError, "Couldn’t find"):
            self.host.purge_deleted(str(self.install), self.world.key)   # not deleted: never purged
        self.host.delete_world(self.world.key)
        self.host.purge_deleted(str(self.install), self.world.key)
        self.assertFalse((self.install / "worlds" / self.world.key).exists())
        self.assertEqual(self.host.deleted_worlds([str(self.install)]), [])
        self.assertEqual((other.directory / "TheIsland.ark").read_bytes(), b"other")
        self.assertIn("for good", self.observed[-1].message)
        with self.assertRaisesRegex(PrepareError, "Couldn’t find"):
            self.host.restore_deleted(str(self.install), self.world.key)

    def test_a_tampered_deleted_note_is_ignored(self):
        self.host.delete_world(self.world.key)
        note = self.install / "worlds" / self.world.key / "deleted.json"
        write_record(note, {"version": 1, "world": {"key": "../x"}, "deleted_at": "x", "seq": 1})
        self.assertEqual(self.host.deleted_worlds([str(self.install)]), [])
        with self.assertRaisesRegex(PrepareError, "Couldn’t find"):
            self.host.restore_deleted(str(self.install), self.world.key)

    def test_listing_deleted_worlds_checks_the_folders_above_them_once(self):
        self.host.delete_world(self.world.key)
        for n in range(20):   # other worlds' folders, not deleted
            (self.install / "worlds" / f"{n:032x}").mkdir(parents=True, exist_ok=True)
        from sharever_connect import server_preparation
        with patch.object(server_preparation, "_check_path", wraps=server_preparation._check_path) as check:
            deleted = self.host.deleted_worlds([str(self.install)])
        self.assertEqual([world.key for world, _, _ in deleted], [self.world.key])
        self.assertEqual(check.call_count, 1, "the worlds folder and its parents, once")


class WebWorldTests(Engine):
    def test_a_world_the_site_prepares_here_is_listed_before_its_first_start(self):
        scope = Scope(WEB, 3, 1)
        self.assertTrue(self.host.note_web_world(self.install, scope, "Ragnarok", "Crew Ragnarok"))
        world = self.reread().worlds[uuid.UUID(WEB).hex]
        self.assertEqual((world.title, world.map, world.studio, world.managed_epoch, world.has_verified_save),
                         ("Crew Ragnarok", "Ragnarok", True, None, False))
        # Seen again (applyConfig, a retry): nothing changes.
        self.assertFalse(self.host.note_web_world(self.install, scope, "Ragnarok", "Renamed"))
        self.assertFalse(self.host.note_web_world(self.install, Scope(str(uuid.uuid4()), 1, 1), "Nowhere", "x"))
        other = Scope(str(uuid.uuid4()), 1, 1)
        self.assertTrue(self.host.note_web_world(self.install, other, "TheIsland", None))
        self.assertEqual(self.host.worlds[uuid.UUID(other.world_id).hex].title, "Sharever world")

    def test_a_world_that_never_started_follows_the_server_files_to_another_folder(self):
        """23 Dec: another folder picked in the download question left the record in the first one: 36 GB came down
        and Start said "This save belongs to a different world"."""
        scope, key, other = Scope(WEB, 3, 1), uuid.UUID(WEB).hex, self.root / "other"
        self.host.note_web_world(self.install, scope, "Ragnarok", "Crew Ragnarok")
        self.assertIsNone(self.host.web_world_folder(WEB))
        with patch.object(self.host, "_write", side_effect=OSError), self.assertRaises(OSError):
            self.host.note_web_world(other, scope, "Ragnarok", "Crew Ragnarok")
        self.assertEqual(self.host.worlds[key].install, str(self.install))
        self.assertTrue(self.host.note_web_world(other, scope, "Ragnarok", "Crew Ragnarok"))
        world = self.reread().worlds[key]
        self.assertEqual((world.install, world.title, world.map), (str(other), "Crew Ragnarok", "Ragnarok"))

    def test_a_world_with_a_save_or_a_trace_of_one_stays_in_its_folder(self):
        scope, key, other = Scope(WEB, 3, 1), uuid.UUID(WEB).hex, self.root / "other"
        self.host.note_web_world(self.install, scope, "Ragnarok", "Crew Ragnarok")
        listed = self.host.worlds[key]
        kept = self.install / "worlds" / key / "snapshots" / "000001-x" / "Ragnarok.ark"
        live = listed.directory / "Ragnarok.ark"

        def stays():
            self.assertEqual(self.host.web_world_folder(WEB), self.install)
            self.assertFalse(self.host.note_web_world(other, scope, "Ragnarok", "Crew Ragnarok"))
            self.assertEqual(self.host.worlds[key].install, str(self.install))
            self.assertFalse(other.exists())

        for path in (kept, live):
            with self.subTest(path=path.name + " in " + path.parent.name):
                path.parent.mkdir(parents=True)
                path.write_bytes(b"save")
                stays()
                self.assertEqual(path.read_bytes(), b"save")
                path.unlink()
        self.host.worlds[key] = replace(listed, studio=False)   # one of this PC's own worlds is never moved
        stays()
        self.host.worlds[key] = replace(listed, install="Q:\\ShareverServers")   # its drive is away: nobody knows
        with patch.object(Path, "is_dir", return_value=False):
            self.assertEqual(self.host.web_world_folder(WEB), Path("Q:/ShareverServers"))

    def test_a_world_that_ran_here_and_has_no_file_left_follows_but_never_starts_empty(self):
        """26 Dec, S05: the server files went to another drive by hand, and the record kept the world in the folder that
        was gone. It may follow now; its save has to come in before it can start."""
        scope, key, other = Scope(WEB, 3, 1), uuid.UUID(WEB).hex, self.root / "other"
        self.host.note_web_world(self.install, scope, "Ragnarok", "Crew Ragnarok")
        listed = self.host.worlds[key]
        for change in ({"managed_epoch": 3}, {"has_verified_save": True}, {"managed_epoch": 3, "has_verified_save": True}):
            with self.subTest(change=change):
                self.host.worlds[key] = replace(listed, **change)
                self.assertIsNone(self.host.web_world_folder(WEB))
                self.assertTrue(self.host.note_web_world(other, scope, "Ragnarok", "Crew Ragnarok"))
                world = self.host.worlds[key]
                self.assertEqual(world, replace(listed, install=str(other), **change))   # the record keeps what it knows
                self.assertFalse(self.host.keeps_save_of(WEB, [str(self.install), str(other)]))
                with self.assertRaises(PrepareError):
                    self.host._launch(world, other / "ShooterGameServer.exe")
                self.assertFalse(other.exists())

    def test_a_superseded_world_is_not_listed(self):
        scope = Scope(WEB, 3, 2)
        self.host.mark_superseded({WEB: 2})
        self.assertFalse(self.host.note_web_world(self.install, scope, "TheIsland", "Gone"))


class WebWorldCommandTests(unittest.TestCase):
    def test_prepare_in_a_folder_without_the_worlds_saves_ends_before_the_download(self):
        from unittest.mock import MagicMock

        from sharever_connect import command_execution
        from sharever_connect.command_execution import OTHER_FOLDER, Execution, Lease

        root = Path(self.enterContext(TemporaryDirectory()))
        host = SimpleNamespace(storage_available=True, _superseded=lambda scope: False, web_deleted=lambda world: False,
                               _need_idle=lambda: None, note_web_world=MagicMock(),
                               web_world_folder=lambda world: root / "first")
        claim = SimpleNamespace(kind="world.prepare", scope=Scope(WEB, 3, 1), world_name="Crew")
        with patch.object(command_execution, "prepare_server") as download, \
                self.assertRaises(PrepareError) as raised:
            Execution(host, root / "second")._perform(claim, SimpleNamespace(map_id="Ragnarok"), Lease(),
                                                      allow_install=True)
        self.assertEqual(str(raised.exception), OTHER_FOLDER)
        download.assert_not_called()
        host.note_web_world.assert_not_called()

    def test_prepare_lists_the_world_and_never_fails_because_of_it(self):
        from sharever_connect.command_execution import Execution

        calls = []
        host = SimpleNamespace(note_web_world=lambda *args: calls.append(args))
        execution = Execution.__new__(Execution)
        execution.host, execution.root = host, Path("C:/hosting")
        claim = SimpleNamespace(world_name="Crew Ragnarok")
        scope = Scope(WEB, 3, 1)
        execution._note_web_world(claim, scope, "Ragnarok")
        self.assertEqual(calls, [(Path("C:/hosting"), scope, "Ragnarok", "Crew Ragnarok")])

        def broken(*args):
            raise OSError("disk full")

        host.note_web_world = broken
        execution._note_web_world(claim, scope, "Ragnarok")  # no exception: the command goes on


class StartFromAnotherFolderTests(Engine):
    def test_a_start_says_where_the_save_is(self):
        """A start whose world is recorded in another server folder: its saves are there, or that folder is gone."""
        from sharever_connect import command_execution
        from sharever_connect.ark_hosting import SAVE_NOT_BROUGHT
        scope, key, second = Scope(WEB, 3, 1), uuid.UUID(WEB).hex, self.root / "second"
        world = World(key, "Ragnarok", "Crew Ragnarok", str(self.install), studio=True, managed_epoch=scope.epoch)
        self.host.worlds[key] = world
        payload = SimpleNamespace(preparation=SimpleNamespace(map_id="Ragnarok"))
        claim = SimpleNamespace(kind="world.start", scope=scope, world_name="Crew Ragnarok", payload={})
        execution = command_execution.Execution(self.host, second)
        execution.studio = SimpleNamespace(restore_applied=lambda *_args, **_given: False, require_start=lambda _payload: None,
                                           require_applied=lambda _payload: ())
        started = []

        def words():
            with patch.object(command_execution, "check_install", lambda *_args, **_given: None), \
                    patch.object(self.host, "start_studio", side_effect=started.append), \
                    self.assertRaises(PrepareError) as refused:
                execution._perform(claim, payload, command_execution.Lease(), allow_install=False)
            return str(refused.exception)

        self.assertEqual(words(), SAVE_NOT_BROUGHT, "its folder is gone: the save comes in with a new Start")
        own_world_directory(world, allow_create=True)
        (world.directory / "Ragnarok.ark").write_bytes(b"save")
        self.assertEqual(words(), command_execution.OTHER_FOLDER, "its saves are in the first folder")
        self.assertEqual(started, [])


class ModTests(unittest.TestCase):
    def test_mod_progress_is_numbered(self):
        seen = []
        report = numbered(seen.append, 2, 5)
        report(Progress("Downloading Workshop item", detail="123456"))
        report("Checking Steam")
        self.assertEqual([(item.stage, item.detail) for item in seen],
                         [("Mod 2 of 5: Downloading Workshop item", "123456"), ("Mod 2 of 5: Checking Steam", "")])

    def test_world_mods_come_from_the_prepared_receipt(self):
        with TemporaryDirectory() as folder:
            install = Path(folder)
            (install / "studio").mkdir()
            write_record(install / "studio" / f"prepared-{WEB}.json",
                         {"version": 1, "plan": {"order": ["123456", "bad id", "731604991"]}, "mods": []})
            self.assertEqual(world_mods(install, WEB), ["123456", "731604991"])
            self.assertEqual(world_mods(install, str(uuid.uuid4())), [])
            mods = install / "server/ShooterGame/Content/Mods/123456"
            mods.mkdir(parents=True)
            name = "Structures Plus\0".encode()
            (mods / "mod.info").write_bytes(len(name).to_bytes(4, "little") + name + b"\0" * 8)
            self.assertEqual(mod_name(install, "123456"), "Structures Plus")
            self.assertIsNone(mod_name(install, "731604991"))
            self.assertIsNone(mod_name(install, "../x"))

    def test_mods_lengthen_an_unmeasured_start_estimate(self):
        base = Estimate(60, 120, False)
        self.assertEqual(base.with_mods(0), base)
        longer = base.with_mods(3)
        self.assertEqual((longer.low, longer.high), (90, 240))
        measured = Estimate(200, 300, True)
        self.assertEqual(measured.with_mods(5), measured)  # this PC's own starts already include its mods


class ConsoleTests(Engine):
    def test_show_console_needs_a_running_server_and_says_when_there_is_none(self):
        with self.assertRaisesRegex(PrepareError, "No world is running"):
            self.host.show_console(True)
        run = Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 1.0)
        self.host._write(run=run)
        process = SimpleNamespace(pid=481)
        with patch.object(self.host, "_process", return_value=process), \
                patch("sharever_connect.ark_hosting.server_console", return_value=True) as console:
            self.assertTrue(self.host.show_console(True))
            self.assertTrue(self.host.console_visible)
            console.assert_called_once_with(process, self.world.slot, True)
            self.host.show_console(False)
            self.assertFalse(self.host.console_visible)
        with patch.object(self.host, "_process", return_value=process), \
                patch("sharever_connect.ark_hosting.server_console", return_value=False), \
                self.assertRaisesRegex(PrepareError, "ShooterGameServer.exe"):
            self.host.show_console(True)


class CompleteUninstallTests(unittest.TestCase):
    def test_remove_also_clears_the_notification_settings_windows_kept(self):
        deleted = []
        registry = SimpleNamespace(HKEY_CURRENT_USER="HKCU",
                                   DeleteKey=lambda root, key: deleted.append(key))
        self.assertTrue(app_identity.unregister(registry))
        self.assertEqual(deleted, [app_identity.KEY, app_identity.NOTIFICATION_KEY])
        self.assertTrue(app_identity.NOTIFICATION_KEY.endswith(r"Notifications\Settings\Sharever.Connect"))

    def test_the_installer_cleans_up_even_when_connect_cannot_start(self):
        source = (ROOT / "packaging" / "make-msi.py").read_text(encoding="utf-8")
        for name in ("StateFolder", "LogsFolder", "RuntimeFolder", "CreaturesFolder", "NetworkFolder"):
            self.assertIn(f'"{name}"', source)
        self.assertIn("RemoveFolderEx", source)
        self.assertIn('"On": "uninstall"', source)
        self.assertIn(r"Notifications\Settings\Sharever.Connect", source)
        self.assertIn(r"Software\Classes\AppUserModelId\Sharever.Connect", source)
        self.assertNotIn(r"Connect\hosting", source.split("CLEANUP = ")[1].split("INSTALLER_KEY")[0])

    def test_the_install_folder_is_only_named_for_the_installed_app(self):
        self.assertIsNone(uninstall._install_folder())  # tests run from source, never frozen
        with TemporaryDirectory() as folder:
            local = Path(folder)
            app = local / "Sharever Connect"
            app.mkdir()
            (app / "Sharever Connect.exe").write_bytes(b"MZ")
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}), \
                    patch.object(uninstall.sys, "frozen", True, create=True), \
                    patch.object(uninstall.sys, "executable", str(app / "Sharever Connect.exe")):
                self.assertEqual(uninstall._install_folder(), app)
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local / "elsewhere")}), \
                    patch.object(uninstall.sys, "frozen", True, create=True), \
                    patch.object(uninstall.sys, "executable", str(app / "Sharever Connect.exe")):
                self.assertIsNone(uninstall._install_folder())

    @unittest.skipUnless(os.name == "nt", "the after-exit clean-up is a Windows command line")
    def test_after_exit_waits_for_windows_installer_then_clears_what_it_left(self):
        from sharever_connect.local import Paths

        with TemporaryDirectory() as folder:
            env = uninstall.WindowsEnvironment(Paths(Path(folder) / "Connect"))
            app = Path(folder) / "Sharever Connect"
            with patch("sharever_connect.uninstall.subprocess.Popen") as popen, \
                    patch("sharever_connect.uninstall._install_folder", return_value=app):
                self.assertTrue(env.schedule_after_exit([], "{GUID}"))
        command = popen.call_args.args[0]
        msi = command.index('start "" /wait msiexec.exe /x {GUID} /passive /norestart')
        self.assertLess(msi, command.index(r'reg delete "HKCU\Software\Sharever" /f'))
        self.assertLess(msi, command.index(f'rd /s /q "{app}"'))
        self.assertTrue(popen.call_args.kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)


class SidebarTests(unittest.TestCase):
    def test_long_status_words_are_shortened_for_the_sidebar(self):
        from sharever_connect.window import NAV_WORDS

        self.assertEqual(NAV_WORDS["Needs attention"], "Attention")
        self.assertLessEqual(len("Hosting · " + NAV_WORDS["Needs attention"]), 20)


if __name__ == "__main__":
    unittest.main()
