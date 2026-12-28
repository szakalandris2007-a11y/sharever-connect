"""A slower PC (27 Dec, a friend of the owner's): Steam closed, ARK on an external SSD that sleeps or isn't plugged in.
The window never waits for a drive or for Steam, says what is missing, and goes on by itself once it is there."""

import json
import os
import threading
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import game_discovery, hosting_panel, launch, quick_look
from sharever_connect.ark_join import ClientState, JoinStage, JoinTarget, check_client
from sharever_connect.game_discovery import ASE_CLIENT, Discovery, Installation, discover
from sharever_connect.hang_watch import HELD_S, HangWatch
from sharever_connect.quick_look import QuickLook, do_soon
from sharever_connect.server_preparation import RECEIPT
from sharever_connect.views import state
from sharever_connect.views.common import DIAGNOSTICS, HOME, SETTINGS, WORLDS
from tests import test_ui
from tests.test_settings_crash import Base

HELD = 1.5   # seconds the window may take in these tests; the drive below takes much longer


def pump_until(app, true, longest=8.0):
    end = time.monotonic() + longest
    while time.monotonic() < end:
        app.processEvents()
        if true():
            return True
        time.sleep(0.005)
    return False


class QuickLookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.go = threading.Event()
        self.addCleanup(self.go.set)
        self.looks, self.late = QuickLook(), []
        self.looks.late.connect(self.late.append)

    def slow(self, value):
        def work():
            self.go.wait(20)
            return value
        return work

    def test_a_fast_answer_is_the_answer(self):
        self.assertEqual(self.looks.ask("a", lambda: 5), 5)
        self.assertEqual(self.looks.ask("a", lambda: 6), 6, "every ask looks anew")
        self.app.processEvents()
        self.assertEqual(self.late, [])

    def test_a_slow_drive_is_waited_for_once_and_only_briefly(self):
        began = time.monotonic()
        self.assertEqual(self.looks.ask("a", self.slow(True), False), False)
        for _ in range(200):
            self.assertEqual(self.looks.ask("a", self.slow(True), False), False)
        self.assertLess(time.monotonic() - began, HELD)
        self.assertTrue(self.looks.waiting("a"))
        self.go.set()
        self.assertTrue(pump_until(self.app, lambda: self.late == ["a"]))
        self.assertIs(self.looks.ask("a", self.slow(True), False), True)

    def test_the_answer_before_stands_in_and_the_same_answer_is_no_news(self):
        self.looks.ask("a", lambda: 7)
        self.assertEqual(self.looks.ask("a", self.slow(7)), 7)
        self.go.set()
        self.assertTrue(pump_until(self.app, lambda: not self.looks.waiting("a")))
        self.assertEqual(self.late, [], "the pages are not refreshed in a circle by a drive that is always slow")

    def test_a_look_that_fails_leaves_the_default(self):
        def broken():
            raise OSError("away")
        self.assertIs(self.looks.ask("a", broken, False), False)

    def test_a_worker_gets_the_real_answer(self):
        found = []
        thread = threading.Thread(target=lambda: found.append(self.looks.ask("a", lambda: time.sleep(0.4) or 9)))
        thread.start()
        thread.join(5)
        self.assertEqual(found, [9])

    def test_do_soon_tells_later_what_wasnt_known_in_time(self):
        told = []
        self.assertIs(do_soon(lambda: False, told.append), False)
        self.assertIsNone(do_soon(self.slow(False), told.append, wait=0.02))
        self.assertEqual(told, [])
        self.go.set()
        self.assertTrue(pump_until(self.app, lambda: told == [False]))


