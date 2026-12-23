"""Windows ending the session (shutdown, restart, sign out) saves the running world first.

Synthetic WM_QUERYENDSESSION / WM_ENDSESSION messages go through the native event filter with a fake Windows API
and a fake hosting engine (or a real HostingJobs with ARK faked, for the "pre-stop" copy). No real shutdown, no ARK.
"""

import contextlib
import ctypes
import os
import shutil
import tempfile
import time
import unittest
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from sharever_connect import session_end
from sharever_connect.session_end import (SAVE_REASON, SHUTDOWN_LEVEL, WM_ENDSESSION, WM_QUERYENDSESSION,
                                          SessionEndSaver)


def app():
    return QApplication.instance() or QApplication([])


class FakeApi:
    def __init__(self, block_ok=True):
        self.calls = []
        self.block_ok = block_ok

    def block(self, hwnd, reason):
        self.calls.append(("block", hwnd, reason))
        return self.block_ok

    def unblock(self, hwnd):
        self.calls.append(("unblock", hwnd))
        return True

    def shutdown_order(self, level, flags):
        self.calls.append(("order", level, flags))
        return True


class FakeHosting(QObject):
    """HostingJobs' names the saver uses. ``finish``: how the Save and stop ends ("ok", "error", None = never)."""

    completed = Signal(object, str, bool)

    def __init__(self, running=True, finish="ok", delay_ms=20):
        super().__init__()
        self.evidence = SimpleNamespace(process_running=running, world="a" * 32)
        self.engine = SimpleNamespace(run=object() if running else None)
        self.busy = False
        self.idle_stop = None
        self.final_save_gate = None
        self.finish = finish
        self.delay_ms = delay_ms
        self.saves = []

    def save(self, *, stop=False):
        self.saves.append(stop)
        self.busy = True
        self.idle_stop = "a" * 32       # as HostingJobs.save does for an idle world
        if self.finish is not None:
            QTimer.singleShot(self.delay_ms, self.done)
        return True

    def done(self):
        self.busy = False
        error = "" if self.finish == "ok" else "Couldn’t save and stop."
        if not error:
            self.evidence.process_running = False
            self.engine.run = None
        self.completed.emit((), error, True)


def message(kind, wparam=0, lparam=0):
    msg = wintypes.MSG()
    msg.message, msg.wParam, msg.lParam = kind, wparam, lparam
    return msg


class SessionEndTests(unittest.TestCase):
    def setUp(self):
        app()
        self.api = FakeApi()

    def saver(self, hosting, cap=None):
        return SessionEndSaver(hosting, lambda: 4242, self.api, cap=cap)

    def send(self, saver, kind, wparam=0, lparam=0):
        msg = message(kind, wparam, lparam)
        handled, result = saver.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg))
        self.assertEqual((handled, result), (False, 0))   # never handled, never cancels the shutdown
        return handled

    def shutdown(self, saver):
        self.send(saver, WM_QUERYENDSESSION)
        self.send(saver, WM_ENDSESSION, 1)

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_no_world_no_block_reason_and_nothing_saved(self):
        hosting = FakeHosting(running=False)
        saver = self.saver(hosting)
        with self.assertNoLogs("sharever_connect.session_end", "INFO"):
            self.shutdown(saver)
        self.assertEqual((self.api.calls, hosting.saves), ([], []))

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_a_running_world_is_saved_and_stopped_before_windows_goes_on(self):
        hosting = FakeHosting()
        saver = self.saver(hosting)
        with self.assertLogs("sharever_connect.session_end", "INFO") as logs:
            self.send(saver, WM_QUERYENDSESSION)
            self.assertEqual(self.api.calls, [("block", 4242, SAVE_REASON)])
            self.assertEqual(hosting.saves, [])            # nothing waits at the question
            self.send(saver, WM_ENDSESSION, 1)
        self.assertEqual(hosting.saves, [True])              # the one Save and stop
        self.assertIsNone(hosting.idle_stop)                 # no "Then shut down this PC" countdown of its own
        self.assertEqual(self.api.calls[-1], ("unblock", 4242))
        self.assertEqual(saver.outcome, "saved")
        self.assertIn("requested (shutdown or restart)", logs.output[0])
        self.assertRegex(logs.output[-1], r"session end: saved after \d+\.\d s")
        self.send(saver, WM_ENDSESSION, 1)                    # the same message for another window: nothing
        self.assertEqual((hosting.saves, len(self.api.calls)), ([True], 2))

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_the_final_save_goes_out_within_the_cap(self):
        hosting = FakeHosting()
        asked = []

        def gate(world, done):
            asked.append(world)
            QTimer.singleShot(10, lambda: done(True))
            return True

        hosting.final_save_gate = gate
        saver = self.saver(hosting)
        self.shutdown(saver)
        self.assertEqual((asked, saver.outcome), (["a" * 32], "saved"))

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_a_save_that_never_finishes_returns_at_the_cap(self):
        hosting = FakeHosting(finish=None)
        saver = self.saver(hosting, cap=0.2)
        started = time.monotonic()
        with self.assertLogs("sharever_connect.session_end", "INFO") as logs:
            self.shutdown(saver)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(saver.outcome, "timed out")
        self.assertEqual(self.api.calls[-1], ("unblock", 4242))
        self.assertIn("timed out after", logs.output[-1])

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_the_default_cap_is_one_minute(self):
        self.assertEqual(session_end.SHUTDOWN_SAVE_CAP, 60)
        hosting = FakeHosting(finish=None)
        with patch.object(session_end, "SHUTDOWN_SAVE_CAP", 0.1):
            self.shutdown(self.saver(hosting))
        self.assertEqual(self.api.calls[-1], ("unblock", 4242))

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_a_failed_save_is_logged_and_windows_goes_on(self):
        hosting = FakeHosting(finish="error")
        saver = self.saver(hosting)
        with self.assertLogs("sharever_connect.session_end", "INFO") as logs:
            self.shutdown(saver)
        self.assertEqual(saver.outcome, "failed")
        self.assertEqual(self.api.calls[-1], ("unblock", 4242))
        self.assertIn("failed after", logs.output[-1])

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_a_stop_under_way_finishes_first(self):
        hosting = FakeHosting()
        hosting.busy = True                                   # the player's own Save and stop is running
        QTimer.singleShot(20, hosting.done)
        saver = self.saver(hosting)
        self.shutdown(saver)
        self.assertEqual((hosting.saves, saver.outcome), ([], "saved"))

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_a_cancelled_shutdown_removes_the_reason_and_saves_nothing(self):
        hosting = FakeHosting()
        saver = self.saver(hosting)
        self.send(saver, WM_QUERYENDSESSION)
        self.send(saver, WM_ENDSESSION, 0)
        self.assertEqual(self.api.calls, [("block", 4242, SAVE_REASON), ("unblock", 4242)])
        self.assertEqual(hosting.saves, [])
        self.send(saver, WM_QUERYENDSESSION)                  # a later shutdown is handled again
        self.assertEqual(self.api.calls[-1], ("block", 4242, SAVE_REASON))

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_a_second_question_does_not_stack_reasons(self):
        saver = self.saver(FakeHosting())
        for _ in range(3):                                    # once per top-level window
            self.send(saver, WM_QUERYENDSESSION)
        self.assertEqual(self.api.calls, [("block", 4242, SAVE_REASON)])

    def test_off_windows_nothing_happens(self):
        hosting = FakeHosting()
        saver = self.saver(hosting)
        with patch.object(session_end.sys, "platform", "linux"):
            self.shutdown(saver)
            self.assertIsNone(session_end.install(app(), Mock(), hosting, self.api))
            self.assertFalse(session_end.ask_first(self.api))
        self.assertEqual((self.api.calls, hosting.saves), ([], []))

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_install_asks_to_be_told_first_without_noretry(self):
        window = Mock(winId=Mock(return_value=77))
        application = Mock()
        saver = session_end.install(application, window, FakeHosting(), self.api)
        self.assertEqual(self.api.calls, [("order", SHUTDOWN_LEVEL, 0)])
        self.assertEqual(SHUTDOWN_LEVEL, 0x3FF)
        application.installNativeEventFilter.assert_called_once_with(saver)
        self.assertEqual(saver.hwnd(), 77)

    @unittest.skipUnless(os.name == "nt", "Windows messages")
    def test_other_native_events_pass_through(self):
        saver = self.saver(FakeHosting())
        self.assertEqual(saver.nativeEventFilter(b"xcb_generic_event_t", 0), (False, 0))
        msg = message(0x0010)                                 # WM_CLOSE
        self.assertEqual(saver.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)), (False, 0))
        self.assertEqual(self.api.calls, [])


