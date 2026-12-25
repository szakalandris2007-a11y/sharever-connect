"""Settings → Worlds and hosting → Check server files: the server files that are here are checked and updated, worlds
stay byte for byte, and a check that stops never leaves the PC without a way on (the walk of 24 Dec: once "ready",
nothing could repair or update them, while three messages told people to)."""

import hashlib
import json
import os
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QPushButton

from sharever_connect import preparation_panel, server_preparation
from sharever_connect.ark_hosting import Evidence, Phase
from sharever_connect.ark_worlds import CHECK_PLACE, CHECK_TITLE, check_install
from sharever_connect.game_discovery import APPS, ASE_SERVER, MANAGED_MARK, MANAGED_MARKER, Discovery
from sharever_connect.local import Paths
from sharever_connect.preparation_io import PrepareCancelled, PrepareError
from sharever_connect.server_preparation import CHECK_FREE, GIB, RECEIPT, Progress, SteamBuild, prepare_server
from sharever_connect.views.common import HOSTING, SETTINGS, WORLDS
from tests import test_ui
from tests.test_preparation import BUILD, image, manifest

NEWER = SteamBuild("99999999", BUILD.depot_manifest, BUILD.installed_bytes, BUILD.download_bytes)
OFFLINE = PrepareError("Steam couldn’t check the latest ARK server version (code 1). Check your internet connection "
                       "and try again.")
MAP_FILE = "ShooterGame/Content/Maps/TheIslandSubMaps/TheIsland.umap"


def players_files(root):
    """Every file that is a player's, not Steam's: name -> (contents, time). Settings, worlds, mods, Connect's notes."""
    kept = {}
    for part in ("server/ShooterGame/Saved", "server/ShooterGame/Content/Mods", "studio"):
        for path in sorted((root / part).rglob("*")):
            if path.is_file():
                kept[str(path.relative_to(root))] = (hashlib.sha256(path.read_bytes()).hexdigest(),
                                                     path.stat().st_mtime_ns)
    return kept


def full_install(root):
    """Checked server files with a map, two worlds, their settings and a mod, as this PC has them after a while."""
    server = root / "server"
    root.mkdir(parents=True, exist_ok=True)
    manifest(server / "steamapps")
    exe = image(server / APPS[ASE_SERVER][1])
    for name, data in {
            MAP_FILE: b"map",
            "ShooterGame/Saved/3f2a/TheIsland.ark": b"a world" * 500,
            "ShooterGame/Saved/3f2a/1234.arkprofile": b"a player",
            "ShooterGame/Saved/3f2a/sharever-world.json": b"{}",
            "ShooterGame/Saved/9c1d/Ragnarok.ark": b"another world",
            # The setting Connect writes itself, not where it would put it: rewriting the file would show.
            "ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini":
                b"[ServerSettings]\r\nXPMultiplier=3\r\nAllowSharedConnections=False\r\n; mine\r\n",
            "ShooterGame/Saved/Config/WindowsServer/Game.ini": b"[/script/shootergame.shootergamemode]\nbPvE=1\n",
            "ShooterGame/Content/Mods/731604991/mod.info": b"S+",
            "ShooterGame/Content/Mods/731604991.mod": b"S+ descriptor"}.items():
        path = server / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (root / "studio").mkdir()
    (root / "studio/prepared-x.json").write_bytes(b'{"version":1}')
    (root / MANAGED_MARKER).write_text(json.dumps(MANAGED_MARK), encoding="utf-8")
    (root / RECEIPT).write_text(json.dumps({
        "version": 1, "appId": ASE_SERVER, "branch": "public", "buildId": BUILD.build,
        "depotManifest": BUILD.depot_manifest, "directImports": [],
        "executableSha256": hashlib.sha256(exe.read_bytes()).hexdigest()}), encoding="utf-8")
    return server