class WindowTests(Base):
    """The whole window, its server folder on a drive that doesn't answer."""

    def setUp(self):
        self.go = threading.Event()
        self.addCleanup(self.go.set)
        self.held = []
        main = threading.current_thread()
        for name in ("free_at", "installed_here", "anything_here", "drive_away"):
            real = getattr(state, name)

            def slow(*args, _real=real, _name=name):
                if threading.current_thread() is main:
                    self.held.append(_name)
                self.go.wait(30)
                return _real(*args)
            self.enterContext(patch.object(state, name, slow))
        real_file = Path.is_file

        def is_file(path, *args, **kwargs):
            if path.name == RECEIPT:
                if threading.current_thread() is main:
                    self.held.append(RECEIPT)
                self.go.wait(30)
            return real_file(path, *args, **kwargs)
        self.enterContext(patch.object(Path, "is_file", is_file))

    def test_every_page_opens_while_the_drive_sleeps_and_tells_when_it_woke(self):
        began = time.monotonic()
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        self.assertEqual(self.held, [], "asked on the UI thread")
        self.assertLess(time.monotonic() - began, 20, "built without waiting for the drive's 30 seconds")
        prep = window.ctx.preparation
        for page in (HOME, WORLDS, SETTINGS, DIAGNOSTICS):
            window.open_view(page)
            self.pump(4)
        self.assertEqual(self.held, [])
        self.assertFalse(prep.ready)
        self.assertEqual(prep.drive_state, "waiting")
        home = window.views[HOME]
        home.refresh()
        self.assertIn("Waiting for the drive to answer", home.files.detail.text())
        self.go.set()
        self.assertTrue(pump_until(self.app, lambda: prep.ready), "the drive woke up and the pages know it")
        self.assertEqual(prep.drive_state, "")
        self.assertIsNotNone(prep.free_bytes_shown())


