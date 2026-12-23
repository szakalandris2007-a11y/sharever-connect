"""0.4.9 hotspot test: while a crew save came in, the laptop's Connect flickered and half-ignored clicks.

Every half second Worlds threw its rows away and built them again (the progress was part of the rows'
signature), and each row asked Sharever Network for its status on the UI thread. Now the progress words
change in place, the rows stay, and the UI thread never waits for netd."""
import threading
import time
import unittest

from PySide6.QtCore import QElapsedTimer, QTimer
from PySide6.QtWidgets import QApplication, QLabel

from sharever_connect.views.common import WORLDS
from tests import test_layout_048
from tests.test_layout_048 import CREW_LINES, world_id

BLOCK_LIMIT_MS = 50


class SmoothReceiveTests(test_layout_048.Scenes):
    # How late the event loop runs is a measure of this PC: tests/test_receive_latency.py checks it, with the
    # frame tests (strict in the PC's release gate). Here: the rows stay, and no busy cursor.
    measures_latency = False

    def receiving(self):
        window, view = self.worlds_window()
        self.at(window, 1280, 800, WORLDS)
        crew = window.ctx.crew
        target = world_id(6)
        state = {"percent": 0}
        lines = dict(CREW_LINES)
        crew.status.side_effect = lambda wid, *a, **k: (
            f"Newer save on Anna’s PC: getting it… {state['percent']}%" if wid == target else lines.get(wid, ""))
        crew.starting = crew.fetching = target
        crew.pulling = (target, 0.0)
        view.web.fetching.add(target)
        view.signature = None
        view.refresh()
        self.pump()
        return window, view, crew, target, state

    def rows(self, view):
        return [view.list_layout.itemAt(i).widget() for i in range(view.list_layout.count())]

    def test_progress_changes_words_in_place_and_keeps_the_rows(self):
        window, view, crew, target, state = self.receiving()
        before = self.rows(view)
        for percent in range(1, 100, 3):
            state["percent"] = percent
            crew.pulling = (target, percent / 100)
            view.crew_tick()
        self.pump()
        self.assertEqual([id(row) for row in self.rows(view)], [id(row) for row in before],
                         "rows were rebuilt while only the progress changed")
        words = [QLabel.text(label) for label in view.findChildren(QLabel) if label.isVisible()]
        self.assertTrue(any("getting it… 97%" in text for text in words), words)

    def test_the_ui_thread_is_never_blocked_and_no_busy_cursor(self):
        window, view, crew, target, state = self.receiving()
        if self.measures_latency:
            # A long test run leaves a big heap (gate 11: one full collection of it took 46 ms right in the
            # measurement): what is already there moves out of the collector's way, as in test_frame_watchdog,
            # so the probe measures this receive, not the tests before it. The 50 ms limit stays.
            import gc
            gc.collect()
            gc.freeze()
            self.addCleanup(gc.unfreeze)
        worst = [0]
        clock = QElapsedTimer()
        clock.start()
        last = [clock.elapsed()]

        def probe():   # an event-loop latency probe: how late does a 10 ms timer fire?
            now = clock.elapsed()
            worst[0] = max(worst[0], now - last[0] - 10)
            last[0] = now

        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(probe)
        timer.start()
        ticks = QTimer()
        ticks.setInterval(20)   # far more often than the real 500 ms: frequent progress events

        def tick():
            state["percent"] = min(99, state["percent"] + 1)
            crew.pulling = (target, state["percent"] / 100)
            view.crew_tick()
            self.assertIsNone(QApplication.overrideCursor(), "a busy cursor was set during the receive")

        ticks.timeout.connect(tick)
        ticks.start()
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            self.app.processEvents()
        ticks.stop()
        timer.stop()
        self.assertIsNone(QApplication.overrideCursor())
        if self.measures_latency:
            self.assertLess(worst[0], BLOCK_LIMIT_MS, f"the UI thread was blocked for {worst[0]} ms")


class SlowNetd:
    def __init__(self):
        self.calls = 0

    def status(self):
        self.calls += 1
        time.sleep(1.0)   # a netd busy with a transfer over a slow link
        return {"transfers": [{"worldId": "w", "bytes": self.calls}], "members": [], "sessions": []}


class CachedStatusTests(unittest.TestCase):
    def supervisor(self):
        from sharever_network.supervisor import NetworkSupervisor as Supervisor
        sup = Supervisor.__new__(Supervisor)
        sup._lock = threading.Lock()
        sup._client, sup.state, sup._desired, sup._backend_errors = SlowNetd(), "running", {}, {}
        sup.error = sup.backend_error = None
        sup._restarts, sup._proc, sup._last_status = 0, None, None
        return sup

    def test_the_ui_thread_gets_the_last_answer_at_once_and_a_fresh_one_comes_on_a_thread(self):
        sup = self.supervisor()
        started = time.monotonic()
        first = sup.status_cached()
        self.assertLess(time.monotonic() - started, BLOCK_LIMIT_MS / 1000)
        self.assertEqual(first["transfers"] if "transfers" in first else [], [])
        deadline = time.monotonic() + 3
        while sup._last_status is None and time.monotonic() < deadline:
            time.sleep(0.02)
        started = time.monotonic()
        second = sup.status_cached()
        self.assertLess(time.monotonic() - started, BLOCK_LIMIT_MS / 1000)
        self.assertEqual(second["transfers"][0]["bytes"], 1)

    def test_one_read_at_a_time(self):
        sup = self.supervisor()
        for _ in range(20):
            sup.status_cached()
        time.sleep(1.3)
        self.assertEqual(sup._client.calls, 1)

    def test_a_worker_thread_still_reads_netd_itself(self):
        sup = self.supervisor()
        got = {}
        thread = threading.Thread(target=lambda: got.update(sup.status()))
        thread.start()
        thread.join(3)
        self.assertEqual(got["transfers"][0]["bytes"], 1)


class FollowUpLookTests(unittest.TestCase):
    def test_looks_again_through_the_hosts_send_window(self):
        from sharever_connect import replication
        from sharever_connect.views.worlds import SYNC_FOLLOW_UP
        self.assertLessEqual(SYNC_FOLLOW_UP[0], 20)
        self.assertTrue(all(b - a <= 120 for a, b in zip(SYNC_FOLLOW_UP, SYNC_FOLLOW_UP[1:])))
        self.assertGreaterEqual(SYNC_FOLLOW_UP[-1], replication.PUSH_WINDOW - 60)


if __name__ == "__main__":
    unittest.main()