@unittest.skipUnless(os.name == "nt", "Windows managed lock required")
class CheckFilesTests(unittest.TestCase):
    """The whole check but Steam's own tool, which a test can't run: what Steam would change is done here."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "hosting"
        self.server = full_install(self.root)
        self.before = players_files(self.root)
        self.assertEqual(len(self.before), 9)

    def check(self, steam=None, build=BUILD, query=None):
        """Run the check; ``steam(server)`` is what Steam does with the server's folder."""
        def download(tool, server, cancel, report, needed=None):
            if steam is not None:
                steam(self.server)

        with (patch.object(server_preparation, "windows_supported", return_value=True),
              patch.object(server_preparation, "_require_space"),
              patch.object(server_preparation, "_bootstrap"),
              patch.object(server_preparation, "_query_build", side_effect=query, return_value=build),
              patch.object(server_preparation, "ensure_dependencies", return_value=()),
              patch.object(server_preparation, "_download_server", side_effect=download)):
            return prepare_server(self.root, allow_steam_family_sharing=None, cancel=threading.Event(),
                                  report=lambda _: None)

    def assert_kept(self):
        self.assertEqual(players_files(self.root), self.before)

    def update(self, server):
        manifest(server / "steamapps", build=NEWER.build)
        image(server / APPS[ASE_SERVER][1])
        (server / MAP_FILE).write_bytes(b"newer map")

    def test_an_update_leaves_worlds_settings_and_mods_as_they_were(self):
        prepared = self.check(self.update, NEWER)
        self.assertEqual(prepared.build, NEWER)
        self.assertEqual((self.server / MAP_FILE).read_bytes(), b"newer map")
        check_install(self.root, "TheIsland")
        self.assert_kept()

    def test_a_check_that_stops_before_steam_touches_a_file_leaves_the_pc_able_to_host(self):
        for error in (OFFLINE, PrepareCancelled("Download cancelled.")):
            with self.assertRaises(PrepareError):
                self.check(query=error)
            check_install(self.root, "TheIsland")
            self.assert_kept()

    def test_a_check_that_stops_half_way_is_finished_by_the_next_one(self):
        def half(error):
            def steam(server):
                manifest(server / "steamapps", build=NEWER.build, state="1026")
                (server / MAP_FILE).unlink(missing_ok=True)
                raise error
            return steam

        for error in (PrepareCancelled("Download cancelled."), PrepareError("Steam couldn’t install the ARK server.")):
            with self.assertRaises(PrepareError):
                self.check(half(error), NEWER)
            self.assertFalse((self.root / RECEIPT).exists())   # never hosted from half an update
            self.assertTrue(server_preparation.installed_here(self.root))
            self.assert_kept()
            self.check(self.update, NEWER)
            check_install(self.root, "TheIsland")
            self.assert_kept()

    def test_files_changed_or_missing_are_repaired_and_the_message_names_the_place(self):
        def tampered():
            (self.server / APPS[ASE_SERVER][1]).write_bytes(b"MZ something else")

        breaks = ((lambda: manifest(self.server / "steamapps", build=NEWER.build)),   # Steam updated it on its own
                  (lambda: (self.server / MAP_FILE).unlink()),
                  tampered)
        for spoil in breaks:
            spoil()
            with self.assertRaises(PrepareError) as said:
                check_install(self.root, "TheIsland")
            self.assertIn(CHECK_PLACE, str(said.exception))
            self.assertNotIn("Get this PC ready", str(said.exception))
            self.check(self.update, NEWER)
            check_install(self.root, "TheIsland")
        self.assert_kept()

    def test_a_check_asks_only_for_the_room_a_check_needs(self):
        words = server_preparation.need_text(CHECK_FREE, 0, 0)
        self.assertEqual(words, "about 8 GB (8 GB room for saves and updates)")
        self.assertEqual(server_preparation.need_text(server_preparation.MIN_FREE),
                         "about 36 GB (server 22 GB + download 10 GB + 4 GB room for saves and updates)")


class Files(test_ui.Preparation):
    """The fake jobs of the window tests, with a start that only notes how it was asked."""

    def __init__(self, root, ready):
        super().__init__(root, ready)
        self.started = []

    def start(self, check=False):
        self.busy = True
        self.started.append(check)
        self.cancel.clear()


class CheckRowTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def make(self, evidence=test_ui.IDLE, ready=True, **more):
        self.enterContext(patch.object(test_ui, "Preparation", Files))
        for module in ("state", "hosting"):
            self.enterContext(patch(f"sharever_connect.views.{module}.windows_supported", return_value=True))
        window = super().make(evidence, ready, **more)
        window.guide.close_guide()
        self.model = window.ctx.preparation
        self.settings = window.views[SETTINGS]
        window.take_me_there(SETTINGS, f"setting:{CHECK_TITLE}")
        self.app.processEvents()
        return window

    @property
    def said(self):
        self.app.processEvents()
        return self.settings.check_row.detail.text()

    def installed(self):
        server = self.prep.root / "server"
        manifest(server / "steamapps")
        image(server / APPS[ASE_SERVER][1])

    def ends(self, prepared, error=""):
        self.prep.finished.emit(prepared, error)
        for _ in range(3):
            self.app.processEvents()

    def test_the_row_checks_shows_progress_and_cancels(self):
        self.make()
        row, press = self.settings.check_row, self.settings.check_files
        self.assertTrue(row.isVisibleTo(self.settings))
        self.assertEqual(self.said, "Checks and updates the ARK server files. Worlds and saves stay.")
        self.assertEqual((press.text(), press.isEnabled()), ("Check files", True))
        press.click()
        self.assertEqual(self.prep.started, [True])
        self.model.progress = Progress("Downloading the ARK server", 3 * GIB, 10 * GIB)
        self.settings.refresh()
        self.assertIn("Downloading the ARK server · Step 2 of 5 · 30%", self.said)
        self.assertEqual(press.text(), "Cancel")
        press.click()
        self.assertTrue(self.prep.cancel.is_set())
        self.assertFalse(press.isEnabled())
        self.ends(None, "Download cancelled. If you start again, it continues where it stopped.")
        self.assertEqual(self.said, "The check was cancelled. The server files here stay as they were.")
        self.assertTrue(press.isEnabled())
        self.assertNotIn("files_failed", [note.key for note in self.notes])   # the player's own cancel is no news

    def test_a_check_that_stopped_half_way_goes_on_from_every_place(self):
        window = self.make()
        self.installed()
        press = self.settings.check_files
        press.click()
        (self.prep.root / RECEIPT).unlink()   # Steam had begun
        self.ends(None, "The download from Steam stopped.")
        self.assertIn("Worlds can’t start on this PC until the check has finished", self.said)
        self.assertEqual((press.text(), press.isEnabled()), ("Check files", True))
        with patch.object(type(self.model), "free_bytes", return_value=9 * GIB):   # far from 36 GB: still goes on
            press.click()
            self.ends(None, "The download from Steam stopped.")
            window.open_view(WORLDS)
            worlds = window.views[WORLDS]
            worlds.refresh()
            self.assertTrue(worlds.files.isVisibleTo(worlds))
            self.assertIn("didn’t finish", worlds.files_text.text())
            worlds.files_action.click()
            page = window.views[HOSTING]
            self.app.processEvents()
            again = next(b for b in page.findChildren(QPushButton) if b.text() == "Check server files"
                         and b.isVisibleTo(page))
            again.click()
        self.assertEqual(self.prep.started, [True, True, True])

    def test_off_with_a_plain_reason_while_a_world_uses_the_files(self):
        self.make(test_ui.LIVE)
        press = self.settings.check_files
        for phase, active, busy, words in (
                (Phase.PLAYING, True, False, "A world is running on this PC. Save and stop it first."),
                (Phase.STARTING, True, False, "A world is starting"), (Phase.SAVING, True, False, "is saving"),
                (Phase.STOPPING, True, False, "is stopping"), (Phase.STOPPED, None, False, "still checking"),
                (Phase.STOPPED, False, True, "Connect is busy")):
            self.hosting.evidence = Evidence(phase=phase, process_running=active)
            self.hosting.busy = busy
            with patch.object(self.hosting, "active", return_value=active):
                self.hosting.changed.emit()
                self.assertIn(words, self.said)
                self.assertFalse(press.isEnabled())
                self.assertFalse(self.model.check_files(self.hosting))
        self.hosting.busy = False
        self.prep.can_prepare = lambda: False   # a start sharever.app asked for holds the PC
        self.hosting.changed.emit()
        self.assertIn("Connect is busy", self.said)
        self.prep.can_prepare = lambda: True
        self.hosting.changed.emit()
        self.assertTrue(press.isEnabled())
        self.assertEqual(self.prep.started, [])

    def test_the_result_says_whether_anything_was_new(self):
        from types import SimpleNamespace
        self.make()
        self.settings.check_files.click()
        self.model._build_before = BUILD.build
        self.ends(SimpleNamespace(build=BUILD))
        self.assertEqual(self.said, "The server files are complete and up to date.")
        self.settings.check_files.click()
        self.model._build_before = BUILD.build
        self.ends(SimpleNamespace(build=NEWER))
        self.assertEqual(self.said, "The server files are updated to the newest version from Steam.")

    def test_without_server_files_the_row_offers_the_download(self):
        self.make(ready=False)
        self.assertEqual(self.settings.check_files.text(), "Download…")
        self.assertIn("aren’t on this PC yet", self.said)
        with patch.object(type(self.model), "prepare") as asked:
            self.settings.check_files.click()
        asked.assert_called_once()

    def test_a_start_the_files_stopped_has_a_button_to_the_place(self):
        window = self.make()
        window.open_view(WORLDS)
        worlds = window.views[WORLDS]
        failure = {"step": 0, "reason": f"The files for this map are missing. Go to {CHECK_PLACE}, then start the world "
                                        "again.", "at": time.time(), "worldId": None, "key": "island", "name": "Island"}
        worlds.show_start_failure(failure)
        steps = worlds.steps
        self.assertFalse(steps.fix.isHidden())
        self.assertEqual((steps.fix.property("kind"), steps.retry.property("kind")), ("primary", "secondary"))
        steps.fix.click()
        self.app.processEvents()
        self.assertTrue(self.settings.isVisible())
        self.assertTrue(self.settings.check_row.isVisibleTo(self.settings))
        worlds.show_start_failure({**failure, "reason": "The mod couldn’t be downloaded."})
        self.assertTrue(steps.fix.isHidden())
        self.assertEqual(steps.retry.property("kind"), "primary")


class CheckJobTests(unittest.TestCase):
    def test_a_check_never_writes_arks_settings_and_a_wake_goes_on_checking(self):
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        jobs = preparation_panel.PreparationJobs(paths)
        self.addCleanup(jobs.close)
        jobs.inventory = Discovery((), (), ())
        dropped = PrepareError("The download from Steam stopped.")
        dropped.kind = "network"
        with patch.object(preparation_panel, "prepare_server", side_effect=dropped) as prepare:
            for start in (lambda: jobs.start(check=True), jobs.resume_after_wake):
                start()
                jobs.running.result(10)
                self.assertIsNone(prepare.call_args.kwargs["allow_steam_family_sharing"])
                jobs.busy = False
            jobs.start()
            jobs.running.result(10)
            self.assertIs(prepare.call_args.kwargs["allow_steam_family_sharing"], True)


if __name__ == "__main__":
    unittest.main()
