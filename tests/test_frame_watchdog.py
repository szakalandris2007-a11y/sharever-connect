"""Nothing holds the UI thread for more than 8 ms while something moves (20 Dec, the owner: jumping everywhere).

The frame watchdog (sharever_connect/frame_watchdog.py) sorts the UI thread's time into the motion's own frame
work and everything else; here it must see no stall while folds and page slides run with Connect's live
refreshes firing in the middle of them: a sharever.app answering in 100-500 ms, a slow disk, every timer of
the window fired, every model's change emitted. And the reads that used to run on the UI thread after every
poll (Recently deleted, saves found on this PC, server-file progress) now never land inside a motion."""

import gc
import os
import time

import shiboken6
import unittest
from unittest import mock

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from sharever_connect import frame_clock
from sharever_connect.frame_watchdog import FrameWatchdog
from sharever_connect.views import common as V
from tests import test_every_fold as every
from tests.test_fold_frames import wait


def run_motion(dog, start, during=(), longest=3.0):
    """Start a motion and let it run in a real event loop on the real clock (so the watchdog sees each event
    and each wait for the next); each of ``during`` runs as an event of its own, a little way in, the way a
    timer of a page or a reply from a thread arrives."""
    clock = frame_clock.clock()
    start()
    dog._mark = None   # the motion's own start (its pictures) is not a stall: it comes before the first frame
    loop = QEventLoop()
    began = time.perf_counter()

    def check():
        if (not clock.running and time.perf_counter() - began > 0.05) or time.perf_counter() - began > longest:
            loop.quit()

    poll = QTimer()
    poll.setInterval(5)
    poll.timeout.connect(check)
    poll.start()
    for index, work in enumerate(during):
        def named(work=work):
            dog.name(getattr(work, "label", None) or getattr(work, "__qualname__", "work"))
            work()
        QTimer.singleShot(40 + index, named)
    loop.exec()
    poll.stop()
    wait(120)


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class FrameWatchdogTests(every.EveryFoldTests):
    locals().update({n: None for n in dir(every.EveryFoldTests) if n.startswith("test_")})

    def watchdog(self):
        # A long test run leaves a big heap: what is already there moves out of the collector's way, so a
        # collection between two motions measures this app, not the run before it.
        import gc
        gc.collect()
        gc.freeze()
        self.addCleanup(gc.unfreeze)
        clock = frame_clock.clock()
        dog = FrameWatchdog(QApplication.instance(), lambda: bool(clock.running), sample=True,
                            frame_objects=[clock.timer])
        self.addCleanup(dog.close)
        return dog

    def test_it_sees_a_slow_timer_during_a_fold_and_not_while_nothing_moves(self):
        window = self.make_window((1360, 900))
        view = self.open_page(window, V.DIAGNOSTICS)
        while frame_clock.clock().running:   # the page's own entrance first
            QApplication.processEvents()
        wait(50)
        dog = self.watchdog()
        slow = QTimer(window)
        slow.setSingleShot(True)
        slow.timeout.connect(lambda: time.sleep(0.02))
        slow.start(0)
        wait(80)
        self.assertEqual(dog.stalls, [], "nothing moved")
        run_motion(dog, view.all_checks.header.clicked.emit, during=[lambda: time.sleep(0.02)])
        self.assertEqual(len(dog.stalls), 1, dog.stalls)
        self.assertGreater(dog.stalls[0].ms, 15)

    def live(self, window):
        """Everything that refreshes on its own, each the way it arrives in Connect: every running timer of
        the window fires, the hosting poll reports (its change through its own gate, its completion as the
        queued signal it is), friends and presence arrive, server-file progress comes in."""
        from types import SimpleNamespace
        work = []
        clock_timer = frame_clock.clock().timer
        def job(label, run):
            run.label = label
            work.append(run)

        for timer in window.findChildren(QTimer):
            if timer.isActive() and timer is not clock_timer and timer.interval() >= 100:
                parent = timer.parent()
                job(f"timer of {type(parent).__name__} ({timer.interval()} ms)",
                    lambda t=timer: shiboken6.isValid(t) and t.timeout.emit())
        hosting = self.hosting
        notify = getattr(hosting, "notify_changed", None)
        job("hosting changed", lambda: notify() if callable(notify) else hosting.changed.emit())
        if hasattr(hosting, "completed"):
            job("hosting completed", lambda: hosting.completed.emit([], "", "poll"))
        feed = getattr(window, "friends_feed", None)
        if feed is not None:
            job("friends changed", lambda: feed.changed.emit())
        preparation = getattr(window.ctx, "preparation", None)
        if preparation is not None and hasattr(preparation, "_update"):
            job("server-file progress", lambda: preparation._update(SimpleNamespace(done=5, total=10)))
        return work

    def test_no_stall_in_any_fold_or_slide_with_live_refreshes_slow_server_and_slow_disk(self):
        from tests import test_friends
        import random
        rng = random.Random(7)
        real_scandir, real_stat = os.scandir, os.stat

        def slow_scandir(*args, **kwargs):
            time.sleep(0.0005)
            return real_scandir(*args, **kwargs)

        def slow_stat(*args, **kwargs):
            time.sleep(0.0005)
            return real_stat(*args, **kwargs)

        self.enterContext(mock.patch("os.scandir", slow_scandir))
        self.enterContext(mock.patch("os.stat", slow_stat))
        for name in [n for n in vars(test_friends.FakeSocialClient) if not n.startswith("_")]:
            method = getattr(test_friends.FakeSocialClient, name)
            if callable(method):
                def slow(*args, _method=method, **kwargs):
                    time.sleep(rng.uniform(0.1, 0.5))
                    return _method(*args, **kwargs)
                self.enterContext(mock.patch.object(test_friends.FakeSocialClient, name, slow))
        # Recently deleted and saves found on this PC as slow as a big save folder on a hard disk.
        dog = self.watchdog()
        # Connect's own one-off timers say who they are when they stall.
        single = QTimer.singleShot

        def named_single(*args):
            args = list(args)
            work = args[-1]
            if callable(work) and not hasattr(work, "emit"):
                label = getattr(work, "__qualname__", "") or type(work).__name__
                args[-1] = lambda work=work, label=label: (dog.name(f"one-off timer {label}"), work())
            return single(*args)

        self.enterContext(mock.patch.object(QTimer, "singleShot", staticmethod(named_single)))
        seen = []
        def settled_window():
            # The app settles its heap once its pages are built (frame_clock.settle_heap); this test builds a
            # fresh window per place, so each one settles the same way, and the windows before it are no part
            # of what the collector walks during this one's motions.
            window = self.make_window((1360, 900))
            gc.collect()
            gc.freeze()
            return window

        for place in self.PLACES:
            window = settled_window()
            self.hosting.deleted_worlds = mock.MagicMock(side_effect=lambda: (time.sleep(0.05), [])[1])
            for entry in getattr(self, place)(window):
                name, fold = entry[0], entry[1]
                toggle = fold if len(entry) == 4 else every.toggle_of(fold)
                if len(entry) != 4:
                    every.scroll_to(fold)
                before = len(dog.stalls)
                run_motion(dog, toggle, during=self.live(window))
                seen.append(name)
                for stall in dog.stalls[before:]:
                    stall.what = f"{name}: {stall.what}"
                if len(entry) == 3 and callable(entry[2]):
                    entry[2]()
            window.close()
        window = settled_window()
        for page in ("WORLDS", "FRIENDS", "GAMES", "HELP", "SUPPORT", "SETTINGS", "DIAGNOSTICS", "HOME"):
            run_motion(dog, lambda p=page: window.open_view(getattr(V, p)), during=self.live(window))
        run_motion(dog, window.toggle_sidebar, during=self.live(window))
        run_motion(dog, window.toggle_sidebar, during=self.live(window))
        # 17 until 0.5.6: Settings' "ARK and server files" and Support's "Why free forever?" are plain cards now, and
        # "About Connect" folds. Fewer means a fold isn't found any more, and so isn't looked at.
        self.assertGreaterEqual(len(seen), 16, seen)
        self.assertEqual(dog.stalls, [], "\n".join(repr(s) for s in dog.stalls))


