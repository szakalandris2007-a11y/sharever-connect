"""Round 3: work that reads the disk or refreshes pages waits for any motion on screen to end (at most 500 ms)."""

import time
import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect.frame_clock import clock, when_idle


class _Motion:
    def _advance(self, now):
        pass


class WhenIdleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_it_runs_at_once_when_nothing_moves(self):
        ran = []
        when_idle("a", lambda: ran.append(1))
        self.assertEqual(ran, [1])

    def test_it_waits_for_the_motion_and_runs_the_latest_once(self):
        motion = _Motion()
        clock().add(motion)
        ran = []
        try:
            when_idle("b", lambda: ran.append("old"))
            when_idle("b", lambda: ran.append("new"))
            self.app.processEvents()
            self.assertEqual(ran, [], "not while it moves")
        finally:
            clock().remove(motion)
        ended = time.perf_counter() + 1
        while not ran and time.perf_counter() < ended:
            self.app.processEvents()
        self.assertEqual(ran, ["new"])

    def test_it_waits_half_a_second_at_most(self):
        motion = _Motion()
        clock().add(motion)
        ran = []
        try:
            started = time.perf_counter()
            when_idle("c", lambda: ran.append(time.perf_counter() - started))
            ended = started + 2
            while not ran and time.perf_counter() < ended:
                self.app.processEvents()
        finally:
            clock().remove(motion)
        self.assertTrue(ran, "it ran while the motion went on")
        self.assertLess(ran[0], 0.7)
        self.assertGreaterEqual(ran[0], 0.45)


if __name__ == "__main__":
    unittest.main()
