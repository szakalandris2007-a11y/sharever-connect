"""No sleep while a world starts or runs here, and a resume is noticed (0.4.8)."""

import unittest
from types import SimpleNamespace

from sharever_connect.ark_hosting import Phase
from sharever_connect.keep_awake import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, KeepAwake, SleepClock, wants_awake


class KeepAwakeTests(unittest.TestCase):
    def test_the_system_stays_awake_while_a_world_starts_or_runs_never_the_display(self):
        calls = []
        awake = KeepAwake(lambda flags: calls.append(flags) or True)
        self.assertTrue(awake.update(True))
        self.assertFalse(awake.update(True))           # asked once, not on every tick
        awake.release()
        self.assertEqual(calls, [ES_CONTINUOUS | ES_SYSTEM_REQUIRED, ES_CONTINUOUS])
        self.assertFalse(calls[0] & 0x00000002)        # ES_DISPLAY_REQUIRED: the screen may turn off

    def test_what_needs_this_pc_awake(self):
        self.assertTrue(wants_awake(SimpleNamespace(process_running=True, phase=Phase.READY)))
        self.assertTrue(wants_awake(SimpleNamespace(process_running=None, phase=Phase.STARTING)))
        self.assertTrue(wants_awake(SimpleNamespace(process_running=False, phase=Phase.STOPPED), command_busy=True))
        self.assertFalse(wants_awake(SimpleNamespace(process_running=False, phase=Phase.STOPPED)))
        self.assertFalse(wants_awake(None))

    def test_a_failed_request_is_tried_again(self):
        awake = KeepAwake(lambda flags: False)
        self.assertFalse(awake.update(True))
        self.assertFalse(awake.on)


class SleepClockTests(unittest.TestCase):
    def test_a_late_tick_means_the_pc_slept(self):
        clock = SleepClock(1000.0, gap=5, slack=30)
        self.assertEqual(clock.tick(1005.0), 0)
        self.assertEqual(clock.tick(1012.0), 0)          # a busy moment, not sleep
        self.assertEqual(clock.tick(1012.0 + 5 + 600), 600)


class StartWaitAfterSleep(unittest.TestCase):
    def test_the_start_wait_does_not_count_the_time_asleep(self):
        from pathlib import Path

        source = Path(__file__).resolve().parents[1].joinpath("sharever_connect", "command_execution.py").read_text(
            encoding="utf-8")
        self.assertIn("deadline += now - last", source)


if __name__ == "__main__":
    unittest.main()


class LoadingIsNotOpening(unittest.TestCase):
    """0.4.8: a laptop still loading ARK showed "Opening to friends" for 25 minutes."""

    def ctx(self, phase, message="", running=True, kind="world.start"):
        hosting = SimpleNamespace(evidence=SimpleNamespace(phase=phase, message=message, process_running=running),
                                  web_progress=None, web_kind=kind)
        return SimpleNamespace(hosting=hosting, preparation=None)

    def test_a_world_still_loading_stays_on_loading_the_world(self):
        from sharever_connect.views.start_steps import SERVER, current_step

        step = current_step(self.ctx(Phase.RUNNING, "ARK is loading your world…"))
        self.assertEqual(step[:2], (SERVER, "ARK is loading the map"))

    def test_only_the_wait_for_save_controls_is_the_next_step(self):
        from sharever_connect.ark_hosting import RCON_WAIT
        from sharever_connect.views.start_steps import ANSWER, STEPS, current_step

        self.assertEqual(current_step(self.ctx(Phase.RUNNING, RCON_WAIT))[0], ANSWER)
        self.assertEqual(STEPS[ANSWER][0], "Loading the world")

    def test_a_long_load_says_so_instead_of_waiting_silently(self):
        from sharever_connect.views.start_steps import SERVER, current_step

        step = current_step(self.ctx(Phase.ATTENTION, "ARK is running, but your world hasn’t answered yet."))
        self.assertEqual(step[0], SERVER)
        self.assertIn("hasn’t answered yet", step[1])