class AwayTests(unittest.TestCase):
    """ARK in a Steam library on a drive that isn't connected."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.steam, self.ssd = self.root / "Steam", self.root / "ssd"
        (self.steam / "steamapps").mkdir(parents=True)
        self.lists({ASE_CLIENT: "1"})
        self.here = False
        self.enterContext(patch.object(game_discovery, "drive_there",
                                       lambda path: self.here or not str(path).startswith(str(self.ssd))))

    def lists(self, apps):
        entries = "".join(f'"{key}" "{value}" ' for key, value in apps.items())
        path = json.dumps(str(self.ssd))
        (self.steam / "steamapps/libraryfolders.vdf").write_text(
            f'"libraryfolders" {{ "0" {{ "path" {json.dumps(str(self.steam))} "apps" {{ }} }} '
            f'"1" {{ "path" {path} "apps" {{ {entries}}} }} }}', encoding="utf-8")

    def look(self, **more):
        return discover(steam_roots=[self.steam], drives=(), **more)

    def test_steams_own_list_says_ark_is_on_the_drive_that_is_away(self):
        found = self.look()
        self.assertEqual(found.away, (self.ssd,))
        self.assertIs(check_client(found), JoinStage.CLIENT_AWAY)

    def test_a_library_without_ark_or_a_connected_drive_is_no_reason(self):
        self.lists({"730": "1"})
        self.assertEqual(self.look().away, ())
        self.lists({ASE_CLIENT: "1"})
        self.here = True
        self.assertEqual(self.look().away, ())
        self.assertIs(check_client(self.look()), JoinStage.CLIENT_NOT_FOUND)

    def test_a_folder_chosen_with_locate(self):
        self.lists({})
        self.assertEqual(self.look(manual=[self.ssd / "ARK"]).away, (self.ssd / "ARK",))


GAME = Installation("ARK: Survival Evolved", Path("g"), Path("g/a.exe"), "client", ASE_CLIENT, "1", "public")
AWAY, FOUND, NOTHING = Discovery((), (), (), (Path("E:/Lib"),)), Discovery((), (), (GAME,)), Discovery((), (), ())


class ComesBackTests(Base):
    def test_in_the_tray_nothing_ticks_and_coming_back_looks_at_once(self):
        with patch.object(state, "drives_now", lambda: 5):
            window = self.make(test_ui.IDLE)
            prep = window.ctx.preparation
            asked = []
            prep.jobs.refresh = lambda quiet=False: asked.append(quiet)
            prep.scanning = False
            self.assertTrue(prep._drive_timer.isActive(), "watched while the window can be seen")
            window.hide()
            self.app.processEvents()
            self.assertFalse(prep._drive_timer.isActive())
            window.show()
            self.app.processEvents()
            self.assertEqual(asked, [], "the same drives as before")
            window.hide()
        with patch.object(state, "drives_now", lambda: 13):   # plugged in while Connect was in the tray
            self.app.processEvents()
            self.assertEqual(asked, [])
            window.show()
            self.app.processEvents()
            self.assertEqual(asked, [True])
            self.assertTrue(prep._drive_timer.isActive())
            window.hide()
        self.assertFalse(prep._drive_timer.isActive())

    def test_a_drive_that_comes_or_goes_is_noticed_and_said(self):
        window = self.make(test_ui.IDLE)
        prep = window.ctx.preparation
        asked = []
        prep.jobs.refresh = lambda quiet=False: asked.append(quiet)
        prep.jobs.inventory = AWAY
        prep.scanning = False
        with patch.object(state, "drive_name", lambda folder: "E:"):
            self.assertEqual(prep.client_away(), "E:")
            self.assertIn("isn’t connected", prep.inventory_text())
            window.views[HOME].refresh()
            words = " ".join(value for _, value, _ in window.views[DIAGNOSTICS].checks())
            self.assertIn("On E:, which isn’t connected. Plug it in.", words)
        with patch.object(state, "drives_now", lambda: prep._drives):
            prep.watch_drives()
        self.assertEqual(asked, [], "nothing changed: nothing is looked for")
        with patch.object(state, "drives_now", lambda: 12345):
            prep.jobs.busy = True
            prep.watch_drives()
            self.assertEqual(asked, [], "not in the middle of a download")
            prep.jobs.busy = False
            prep.watch_drives()
            self.assertEqual(asked, [True], "looked for quietly, once")
            prep.watch_drives()
            self.assertEqual(asked, [True])
        self.assertIs(prep.inventory, AWAY, "what is known stays shown")
        prep._found(prep.jobs.generation, FOUND)
        self.assertTrue(prep.client_found())
        self.assertEqual(prep.client_away(), "")
        prep._found(prep.jobs.generation, None)
        self.assertIs(prep.inventory, FOUND, "a look that failed takes nothing away")


class Jobs:
    """HostingJobs' join, without its engine, workers and timers."""

    def __init__(self, test, remote=False):
        self.jobs = jobs = hosting_panel.HostingJobs.__new__(hosting_panel.HostingJobs)
        hosting_panel.QObject.__init__(jobs)
        test.addCleanup(jobs.deleteLater)
        key = str(uuid.uuid4())
        jobs.join_target = JoinTarget(key, "Test", "TheIsland", 7777, 27015, remote=remote)
        jobs.evidence = replace(test_ui.LIVE, world=key, join_target=jobs.join_target)
        jobs.closed = jobs.busy = False
        jobs.diagnostics = jobs.network = None
        jobs.join_id, jobs.join_stage, jobs.join_away = uuid.uuid4(), JoinStage.CHECKING, None
        jobs.steam_handoff_until, jobs.steam_was_off = 0.0, False
        jobs._keep_pc_on = lambda: None
        self.again = []
        jobs.request_join = lambda: self.again.append("own")
        jobs.request_join_friend = lambda target: self.again.append(target)


class JoinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_join_goes_on_when_the_drive_is_back(self):
        for remote in (False, True):
            with self.subTest(remote=remote):
                made = Jobs(self, remote)
                jobs = made.jobs
                jobs._checked_join(jobs.join_id, JoinStage.CLIENT_AWAY, None)
                self.assertIs(jobs.join_stage, JoinStage.CLIENT_AWAY)
                for answer in (None, AWAY, NOTHING):
                    jobs._ark_looked_for(1, answer)
                self.assertEqual(made.again, [])
                jobs._ark_looked_for(1, FOUND)
                jobs._ark_looked_for(2, FOUND)
                self.assertEqual(made.again, [jobs.join_target if remote else "own"], "once")

    def test_not_after_another_join_or_a_long_time(self):
        made = Jobs(self)
        jobs = made.jobs
        jobs._checked_join(jobs.join_id, JoinStage.CLIENT_AWAY, None)
        jobs.join_id = uuid.uuid4()
        jobs._ark_looked_for(1, FOUND)
        made = Jobs(self)
        jobs = made.jobs
        jobs._checked_join(jobs.join_id, JoinStage.CLIENT_AWAY, None)
        jobs.join_away = (jobs.join_id, time.monotonic() - 1)
        jobs._ark_looked_for(1, FOUND)
        self.assertEqual(made.again, [])

    def test_steam_that_opens_slowly_holds_nothing_and_a_late_no_is_said(self):
        go = threading.Event()
        self.addCleanup(go.set)
        jobs = Jobs(self).jobs
        jobs.steam_was_off = True
        with patch.object(hosting_panel.QDesktopServices, "openUrl", side_effect=lambda _url: go.wait(20) and False):
            began = time.monotonic()
            jobs._checked_join(jobs.join_id, None, ClientState.CLOSED)
            self.assertLess(time.monotonic() - began, HELD)
            self.assertIs(jobs.join_stage, JoinStage.STEAM_STARTING)
            self.assertTrue(jobs.joining)
            self.assertGreater(jobs.join_deadline - began, hosting_panel.JOIN_WAIT + 200)
            go.set()
            self.assertTrue(pump_until(self.app, lambda: jobs.join_stage is JoinStage.STEAM_UNAVAILABLE))

    def test_ark_seen_after_steams_start_gives_the_usual_steps(self):
        jobs = Jobs(self).jobs
        jobs.steam_was_off = True
        with patch.object(hosting_panel.QDesktopServices, "openUrl", return_value=True):
            jobs._checked_join(jobs.join_id, None, ClientState.CLOSED)
        jobs._client_now(ClientState.CLOSED)
        self.assertIs(jobs.join_stage, JoinStage.STEAM_STARTING)
        jobs._client_now(ClientState.STARTING)
        self.assertIs(jobs.join_stage, JoinStage.IN_GAME)


class AliveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_splash_is_drawn_between_the_parts_of_the_window(self):
        drawn = []
        launch.set_breath(SimpleNamespace(repaint=lambda: drawn.append(1)))
        self.addCleanup(launch.set_breath, None)
        launch.breathe()
        launch.breathe()
        self.assertEqual(len(drawn), 1, "not more often than it helps")
        launch._breath[1] = 0.0
        launch.breathe()
        launch.set_breath(None)
        launch.breathe()
        self.assertEqual(len(drawn), 2)

    def test_the_log_says_what_held_the_window_and_when_it_came_back(self):
        now = [100.0]
        watch = HangWatch(clock=lambda: now[0])
        self.addCleanup(watch.close)

        def later(seconds, alive=False):
            for _ in range(seconds):
                now[0] += 1
                if alive:
                    watch.alive()
                line = watch.look()
                if line:
                    return line
            return ""
        self.assertEqual(later(20, alive=True), "")
        with self.assertLogs("sharever_connect.hang_watch", "WARNING") as logs:
            self.assertEqual(later(int(HELD_S) + 2), "held")
            self.assertEqual(later(20), "", "one line for one hang")
            self.assertEqual(later(1, alive=True), "back")
        self.assertIn("held by", logs.output[0])
        self.assertIn("answers again", logs.output[1])
        now[0] += 3600   # the PC slept: the watching thread too
        self.assertEqual(watch.look(), "")
        self.assertEqual(later(2), "")


if __name__ == "__main__":
    unittest.main()
