"""Every way a world stops normally ends with the save marked "pre-stop", so finalSave goes out (contract 2.12/2.13).

All normal stops go through one engine path, ArkHosting.save(stop=True) -> _exit, which keeps the "pre-stop" copy:
Save and stop on the world page, the idle auto-stop (also with "then shut down this PC"), the tray, a stop command
from the website or another PC. Quitting Connect and installing an update never stop a running world (they refuse,
or leave it running). A handover only packs a world that is already stopped. ARK closing by itself after a save at
the end (exit 0) and a stop whose close wasn't clean after a confirmed save count too. Windows ending the session
(or a crash) gives no confirmed save, so no finalSave: friends get the choice, as the server rules say.
"""

import contextlib
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sharever_connect import world_saves
from sharever_connect.ark_hosting import ArkHosting, Phase, Ports, Run
from sharever_connect.ark_worlds import World, save_stamp
from sharever_connect.replication import ReplicaSender
from tests.test_crew_hosting import run_now
from tests.test_handover import KEY, WORLD_ID, write_saves


def exits_with(code):
    @contextlib.contextmanager
    def watch(process):
        yield lambda seconds: code
    return watch


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class EngineStopTests(unittest.TestCase):
    """ArkHosting itself: which stops keep the "pre-stop" copy."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "here"), has_verified_save=True,
                           studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(self.world, b"first")
        world_saves.take(self.world, "autosave")
        self.observed = []
        self.host = ArkHosting(self.root / "host.json", self.observed.append)
        self.host.worlds[KEY] = self.world
        self.run = Run(KEY, "b" * 32, Ports(29500, 29502, 29503), time.time() - 600, "protected", 481, 123.0)
        self.host._write(run=self.run)

    def newest(self):
        return world_saves.snapshots(self.world)[-1]

    def stop(self, code):
        write_saves(self.world, b"confirmed")                  # SaveWorld, confirmed by _save
        confirmed = save_stamp(self.world)
        with (patch.object(self.host, "_process", return_value=Mock(pid=481)),
              patch.object(self.host, "_command"),
              patch("sharever_connect.ark_hosting.watch_exit", exits_with(code))):
            self.host._exit(self.run, self.world, confirmed)

    def test_save_and_stop_keeps_the_pre_stop_copy(self):
        # The world page's Save and stop, the idle auto-stop, the tray and a website stop all end here.
        self.stop(0)
        self.assertEqual(self.host.evidence.phase, Phase.STOPPED)
        self.assertEqual(self.newest().reason, "pre-stop")

    def test_a_stop_whose_close_was_not_clean_still_keeps_the_confirmed_save_as_final(self):
        self.stop(1)
        self.assertEqual(self.host.evidence.phase, Phase.CRASHED)
        self.assertEqual(self.newest().reason, "pre-stop")

    def test_files_copied_already_become_the_pre_stop_copy(self):
        write_saves(self.world, b"confirmed")
        world_saves.take(self.world, "autosave")               # the same files, copied as an automatic save
        before = self.newest().seq
        confirmed = save_stamp(self.world)
        with (patch.object(self.host, "_process", return_value=Mock(pid=481)),
              patch.object(self.host, "_command"),
              patch("sharever_connect.ark_hosting.watch_exit", exits_with(0))):
            self.host._exit(self.run, self.world, confirmed)
        self.assertEqual((self.newest().seq, self.newest().reason), (before, "pre-stop"))

    def ark_closes_by_itself(self, code, saved):
        if saved:
            write_saves(self.world, b"saved at exit")           # DoExit: ARK saves, then closes
        self.host.child = Mock(poll=Mock(return_value=code))
        with patch.object(self.host, "_process", return_value=None):
            self.host.observe()

    def test_ark_closing_by_itself_after_a_save_at_the_end_is_a_clean_stop(self):
        self.ark_closes_by_itself(0, saved=True)
        self.assertEqual(self.host.evidence.phase, Phase.STOPPED)
        self.assertEqual(self.newest().reason, "pre-stop")
        self.assertIsNone(self.host.run)

    def test_ark_closing_by_itself_with_no_save_at_the_end_is_not(self):
        self.ark_closes_by_itself(0, saved=False)              # files are the last automatic copy
        self.assertEqual(self.host.evidence.phase, Phase.CRASHED)
        self.assertEqual(self.newest().reason, "autosave")

    def test_ark_crashing_is_not(self):
        self.ark_closes_by_itself(3, saved=True)
        self.assertEqual(self.host.evidence.phase, Phase.CRASHED)
        self.assertEqual(self.newest().reason, "autosave")

    def test_a_handover_packs_the_stopped_world_and_its_final_save_stays_final(self):
        self.stop(0)
        final = self.newest()
        package = self.host.export_handover(KEY, self.root / "out", world_id=WORLD_ID, host_epoch=4)
        self.assertEqual(package.seq, final.seq)
        self.assertEqual((self.newest().seq, self.newest().reason), (final.seq, "pre-stop"))

    def test_a_handover_never_packs_a_running_world(self):
        from sharever_connect.preparation_io import PrepareError
        with self.assertRaisesRegex(PrepareError, "Save and stop"):
            self.host.export_handover(KEY, self.root / "out", world_id=WORLD_ID, host_epoch=4)


class StopCallerTests(unittest.TestCase):
    """Each normal stop asks the engine for the one Save and stop (save(stop=True))."""

    def ctx(self):
        hosting = SimpleNamespace(save=Mock(return_value=True), busy=False,
                                  completed=SimpleNamespace(connect=lambda slot: None))
        return SimpleNamespace(hosting=hosting, notifier=None,
                               view=SimpleNamespace(can_control=lambda: True, world_title=lambda: "Crew Island"))

    def test_world_page_save_and_stop(self):
        from sharever_connect.views.common import save_and_stop
        ctx = self.ctx()
        self.assertTrue(save_and_stop(ctx))
        ctx.hosting.save.assert_called_once_with(stop=True)

    def test_idle_auto_stop(self):
        from sharever_connect.views.idle import AutoStop
        ctx = self.ctx()
        tracker = SimpleNamespace(changed=SimpleNamespace(connect=lambda slot: None), idle_seconds=lambda: 10 ** 6)
        ui = SimpleNamespace(auto_stop=True, auto_stop_minutes=30)
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        self.stopper = stopper = AutoStop(ctx, ui, tracker)
        stopper.timer.stop()
        stopper.check()
        ctx.hosting.save.assert_called_once_with(stop=True)

    def test_tray_stop(self):
        from sharever_connect.window import MainWindow
        ctx = self.ctx()
        window = SimpleNamespace(hosting=ctx.hosting, ctx=ctx, restore_window=lambda: None)
        with patch("sharever_connect.window.confirm", return_value=True):
            MainWindow.tray_stop(window)
        ctx.hosting.save.assert_called_once_with(stop=True)

    def test_a_stop_command_from_the_website_or_another_pc(self):
        from sharever_connect.command_execution import Execution
        host = SimpleNamespace(save=Mock())
        Execution._save(SimpleNamespace(host=host), SimpleNamespace(), stop=True)
        self.assertEqual(host.save.call_args.kwargs["stop"], True)

    def window(self, activity):
        from sharever_connect.window import HostActivity
        return SimpleNamespace(preparation=None, activity=lambda: getattr(HostActivity, activity),
                               restore_window=lambda: None, open_view=lambda *a, **k: None, finish_exit=Mock(),
                               hosting=SimpleNamespace(busy=False), ctx=SimpleNamespace(transfers=None, crew=None))

    def test_quitting_connect_never_stops_a_running_world(self):
        from sharever_connect.window import MainWindow
        window = self.window("ACTIVE")
        with patch("sharever_connect.window.Dialog") as dialog:
            MainWindow.request_exit(window)
        window.finish_exit.assert_not_called()                # it stays running; nothing to finalise
        self.assertIn("Stop it first", dialog.call_args.args[2])

    def test_an_update_never_stops_a_running_world(self):
        from sharever_connect.window import MainWindow
        self.assertEqual(MainWindow.update_blocked(self.window("ACTIVE")),
                         "Save and stop your world first. Connect closes while it updates.")


def evidence(running, phase):
    return SimpleNamespace(process_running=running, phase=SimpleNamespace(name=phase))


class Offers:
    def offer_file(self, world_id, path):
        from sharever_connect import world_handoff
        package = world_handoff.read_package(Path(path))
        return {"sha256": package.sha256, "size": package.size}

    def open_world(self, world_id):
        return True


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class SentAfterEachStopTests(unittest.TestCase):
    """The sender: finalSave for a pre-stop save also when the stop ended CRASHED, never without one."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "here"), has_verified_save=True,
                           studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(self.world, b"first")
        world_saves.take(self.world, "autosave")
        self.engine = SimpleNamespace(run=SimpleNamespace(world=KEY), worlds={KEY: self.world},
                                      _epoch_retired=lambda world_id, epoch: False, web_deleted=lambda world: False)
        self.clock = [0.0]
        self.sender = ReplicaSender(self.engine, Offers(), self.root / "sent", run_now, now=lambda: self.clock[0])
        self.sender.recovered = True
        self.sender.tick(evidence(True, "PLAYING"))

    def ended(self, reason, phase):
        write_saves(self.world, b"last")
        world_saves.take(self.world, reason)
        self.engine.run = None
        for _ in range(2):
            self.clock[0] += 5
            self.sender.tick(evidence(False, phase))

    def test_a_confirmed_save_with_an_unclean_close_is_sent_as_final_at_once(self):
        self.ended("pre-stop", "CRASHED")
        self.assertFalse(self.sender.final_pending(WORLD_ID))
        self.assertTrue(self.sender.final_ready(WORLD_ID, 4))

    def test_ark_closing_by_itself_after_a_save_is_sent_as_final(self):
        self.ended("pre-stop", "STOPPED")
        self.assertTrue(self.sender.final_ready(WORLD_ID, 4))

    def test_windows_ending_the_session_or_a_crash_sends_the_newest_save_but_not_as_final(self):
        # No confirmed save at the end: "stopped" goes out with the newest save (not "stopping" until a restart),
        # and no finalSave, so friends get the choice the server rules give.
        self.ended("autosave", "CRASHED")
        self.assertFalse(self.sender.final_pending(WORLD_ID))
        self.assertEqual(self.sender.packed[WORLD_ID][1], world_saves.snapshots(self.world)[-1].seq)
        self.assertFalse(self.sender.final_ready(WORLD_ID, 4))


