"""Round 3 design rule: big-area motion steps every N refreshes, N picked from the measured flush; small motion
keeps the full refresh rate."""

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import frame_clock
from sharever_connect.frame_clock import FrameClock


class _Motion:
    def __init__(self, big):
        self.big = big
        self.steps = 0

    def _advance(self, now):
        self.steps += 1


class CadenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def clock(self, hz=240.0):
        self.enterContext(patch.object(frame_clock, "refresh_hz", return_value=hz))
        return FrameClock()

    def test_n_is_the_smallest_period_safely_above_the_flush(self):
        c = self.clock(240.0)
        for flush, every in ((2.0, 1), (4.0, 2), (14.0, 4), (15.5, 5), (30.0, 8)):
            c.set_flush(flush)
            self.assertEqual(c.big_every, min(every, 8), flush)
            self.assertGreaterEqual(c.big_period_ms(), min(flush * frame_clock.BIG_MARGIN, 8 * c.period_ms) - 1e-9)

    def test_big_motion_steps_every_nth_tick_and_small_motion_every_tick(self):
        c = self.clock(240.0)
        c.set_flush(14.0)   # N = 4: 60 steps a second
        big, small = _Motion(True), _Motion(False)
        c.running = [big, small]
        now = [1000.0]
        with patch.object(FrameClock, "now", staticmethod(lambda: now[0])):
            for _ in range(40):
                c.tick()
                now[0] += c.period_ms
        self.assertEqual(small.steps, 40)
        self.assertIn(big.steps, (10, 11))

    def test_what_big_frames_are_seen_to_cost_picks_n_per_window_size(self):
        c = self.clock(240.0)
        c.set_size((2560, 1400))
        c.set_flush(2.0)
        self.assertEqual(c.big_every, 1)
        big = _Motion(True)
        busy = 15.0   # each big step keeps the UI thread this long (paint and flush)
        now = [1000.0]

        def advance(at):
            big.steps += 1
            now[0] += busy
        big._advance = advance
        c.running = [big]
        with patch.object(FrameClock, "now", staticmethod(lambda: now[0])):
            for _ in range(12):
                c.tick()
                now[0] += 0.1
            c.running = []
            c.remove(big)
        self.assertEqual(c.big_every, c.every_for(15.0))
        self.assertGreaterEqual(c.big_every * c.period_ms, 15.0)
        c.set_size((1360, 900))
        self.assertEqual(c.big_every, 1, "another size keeps its own history")
        c.set_size((2560, 1400))
        self.assertEqual(c.big_every, c.every_for(15.0))

    def test_the_fold_is_quicker_at_the_reduced_cadence(self):
        from sharever_connect import components
        self.assertEqual((components.FOLD_OPEN_REDUCED, components.FOLD_CLOSE_REDUCED), (220, 220))   # a close mirrors the open (build12)


if __name__ == "__main__":
    unittest.main()