class GateTests(unittest.TestCase):
    """The reads that ran on the UI thread after every poll."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_read_later_arrives_on_the_ui_thread_after_the_motion(self):
        import threading
        from PySide6.QtCore import QObject
        from sharever_connect.background import read_later
        owner = QObject()
        self.addCleanup(owner.deleteLater)
        threads, got = [], []
        clock = frame_clock.clock()
        moving = mock.MagicMock()
        clock.running.append(moving)
        try:
            read_later(owner, "test", lambda: (threads.append(threading.current_thread()), 41 + 1)[1], got.append)
            read_later(owner, "test", lambda: 7, got.append)   # one more read after it, not two at once
            end = time.monotonic() + 0.2
            while time.monotonic() < end:
                self.app.processEvents()
            self.assertEqual(got, [], "it waits while something moves")
        finally:
            clock.running.remove(moving)
        clock.run_waiting()
        end = time.monotonic() + 1
        while time.monotonic() < end and not got:
            self.app.processEvents()
            clock.run_waiting()
        self.assertEqual(got, [7], "both arrived inside the motion: the newest is shown, once")
        self.assertIsNot(threads[0], threading.main_thread())

    def test_a_read_asked_for_while_one_fails_still_runs(self):
        import threading
        from PySide6.QtCore import QObject
        from sharever_connect.background import read_later
        owner = QObject()
        self.addCleanup(owner.deleteLater)
        go, got = threading.Event(), []
        def failing():
            go.wait(2)
            raise RuntimeError("cut off")
        read_later(owner, "test-fail", failing, got.append)
        read_later(owner, "test-fail", lambda: "second", got.append)   # asked for while the first runs
        go.set()
        clock = frame_clock.clock()
        end = time.monotonic() + 2
        while time.monotonic() < end and not got:
            self.app.processEvents()
            clock.run_waiting()
        self.assertEqual(got, ["second"], "a failed read never swallows the one asked for after it")
        self.assertTrue(read_later(owner, "test-fail", lambda: 1, lambda _: None), "and the slot is free again")

    def test_a_failed_read_tells_its_caller(self):
        """A read whose work raises goes to ``failed(error)`` on the UI thread (a spinner always hears back),
        never to ``done``; and never after its owner is gone."""
        import threading
        from PySide6.QtCore import QObject
        from sharever_connect.background import read_later
        owner = QObject()
        self.addCleanup(owner.deleteLater)
        got, failed, threads = [], [], []

        def broken():
            raise TypeError("a bad answer")

        def heard(error):
            threads.append(threading.current_thread())
            failed.append(type(error).__name__)

        read_later(owner, "test-told", broken, got.append, heard)
        clock = frame_clock.clock()
        end = time.monotonic() + 2
        while time.monotonic() < end and not failed:
            self.app.processEvents()
            clock.run_waiting()
        self.assertEqual((got, failed), ([], ["TypeError"]))
        self.assertIs(threads[0], threading.main_thread())
        gone = QObject()
        go = threading.Event()

        def late():
            go.wait(2)
            raise RuntimeError("cut off")

        read_later(gone, "test-told", late, got.append, heard)
        import shiboken6
        shiboken6.delete(gone)
        go.set()
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            self.app.processEvents()
            clock.run_waiting()
        self.assertEqual(failed, ["TypeError"], "not after its owner is gone")

    def test_patience_waits_while_something_moves_but_not_for_ever(self):
        from sharever_connect.background import Patience
        clock = frame_clock.clock()
        moving = mock.MagicMock()
        patience = Patience(most=3)
        self.assertFalse(patience.wait())
        clock.running.append(moving)
        try:
            self.assertEqual([patience.wait() for _ in range(5)], [True, True, True, False, True])
        finally:
            clock.running.remove(moving)
        self.assertFalse(patience.wait())

    def test_server_file_progress_reaches_the_pages_at_most_four_times_a_second(self):
        from sharever_connect.views.state import PreparationModel
        from PySide6.QtCore import QObject, Signal

        class Jobs(QObject):
            discovered = Signal(object)
            updated = Signal(object)
            stored = Signal(bool, str)
            finished = Signal(object, object)
            availability_changed = Signal()
            busy, inventory, root = True, None, None

            def __init__(self):
                super().__init__()
                import threading
                self.cancel = threading.Event()

            def can_prepare(self):
                return False

            def scan(self):
                pass

        jobs = Jobs()
        model = PreparationModel(jobs)
        model.scan = lambda: None
        heard = []
        model.changed.connect(lambda: heard.append(time.monotonic()))
        from types import SimpleNamespace
        for done in range(2000):   # a copy of 2000 small files
            model._update(SimpleNamespace(done=done, total=2000))
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            self.app.processEvents()
        self.assertLessEqual(len(heard), 3, "throttled")
        self.assertGreaterEqual(len(heard), 1, "the newest still arrives")
        self.assertEqual(model.progress.done, 1999)


if __name__ == "__main__":
    unittest.main()