# "Then shut down this PC" waits for the final save --------------------------------------------------------------

from tests import test_network as _network  # noqa: E402


class ShutdownWaitsForTheFinalSaveTests(unittest.TestCase):
    """HostingJobs after a clean idle auto-stop, with "Then shut down this PC" on (fake Windows countdown)."""

    setUp = _network.ShutdownAfterAutoStopTests.setUp
    stop = _network.ShutdownAfterAutoStopTests.stop
    make = _network.ShutdownAfterAutoStopTests.make
    quiet = staticmethod(_network.ShutdownAfterAutoStopTests.quiet)

    def gate(self, waits=True):
        self.asked, self.later = [], []
        self.jobs.final_save_gate = lambda world, done: self.asked.append((world, done)) or waits
        self.jobs._later = lambda seconds, callback: self.later.append((seconds, callback))
        self.jobs.shutdown_waiting.connect(lambda text: self.events.append(("waiting", text)))

    def test_the_countdown_starts_only_once_the_final_save_went_out(self):
        self.gate()
        self.stop()
        self.assertEqual(self.events, [("waiting", "Sending the last save to Sharever…")])
        self.assertEqual((self.calls, self.asked[0][0]), ([], _network.WORLD_KEY))
        self.asked[0][1](True)                                 # packed, and the finalSave heartbeat answered
        self.assertEqual(self.events[-1], ("pending", 60))
        self.later[0][1]()                                     # the cap later changes nothing
        self.assertEqual([seconds for seconds, _ in self.later], [600, 60])
        self.later[1][1]()
        self.assertEqual(self.calls, [["/s", "/t", "0"]])

    def test_no_wait_and_no_window_over_a_full_screen_program(self):
        self.gate()
        self.covered = True
        self.stop()
        self.assertEqual((self.events, self.calls, self.asked), ([], [], []))
        self.assertEqual(len(self.skipped), 1)

    def test_it_still_shuts_down_at_the_ten_minute_cap(self):
        from sharever_connect.hosting_panel import FINAL_SAVE_CAP
        self.gate()
        self.stop()
        self.assertEqual(self.later[0][0], FINAL_SAVE_CAP)
        self.assertEqual(FINAL_SAVE_CAP, 10 * 60)
        self.later[0][1]()
        self.assertEqual(self.events[-1], ("pending", 60))
        self.asked[0][1](True)                                 # a late answer starts nothing twice
        self.assertEqual([seconds for seconds, _ in self.later], [600, 60])

    def test_an_error_shuts_down_anyway(self):
        self.gate()
        self.stop()
        self.asked[0][1](False)
        self.assertEqual(self.events[-1], ("pending", 60))

    def test_cancel_during_the_wait_cancels_the_shutdown(self):
        self.gate()
        self.stop()
        self.assertTrue(self.jobs.cancel_shutdown())
        self.assertEqual(self.events[-1], "cancelled")
        self.asked[0][1](True)
        self.later[0][1]()
        self.assertEqual(self.calls, [])
        self.assertFalse(self.jobs.schedule_shutdown(60))      # not again for that stop

    def test_with_no_world_to_finalise_the_countdown_starts_at_once(self):
        self.gate(waits=False)
        self.stop()
        self.assertEqual(self.events, [("pending", 60)])
        self.assertEqual([seconds for seconds, _ in self.later], [60])   # no cap: only the countdown's end