def exits_with(code):
    @contextlib.contextmanager
    def watch(process):
        yield lambda seconds: code
    return watch


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class RealSaveAndStopTests(unittest.TestCase):
    """HostingJobs and ArkHosting for real (ARK faked): the shutdown save keeps the "pre-stop" copy, so the
    replica sender marks it finalSave for the crew like any Save and stop."""

    def test_the_shutdown_save_keeps_the_pre_stop_copy(self):
        from sharever_connect import world_saves
        from sharever_connect.ark_hosting import Ports, Run
        from sharever_connect.ark_worlds import World, save_stamp
        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.local import Paths
        from tests.test_handover import KEY, write_saves

        application = app()
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        paths = Paths(root / "connect")
        paths.create()
        jobs = HostingJobs(paths, SimpleNamespace(), application)
        self.addCleanup(jobs.deleteLater)
        self.addCleanup(jobs.close)
        host = jobs.engine
        host.restore = host.observe = lambda: None
        world = World(KEY, "TheIsland", "Crew Island", str(root / "here"), has_verified_save=True,
                      studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(world, b"first")
        world_saves.take(world, "autosave")
        host.worlds[KEY] = world
        run = Run(KEY, "b" * 32, Ports(29500, 29502, 29503), time.time() - 600, "protected", 481, 123.0)
        host._write(run=run)
        jobs.evidence = SimpleNamespace(process_running=True, world=KEY)

        def saved(run, world, guard):
            write_saves(world, b"confirmed")                  # SaveWorld, confirmed
            return run, save_stamp(world)

        api = FakeApi()
        saver = SessionEndSaver(jobs, lambda: 9, api)
        with (patch.object(host, "_save", saved),
              patch.object(host, "_process", return_value=Mock(pid=481)),
              patch.object(host, "_command"),
              patch("sharever_connect.ark_hosting.watch_exit", exits_with(0))):
            for kind, wparam in ((WM_QUERYENDSESSION, 0), (WM_ENDSESSION, 1)):
                msg = message(kind, wparam)
                saver.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg))
        self.assertEqual(saver.outcome, "saved")
        self.assertEqual(world_saves.snapshots(world)[-1].reason, "pre-stop")
        self.assertIsNone(host.run)
        self.assertEqual(api.calls, [("block", 9, SAVE_REASON), ("unblock", 9)])
        self.assertFalse(jobs.busy)


if __name__ == "__main__":
    unittest.main()
