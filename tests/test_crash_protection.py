"""Crash protection: a save every 5 minutes while people play, a switch per world that is on by default.

Off is exactly the old timer (every 10 minutes, players or not). On saves every PROTECTED_SAVE_SECONDS while anyone
plays (an unknown count counts as playing), every AUTO_SAVE_SECONDS while saves are slow, and with nobody playing
only once, a little after the last player left. The switch lives in world_access (local and web worlds alike) and
travels with a web world's "play" settings, beside them in the package so older Connect versions still read it.
Clocks are patched: nothing here waits for real."""

import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sharever_connect import ark_hosting, world_handoff, world_saves
from sharever_connect.ark_hosting import (AUTO_SAVE_SECONDS, LEFT_SAVE_SECONDS, PROTECTED_SAVE_SECONDS,
                                          SLOW_SAVE_SECONDS, ArkHosting, Ports, Run)
from sharever_connect.ark_local_protocol import LocalOperation
from sharever_connect.ark_worlds import World
from sharever_connect.world_access import Access, WorldAccess, arrived, travelling, valid_travelling
from tests.test_world_access import Mirror

KEY = "a" * 32
REAL_SLEEP = time.sleep


class Engine(unittest.TestCase):
    """The engine's timer, with SaveWorld itself replaced by a fake that is proven at once."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.world = World(KEY, "TheIsland", "The Island", str(self.root / "install"))   # no files: no ARK autosave
        self.host = ArkHosting(self.root / "host.json", lambda evidence: None, protection=Mirror())
        self.host.worlds[KEY] = self.world
        self.run = Run(KEY, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0)
        self.host._write(run=self.run)
        self.now = 1000.0
        self.saved = []           # the fake clock at each timed save
        self.ark_seconds = 1.0    # ARK's part of each fake save
        self.enterContext(patch("sharever_connect.ark_hosting.time.monotonic", lambda: self.now))
        self.enterContext(patch.object(self.host, "_save", side_effect=self.fake_save))
        self.enterContext(patch.object(self.host, "_snapshot"))

    def fake_save(self, run, world, guard=lambda: None):
        # What _save does once a save is proven, with ARK taking ark_seconds.
        self.saved.append(self.now)
        self.host.next_auto_save = self.now + AUTO_SAVE_SECONDS
        self.host._save_times.append(self.ark_seconds)
        self.host._played = False
        return run, (("TheIsland.ark", 1, len(self.saved), 1),)

    def play(self, seconds, players, step=15):
        """Let ``seconds`` pass, the engine checking every ``step`` seconds with ``players`` online."""
        end = self.now + seconds
        while self.now < end:
            self.now += step
            self.host._automatic(self.run, self.world, players)

    def gaps(self):
        return [round(b - a) for a, b in zip(self.saved, self.saved[1:])]

    def protect(self, on):
        self.host.access.set(KEY, Access(crash_protection=on))
        self.host._protection = None


class TimerTests(Engine):
    def test_on_with_players_saves_every_5_minutes(self):
        self.play(31 * 60, 2)
        self.assertEqual(len(self.saved), 6)
        self.assertEqual(set(self.gaps()), {PROTECTED_SAVE_SECONDS})
        self.assertEqual(PROTECTED_SAVE_SECONDS, 300)

    def test_on_with_nobody_sends_no_timed_save_then_one_after_the_last_player_leaves(self):
        self.play(40 * 60, 0)
        self.assertEqual(self.saved, [])                          # nothing changes in an empty world
        self.play(2 * 60, 1)                                      # someone plays a little
        self.assertEqual(self.saved, [])
        left = self.now
        self.play(30 * 60, 0)                                     # and leaves
        self.assertEqual(len(self.saved), 1)                      # one save of what they played
        self.assertGreaterEqual(self.saved[0] - left, LEFT_SAVE_SECONDS)
        self.assertLess(self.saved[0] - left, LEFT_SAVE_SECONDS + 20)
        self.play(2, 1, step=1)                                   # back: the next save is 5 minutes after
        before = len(self.saved)
        self.play(PROTECTED_SAVE_SECONDS - 20, 1)
        self.assertEqual(len(self.saved), before)

    def test_coming_back_to_an_empty_world_does_not_save_at_once(self):
        self.play(40 * 60, 0)
        self.play(PROTECTED_SAVE_SECONDS - 20, 1)
        self.assertEqual(self.saved, [])                          # the first save is 5 minutes into the play
        self.play(30, 1)
        self.assertEqual(len(self.saved), 1)

    def test_a_failed_save_after_leaving_is_not_retried_while_nobody_plays(self):
        self.host._save.side_effect = ark_hosting.PrepareError("x")
        self.play(60, 1)
        self.play(30 * 60, 0)
        self.assertEqual(self.host._save.call_count, 1)

    def test_an_unknown_player_count_counts_as_people_playing(self):
        self.play(31 * 60, None)
        self.assertEqual(set(self.gaps()), {PROTECTED_SAVE_SECONDS})
        self.saved.clear()
        self.host._automatic(self.run, self.world)                # the old call, without a count
        self.play(PROTECTED_SAVE_SECONDS + 15, None)
        self.assertEqual(len(self.saved), 1)

    def test_slow_saves_go_back_to_10_minutes_until_they_are_fast_again(self):
        with self.assertLogs("sharever_connect.ark_hosting", "INFO") as logged:
            self.ark_seconds = SLOW_SAVE_SECONDS + 3
            self.play(16 * 60, 3)
            self.assertEqual(self.gaps()[-1], AUTO_SAVE_SECONDS)   # the first slow save made it 10 minutes
            self.ark_seconds = 1.0
            self.saved.clear()
            self.play(61 * 60, 3)
        gaps = self.gaps()
        self.assertEqual(gaps[-3:], [PROTECTED_SAVE_SECONDS] * 3)  # fast again: every 5 minutes
        self.assertIn(AUTO_SAVE_SECONDS, gaps)                     # while the average was still slow
        lines = [line for line in logged.output if "every" in line]
        self.assertIn("Timed saves every 300 s", lines[0])
        self.assertTrue(any("every 600 s" in line for line in lines))
        for line in logged.output:                                 # seconds only: no ids, names or paths
            self.assertNotIn(KEY, line)
            self.assertNotIn("Island", line)
            self.assertNotIn(str(self.root), line)

    def test_off_is_every_10_minutes_players_or_not(self):
        self.protect(False)
        self.play(21 * 60, 0)
        self.play(21 * 60, 4)
        self.play(21 * 60, None)
        self.assertEqual(set(self.gaps()), {AUTO_SAVE_SECONDS})
        self.assertEqual(len(self.saved), 6)

    def test_on_never_saves_less_often_than_off_while_people_play(self):
        for slow in (False, True):
            self.saved.clear()
            self.ark_seconds = SLOW_SAVE_SECONDS * 4 if slow else 0.5
            self.play(61 * 60, 1)
            self.assertLessEqual(max(self.gaps()), AUTO_SAVE_SECONDS)

    def test_the_switch_is_read_again_when_it_changes(self):
        self.play(11 * 60, 1)
        self.assertEqual(self.gaps(), [PROTECTED_SAVE_SECONDS])
        self.protect(False)
        self.saved.clear()
        self.play(31 * 60, 1)
        self.assertEqual(set(self.gaps()), {AUTO_SAVE_SECONDS})

    def test_an_unreadable_switch_counts_as_on(self):
        (self.root / "world-access.dpapi").write_bytes(b"garbage")
        self.host._protection = None
        self.assertTrue(self.host.crash_protection(KEY, self.now))


class MeasuredSaveTests(unittest.TestCase):
    """The real _save measures ARK's part: SaveWorld sent → the map first changed, not the 3 s proof."""

    def test_the_duration_is_kept_in_the_evidence(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        world = World(KEY, "TheIsland", "The Island", str(root / "install"))
        published = []
        host = ArkHosting(root / "host.json", published.append, protection=Mirror())
        host.worlds[KEY] = world
        run = Run(KEY, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0)
        host._write(run=run)
        round_trip = FakeSaveWorld(ark_seconds=7.0)
        with round_trip.patched(host):
            host._save(run, world)
        self.assertAlmostEqual(host._save_times[-1], 7.0, delta=0.5)
        self.assertGreaterEqual(round_trip.clock - round_trip.sent, 7.0 + ark_hosting.SAVE_STABLE_SECONDS)
        host._emit(ark_hosting.Phase.READY, True)
        self.assertAlmostEqual(published[-1].save_seconds, 7.0, delta=0.5)


class FakeSaveWorld:
    """ARK's control channel and world files: SaveWorld is acknowledged, the map changes ark_seconds later."""

    def __init__(self, ark_seconds):
        self.ark_seconds = ark_seconds
        self.clock = 0.0
        self.sent = None
        self.threads = set()
        self.yield_real = False

    def monotonic(self):
        return self.clock

    def sleep(self, seconds):
        self.threads.add(threading.get_ident())
        self.clock += seconds
        if self.yield_real:
            REAL_SLEEP(0.001)    # let the UI thread run, as ARK's disk would

    def command(self, run, world, operation, **_):
        self.threads.add(threading.get_ident())
        assert operation is LocalOperation.SAVE
        self.sent = self.clock

    def stamp(self, world):
        self.threads.add(threading.get_ident())
        changed = self.sent is not None and self.clock - self.sent >= self.ark_seconds
        return (("TheIsland.ark", 200 if changed else 100, 2 if changed else 1, 9),)

    def patched(self, host):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch("sharever_connect.ark_hosting.time.monotonic", self.monotonic))
        stack.enter_context(patch("sharever_connect.ark_hosting.time.sleep", self.sleep))
        stack.enter_context(patch("sharever_connect.ark_hosting.save_stamp", self.stamp))
        stack.enter_context(patch("sharever_connect.ark_hosting.check_disk"))
        stack.enter_context(patch.object(host, "_process", return_value=Mock()))
        stack.enter_context(patch.object(host, "_command", self.command))
        return stack


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class UiThreadTests(unittest.TestCase):
    def test_the_measured_save_round_trip_adds_no_work_on_the_ui_thread(self):
        import gc

        from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal
        from PySide6.QtWidgets import QApplication

        from sharever_connect.frame_watchdog import FrameWatchdog

        app = QApplication.instance() or QApplication([])
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        world = World(KEY, "TheIsland", "The Island", str(root / "install"))

        class Bridge(QObject):   # as HostingJobs: evidence from the worker arrives on the UI thread
            published = Signal(object)

        bridge = Bridge()
        arrived_on = []
        bridge.published.connect(lambda evidence: arrived_on.append((threading.get_ident(), evidence)))
        host = ArkHosting(root / "host.json", bridge.published.emit, protection=Mirror())
        host.worlds[KEY] = world
        run = Run(KEY, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0)
        host._write(run=run)
        round_trip = FakeSaveWorld(ark_seconds=2.0)
        round_trip.yield_real = True
        gc.collect()
        gc.freeze()
        self.addCleanup(gc.unfreeze)
        dog = FrameWatchdog(app, lambda: True, sample=True)
        self.addCleanup(dog.close)
        done = threading.Event()
        errors = []

        def worker():
            try:
                host._save(run, world)
                host._emit(ark_hosting.Phase.READY, True)
            except BaseException as error:   # noqa: BLE001 - reported on the test's thread
                errors.append(error)
            finally:
                done.set()

        with round_trip.patched(host):
            thread = threading.Thread(target=worker, name="hosting-worker")
            loop = QEventLoop()
            poll = QTimer()
            poll.setInterval(5)
            poll.timeout.connect(lambda: loop.quit() if done.is_set() else None)
            poll.start()
            thread.start()
            loop.exec()
            poll.stop()
            thread.join(5)
            for _ in range(5):
                app.processEvents()
        self.assertEqual(errors, [])
        main = threading.get_ident()
        self.assertNotIn(main, round_trip.threads)                 # SaveWorld, the files, the waits: all off it
        self.assertTrue(arrived_on)
        self.assertTrue(all(ident == main for ident, _ in arrived_on))
        self.assertAlmostEqual(arrived_on[-1][1].save_seconds, 2.0, delta=0.5)
        self.assertEqual(dog.stalls, [])