class FinalSaveGateTests(unittest.TestCase):
    """CommandJobs.wait_final_save: packed -> one heartbeat with finalSave -> done(True)."""

    from tests import test_final_review_048 as _review
    jobs = _review.F1F2HeartbeatTests.jobs

    def gate(self):
        jobs = self.jobs()
        state = {"pending": True}
        jobs.replication.final_pending = lambda world_id: state["pending"]
        jobs.replication.final_ready = lambda world_id, epoch: not state["pending"] and epoch == 2
        beats = []
        jobs.worker.device.heartbeat_then = lambda callback: beats.append(callback) or True
        answers = []
        self.assertTrue(jobs.wait_final_save(KEY, answers.append))
        return jobs, state, beats, answers

    def test_it_waits_for_the_pack_then_for_the_heartbeat_with_final_save(self):
        jobs, state, beats, answers = self.gate()
        jobs._check_final_waits()
        self.assertEqual((beats, answers), ([], []))           # still packing: no heartbeat yet
        state["pending"] = False
        jobs._check_final_waits()
        jobs._check_final_waits()
        self.assertEqual((len(beats), answers), (1, []))       # one heartbeat, its answer awaited
        beats[0](True)
        self.assertEqual(answers, [True])
        self.assertEqual(jobs._final_waits, [])

    def test_a_failed_heartbeat_answers_false(self):
        jobs, state, beats, answers = self.gate()
        state["pending"] = False
        jobs._check_final_waits()
        beats[0](False)
        self.assertEqual(answers, [False])

    def test_nothing_final_to_send_answers_at_once(self):
        jobs, state, beats, answers = self.gate()
        jobs.replication.final_pending = lambda world_id: False
        jobs.replication.final_ready = lambda world_id, epoch: False
        jobs._check_final_waits()
        self.assertEqual((beats, answers), ([], [False]))

    def test_a_world_that_is_not_hosted_here_or_an_older_site_waits_for_nothing(self):
        jobs = self.jobs(minor=11)
        self.assertFalse(jobs.wait_final_save(KEY, lambda ok: None))
        jobs = self.jobs()
        self.assertFalse(jobs.wait_final_save("b" * 32, lambda ok: None))