class ServerLog(unittest.TestCase):
    """0.4.8: ARK ran without a log or console, so a stuck start showed nothing to look at."""

    def test_new_runs_let_ark_write_its_log_and_older_runs_are_still_recognised(self):
        from sharever_connect.ark_hosting import Ports, Run

        world = SimpleNamespace(map="TheIsland", slot="Sharever-1")
        old = Run("a" * 32, "b" * 32, Ports(7777, 27015, 27020), 0.0, "k")
        new = Run("a" * 32, "b" * 32, Ports(7777, 27015, 27020), 0.0, "k", log=True)
        self.assertIn("-abslog=NUL", old.arguments(world, "pw"))
        self.assertNotIn("-abslog=NUL", new.arguments(world, "pw"))
        import json
        from dataclasses import asdict

        record = json.loads(json.dumps(asdict(old)))        # as the state file stores it
        record.pop("log")                                   # a record written before 0.4.8
        self.assertFalse(Run.read(record).log)

    def test_the_log_never_shows_passwords_and_only_this_runs_log_is_read(self):
        import os
        import tempfile
        import time
        from pathlib import Path

        from sharever_connect.ark_hosting import read_server_log

        with tempfile.TemporaryDirectory() as folder:
            logs = Path(folder, "ShooterGame", "Saved", "Logs")
            logs.mkdir(parents=True)
            old = logs / "ShooterGame.log"
            old.write_text("old run", encoding="utf-8")
            os.utime(old, (1000, 1000))
            self.assertEqual(read_server_log(folder, time.time()), "")
            current = logs / "ShooterGame_2.log"
            current.write_text("Commandline: TheIsland?listen?ServerAdminPassword=abc123?ServerPassword=hunter2 "
                               "-server\nLoading map\n", encoding="utf-8")
            text = read_server_log(folder, time.time() - 60)
            self.assertNotIn("abc123", text)
            self.assertNotIn("hunter2", text)
            self.assertIn("ServerAdminPassword=••••", text)
            self.assertIn("Loading map", text)


class SlowLoadNote(unittest.TestCase):
    def test_a_slow_load_on_a_pc_with_little_memory_says_so(self):
        from sharever_connect.ark_hosting import SLOW_LOAD, slow_load_text

        gib = 2 ** 30
        small = slow_load_text(SimpleNamespace(total=8 * gib, available=int(1.5 * gib)))
        self.assertIn("This PC has 8 GB of memory and 1.5 GB free", small)
        self.assertEqual(slow_load_text(SimpleNamespace(total=32 * gib, available=20 * gib)), SLOW_LOAD)