class SettingTests(unittest.TestCase):
    def test_old_records_and_packages_read_as_on(self):
        self.assertTrue(Access().crash_protection)
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "world-access.dpapi"
        import json
        old = {"version": 1, "recovered": False, "worlds": {KEY: {"password": "", "maxPlayers": 6, "pve": True,
                                                                  "gamma": True, "damage": True,
                                                                  "needsPassword": False, "passwordSetAt": 0.0}}}
        path.write_bytes(Mirror().protect(json.dumps(old).encode("utf-8")))
        store = WorldAccess(path, Mirror())
        self.assertTrue(store.get(KEY).crash_protection)
        old_play = {"maxPlayers": 6, "pve": None, "gamma": None, "damage": None, "passwordProtected": False}
        self.assertTrue(valid_travelling(old_play))
        self.assertTrue(arrived(Access(), old_play).crash_protection)
        self.assertTrue(world_handoff._play({"play": old_play})["crashProtection"])

    def test_the_switch_is_kept_per_world(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "world-access.dpapi"
        store = WorldAccess(path, Mirror())
        store.set(KEY, Access(crash_protection=False))
        self.assertFalse(store.get(KEY).crash_protection)
        self.assertTrue(store.get("c" * 32).crash_protection)
        store.set(KEY, Access())
        self.assertTrue(store.get(KEY).crash_protection)
        with self.assertRaises(ValueError):
            store.set(KEY, Access(crash_protection=None))
        self.assertFalse(valid_travelling({**travelling(Access()), "crashProtection": "no"}))


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class TravelTests(unittest.TestCase):
    def test_the_owners_choice_travels_with_a_web_worlds_play_settings(self):
        from tests.test_handover import KEY as WEB_KEY, WORLD_ID, write_saves
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        world = World(WEB_KEY, "TheIsland", "Crew Island", str(root / "here"), has_verified_save=True,
                      studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(world, b"save")
        snapshot = world_saves.take(world, "autosave")[0]
        for pc in ("owner", "crew", "crew-install"):
            (root / pc).mkdir()
        owner = ArkHosting(root / "owner" / "host.json", lambda evidence: None, protection=Mirror())
        owner.access.set(WEB_KEY, Access(crash_protection=False))
        play = owner.travelling(WEB_KEY)
        self.assertIs(play["crashProtection"], False)
        package = world_handoff.export_package(world, snapshot, root / "out", world_id=WORLD_ID, host_epoch=4,
                                               play=play)
        import json
        import zipfile
        with zipfile.ZipFile(package.path) as archive:
            metadata = json.loads(archive.read(next(n for n in archive.namelist() if n.endswith(".json"))))
        # Beside "play", never in it: an older Connect refuses a "play" with keys it doesn't know.
        self.assertNotIn("crashProtection", metadata["play"])
        self.assertIs(metadata["crashProtection"], False)
        read = world_handoff.read_package(package.path)
        self.assertIs(read.play["crashProtection"], False)
        host = ArkHosting(root / "crew" / "host.json", lambda evidence: None, protection=Mirror())
        with patch("sharever_connect.ark_hosting.server_build", return_value=None):
            host.import_handover(str(root / "crew-install"), read)
        self.assertFalse(host.access.get(WEB_KEY).crash_protection)   # the next host uses the owner's choice
        self.assertFalse(host.crash_protection(WEB_KEY, 0.0))


class SwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_the_switch_saves_the_setting(self):
        import uuid

        from PySide6.QtCore import Qt

        from sharever_connect.components import Toggle
        from sharever_connect.views.worlds import AccessDialog
        local = World(KEY, "TheIsland", "Island", "C:/x")
        dialog = AccessDialog(None, local, Access())
        self.addCleanup(dialog.deleteLater)
        switch = dialog.protection
        self.assertIsInstance(switch, Toggle)
        self.assertTrue(switch.isChecked())                       # on by default
        self.assertEqual(switch.focusPolicy(), Qt.FocusPolicy.NoFocus)
        texts = [w.text() for w in dialog.findChildren(type(dialog.problem))]
        self.assertIn("Crash protection", texts)
        self.assertIn("Saves every 5 minutes while people play.", texts)
        switch.setChecked(False)
        self.assertEqual(dialog.access(), Access(crash_protection=False))
        # A web world: only its owner changes it; anyone else keeps the owner's choice.
        web = World(uuid.UUID("313dd61d-1683-4022-a691-4919f2d121f2").hex, "TheIsland", "Web", "C:/x", studio=True)
        crew = AccessDialog(None, web, Access(crash_protection=False), owner=False)
        self.addCleanup(crew.deleteLater)
        self.assertFalse(crew.protection.isEnabled())
        crew.protection.setChecked(True)
        self.assertFalse(crew.access().crash_protection)
        owner = AccessDialog(None, web, Access(crash_protection=False), owner=True)
        self.addCleanup(owner.deleteLater)
        owner.protection.setChecked(True)
        self.assertTrue(owner.access().crash_protection)

    def test_saving_through_hosting_reaches_the_running_engine(self):
        from sharever_connect.hosting_panel import HostingJobs
        engine = Mock()
        engine._protection = ("x", False, 0.0)
        jobs = Mock(engine=engine)
        HostingJobs.set_world_access(jobs, World(KEY, "TheIsland", "Island", "C:/x"), Access(crash_protection=False))
        engine.access.set.assert_called_once_with(KEY, Access(crash_protection=False))
        self.assertIsNone(engine._protection)                     # read again at the next check


if __name__ == "__main__":
    unittest.main()