class ShutdownLineTests(unittest.TestCase):
    """The countdown window shows the wait in the heading's place, with Cancel shutdown."""

    def test_waiting_then_the_countdown(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.views.shutdown import ShutdownAdapter, ShutdownUi
        from tests.test_shutdown_ui import Engine
        QApplication.instance() or QApplication([])

        class Waiting(Engine):
            from PySide6.QtCore import Signal
            shutdown_waiting = Signal(str)

        engine = Waiting()
        ui = ShutdownUi(None, ShutdownAdapter(engine))
        self.addCleanup(lambda: ui.countdown and ui.countdown.close_quietly())
        engine.shutdown_waiting.emit("Sending the last save to Sharever…")
        countdown = ui.countdown
        self.assertEqual(countdown.heading.text(), "Sending the last save to Sharever…")
        self.assertFalse(countdown.timer.isActive())          # no countdown yet
        self.assertEqual(countdown.confirm_button.text(), "Cancel shutdown")
        engine.shutdown_pending.emit(60)
        self.assertIs(ui.countdown, countdown)
        self.assertEqual(countdown.heading.text(), "Shutting down in 60 s")
        self.assertTrue(countdown.timer.isActive())
        countdown.confirm_button.click()
        self.assertEqual(engine.cancels, 1)


if __name__ == "__main__":
    unittest.main()