class LoadingWatchdog(unittest.TestCase):
    """0.4.8: a laptop sat 42 minutes on "Loading the world" with ARK idle at ~2% CPU."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock

        from sharever_connect.ark_hosting import ArkHosting, Ports, Run
        from sharever_connect.ark_worlds import World

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.world = World("a" * 32, "TheIsland", "The Island", str(self.root / "install"))
        self.observed = []
        self.host = ArkHosting(self.root / "host.json", self.observed.append)
        self.host.worlds[self.world.key] = self.world
        self.run = Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0,
                       log=True, ready=False)
        self.host._write(run=self.run)
        self.process = Mock(pid=481)
        self.process.cpu_times.return_value = (10.0, 2.0)
        self.process.memory_info.return_value = SimpleNamespace(rss=200 * 2 ** 20)

    def test_no_progress_for_fifteen_minutes_is_stuck_but_any_progress_resets_it(self):
        from sharever_connect.ark_hosting import STALL_SECONDS

        self.assertFalse(self.host._stalled(self.run, self.world, self.process, now=0))
        self.assertFalse(self.host._stalled(self.run, self.world, self.process, now=STALL_SECONDS - 1))
        # ARK used a lot of CPU: that is progress, the clock starts again.
        self.process.cpu_times.return_value = (10.0 + STALL_SECONDS, 2.0)
        self.assertFalse(self.host._stalled(self.run, self.world, self.process, now=STALL_SECONDS))
        self.assertFalse(self.host._stalled(self.run, self.world, self.process, now=2 * STALL_SECONDS - 1))
        self.assertTrue(self.host._stalled(self.run, self.world, self.process, now=2 * STALL_SECONDS + 1))

    def test_memory_going_up_and_down_below_its_peak_is_not_progress(self):
        from sharever_connect.ark_hosting import STALL_SECONDS

        self.host._stalled(self.run, self.world, self.process, now=0)
        self.process.memory_info.return_value = SimpleNamespace(rss=1600 * 2 ** 20)
        self.assertFalse(self.host._stalled(self.run, self.world, self.process, now=60))   # a new peak
        self.process.memory_info.return_value = SimpleNamespace(rss=180 * 2 ** 20)
        self.assertFalse(self.host._stalled(self.run, self.world, self.process, now=120))
        self.process.memory_info.return_value = SimpleNamespace(rss=1500 * 2 ** 20)
        self.assertTrue(self.host._stalled(self.run, self.world, self.process, now=60 + STALL_SECONDS))

    def test_a_stuck_load_is_ended_with_its_reason_and_the_save_untouched(self):
        from sharever_connect.ark_hosting import STALLED, Phase

        self.host._stop_loading(self.world, self.run, self.process, STALLED)
        self.process.kill.assert_called_once_with()
        self.assertIsNone(self.host.run)
        self.assertEqual(self.host.last, STALLED)
        self.assertIs(self.observed[-1].phase, Phase.CRASHED)
        self.assertIn("last save is exactly as it was", STALLED)

    def test_stop_starting_ends_only_a_world_that_never_loaded(self):
        from unittest.mock import patch

        from sharever_connect.ark_hosting import LOAD_STOPPED
        from sharever_connect.preparation_io import PrepareError

        with patch.object(self.host, "_process", return_value=self.process):
            self.host.stop_loading()
        self.process.kill.assert_called_once_with()
        self.assertEqual(self.host.last, LOAD_STOPPED)
        for ready in (True, None):        # loaded, or started by an older Connect: Save and stop instead
            self.host._write(run=__import__("dataclasses").replace(self.run, ready=ready))
            with self.assertRaises(PrepareError):
                self.host.stop_loading()

    def test_loading_is_reported_until_the_world_first_answers(self):
        from sharever_connect.ark_hosting import Phase

        self.host._emit(Phase.RUNNING, True)
        self.assertTrue(self.observed[-1].loading)
        self.host._emit(Phase.READY, True)
        self.assertFalse(self.observed[-1].loading)


class StopStartingCommand(unittest.TestCase):
    def test_a_start_stopped_by_the_player_fails_cleanly_and_ends_the_loading_server(self):
        from unittest.mock import MagicMock, patch

        from sharever_connect.command_execution import USER_STOPPED, Execution, Lease

        host = MagicMock()
        execution = Execution(host, self.enterContext(__import__('tempfile').TemporaryDirectory()))
        lease = Lease()
        lease.renew(float("inf"))
        lease.stop_by_user()
        claim = SimpleNamespace(kind="world.start")
        with patch("sharever_connect.command_execution.check_cancel"), \
                patch.object(execution, "_perform", side_effect=__import__(
                    "sharever_connect.preparation_io", fromlist=["PrepareCancelled"]).PrepareCancelled("stop")):
            outcome = execution.perform(claim, None, lease)
        self.assertEqual((outcome.state, outcome.detail), ("failed", USER_STOPPED))
        host.stop_loading.assert_called_once_with()

    def test_stop_starting_reaches_the_web_start_or_else_the_loading_server(self):
        from unittest.mock import MagicMock

        from sharever_connect.hosting_panel import HostingJobs

        jobs = MagicMock()
        jobs.start_stopper = MagicMock(return_value=True)
        self.assertTrue(HostingJobs.stop_starting(jobs))
        jobs.submit.assert_not_called()
        jobs.start_stopper.return_value = False
        HostingJobs.stop_starting(jobs)
        jobs.submit.assert_called_once_with(jobs.engine.stop_loading, action=True)


class StopOnTheStartCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_the_start_card_offers_stop_starting_at_every_step_but_not_on_a_failure(self):
        from unittest.mock import MagicMock

        from sharever_connect.views.start_steps import FILES, SERVER, StartSteps, can_stop_start

        steps = StartSteps()
        stop = MagicMock()
        for step in (FILES, SERVER):
            steps.set("Starting TEST2", (step, "", None, None))
            steps.set_stop(stop)
            self.assertFalse(steps.stop.isHidden())
        steps.stop.click()
        stop.assert_called_once_with()
        steps.fail("Starting TEST2 didn’t finish", SERVER, "Stuck", retry=lambda: None, details=None)
        self.assertTrue(steps.stop.isHidden())
        self.assertTrue(can_stop_start(SimpleNamespace(web_kind="world.prepare", evidence=None)))
        self.assertTrue(can_stop_start(SimpleNamespace(web_kind=None, evidence=SimpleNamespace(loading=True))))
        self.assertFalse(can_stop_start(SimpleNamespace(web_kind=None, evidence=SimpleNamespace(loading=False))))


class StuckStartSurvivesAnUpdate(unittest.TestCase):
    def test_a_pre_048_server_that_never_answers_becomes_a_loading_start(self):
        import tempfile
        from pathlib import Path

        from sharever_connect.ark_hosting import STALL_SECONDS, ArkHosting, Ports, Run

        host = ArkHosting(Path(self.enterContext(tempfile.TemporaryDirectory())) / "host.json", lambda e: None)
        run = Run("a" * 32, "b" * 32, Ports(29500, 29502, 29503), 1.0, "k")
        self.assertIsNone(run.ready)
        self.assertEqual(host._silent_since(run, now=100), 0)
        self.assertEqual(host._silent_since(run, now=100 + STALL_SECONDS), STALL_SECONDS)

    def test_the_watchdog_names_a_window_ark_left_open(self):
        from sharever_connect.ark_hosting import STALLED, stalled_text

        self.assertEqual(stalled_text([]), STALLED)
        self.assertIn("“Fatal error!”", stalled_text(["Fatal error!"]))


class NoEfficiencyMode(unittest.TestCase):
    """A server without a window may be run in Windows' efficiency mode on a laptop: opt it out."""

    def test_the_server_is_opted_out_of_throttling_and_never_runs_below_normal(self):
        import psutil

        from sharever_connect.ark_process import (THROTTLE_EXECUTION_SPEED, THROTTLE_IGNORE_TIMER_RESOLUTION,
                                                  unthrottle)

        calls = []

        class Process:
            level = getattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS", 16384)

            def nice(self, value=None):
                if value is None:
                    return self.level
                self.level = value

        process = Process()
        result = unthrottle(481, set_information=lambda *args: calls.append(args) or True, priority=process)
        self.assertEqual(result, (True, True))
        self.assertEqual(calls, [(481, THROTTLE_EXECUTION_SPEED | THROTTLE_IGNORE_TIMER_RESOLUTION, 0)])
        self.assertEqual(process.level, psutil.NORMAL_PRIORITY_CLASS)

    def test_the_real_call_works_on_this_windows(self):
        import os
        import subprocess
        import sys

        if os.name != "nt":
            self.skipTest("Windows only")
        from sharever_connect.ark_process import unthrottle

        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.assertEqual(unthrottle(child.pid), (True, True))
        finally:
            child.kill()
            child.wait()


class AttentionClearsItself(unittest.TestCase):
    """0.4.8: after ARK was ended in Task Manager, "Needs attention" stayed on Hosting for good."""

    @staticmethod
    def restored(path, publish=lambda evidence: None):
        from sharever_connect.ark_hosting import ArkHosting
        host = ArkHosting(path, publish)
        host.restore()
        return host

    def test_a_note_about_a_gone_server_does_not_outlive_a_restart_and_can_be_dismissed(self):
        import tempfile
        from pathlib import Path

        from sharever_connect.ark_hosting import CLOSED_UNEXPECTEDLY, LOAD_STOPPED, ArkHosting, passing_note  # noqa: F401

        self.assertTrue(passing_note(CLOSED_UNEXPECTEDLY))
        self.assertTrue(passing_note(LOAD_STOPPED))
        self.assertFalse(passing_note("Windows Firewall settings for this world changed, so Connect stopped it."))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        host = ArkHosting(root / "host.json", lambda evidence: None)
        host._write(run=None, last=CLOSED_UNEXPECTEDLY)
        again = self.restored(root / "host.json")
        self.assertEqual(again.last, "")
        host._write(run=None, last="Windows Firewall settings for this world changed. Check your firewall.")
        observed = []
        kept = self.restored(root / "host.json", observed.append)
        self.assertTrue(kept.last)                  # something to check stays until it is dismissed
        kept.dismiss_note()
        self.assertEqual(kept.last, "")
        self.assertIs(observed[-1].phase, Phase.STOPPED)
        self.assertEqual(self.restored(root / "host.json").last, "")


class HiddenOrShownWindow(unittest.TestCase):
    """0.4.8: ARK loaded on the laptop when started from a console by hand; hidden stays the default."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from sharever_connect.ark_hosting import ArkHosting, Ports, Run
        from sharever_connect.ark_worlds import World

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.world = World("a" * 32, "TheIsland", "The Island", str(self.root / "install"))
        self.host = ArkHosting(self.root / "host.json", lambda evidence: None)
        self.host.worlds[self.world.key] = self.world
        self.run = Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 100.0,
                       log=True, ready=False)
        self.host._write(run=self.run)

    def test_the_launch_log_keeps_only_known_switches(self):
        from sharever_connect.ark_hosting import launch_report
        report = launch_report(["TheIsland?listen?SessionName=Secret?ServerAdminPassword=hunter2", "-server", "-log",
                                "-ForceAllowCaveFlyers", "-abslog=C:/Users/name/x.log", "-silent"], True, True)
        self.assertEqual(report, {"switches": ["-server", "-log", "-ForceAllowCaveFlyers", "-silent"],
                                  "battleye": True, "window": "hidden", "unthrottled": True,
                                  "priority_normal": True})
        self.assertEqual(launch_report(["-NoBattlEye"], False, True, shown=True)["window"], "shown")
        self.assertFalse(launch_report(["-NoBattlEye"], False, True)["battleye"])

    def test_a_quiet_hidden_start_is_offered_a_shown_window_once_three_minutes_pass(self):
        from sharever_connect.ark_hosting import QUIET_START
        self.assertFalse(self.host.quiet_start(now=50.0))                 # not watched yet
        self.host._stall = {"nonce": self.run.nonce, "since": 10.0, "cpu": 1.0, "memory": 1, "log": 0}
        self.assertFalse(self.host.quiet_start(now=10.0 + QUIET_START - 1))
        self.assertTrue(self.host.quiet_start(now=10.0 + QUIET_START + 1))
        self.host._stall = {"nonce": "c" * 32, "since": 10.0, "cpu": 1.0, "memory": 1, "log": 0}
        self.assertFalse(self.host.quiet_start(now=10.0 + QUIET_START + 1))   # another run's watch

    def test_new_runs_start_as_by_hand_and_old_runs_keep_their_command_line(self):
        from dataclasses import replace
        args = replace(self.run, console=True).arguments(self.world, "pw")
        self.assertIn("-log", args)
        self.assertNotIn("-nowrite", args)
        self.assertNotIn("-silent", args)
        old = self.run.arguments(self.world, "pw")
        self.assertEqual(old[-2:], ["-silent", "-nowrite"])

    def test_a_pc_set_to_show_the_window_is_never_offered_it_and_its_window_is_never_hidden(self):
        from sharever_connect.ark_hosting import QUIET_START
        self.host.window_shown = lambda: True
        self.assertTrue(self.host._shown(self.run))
        self.assertFalse(self.host.quiet_start(now=1.0 + QUIET_START + 1))
        self.host.window_shown = lambda: 1 / 0               # unreadable preferences: hidden
        self.host._window = (None, False)
        self.assertFalse(self.host._shown(self.run))

    def test_preferences_keep_the_choice(self):
        import tempfile
        from pathlib import Path

        from sharever_connect.local import Preferences, PreferencesStore
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = PreferencesStore(folder / "preferences.json")
        self.assertFalse(store.load().server_window)
        store.save(Preferences(server_window=True))
        self.assertTrue(store.load().server_window)
