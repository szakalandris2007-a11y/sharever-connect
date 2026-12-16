"""Connect's animation clock ticks at the display's refresh rate, and a run moves from its first tick."""

import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QAbstractAnimation, QEasingCurve
from PySide6.QtWidgets import QApplication

from sharever_connect import frame_clock, pop
from sharever_connect.frame_clock import ClockAnimation


class FrameClockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def run_for(self, ms):
        end = time.perf_counter() + ms / 1000
        while time.perf_counter() < end:
            self.app.processEvents()
            time.sleep(0.001)

    def test_the_tick_follows_the_display(self):
        with patch.object(frame_clock, "refresh_hz", return_value=240.0):
            self.assertEqual(frame_clock.FrameClock().interval_ms, 4)
        with patch.object(frame_clock, "refresh_hz", return_value=60.0):
            self.assertEqual(frame_clock.FrameClock().interval_ms, 16)

    def test_a_run_moves_from_its_first_tick_and_lands_on_its_end(self):
        frame_clock.clock().timer.stop()
        with patch.object(frame_clock, "refresh_hz", return_value=240.0):
            seen, done = [], []
            animation = ClockAnimation()
            animation.setStartValue(0.0)
            animation.setEndValue(1.0)
            animation.setDuration(100)
            animation.setEasingCurve(pop.HOVER_CURVE)
            animation.valueChanged.connect(seen.append)
            animation.finished.connect(lambda: done.append(True))
            animation.start()
            self.run_for(16)
            self.assertGreater(seen[-1], 0.15, "an ease-out run is well on its way one frame in")
            self.run_for(140)
            self.assertEqual(done, [True])
            self.assertEqual(seen[-1], 1.0)
            self.assertEqual(animation.state(), QAbstractAnimation.State.Stopped)
            self.assertFalse(frame_clock.clock().timer.isActive(), "the clock rests when nothing moves")

    def test_garbage_collection_waits_while_something_moves(self):
        """A full collection walks every object (15-25 ms with a few windows): never inside a motion's frame."""
        import gc
        clock = frame_clock.FrameClock()
        animation = ClockAnimation()
        self.assertTrue(gc.isenabled())
        try:
            clock.add(animation)
            self.assertFalse(gc.isenabled(), "held while it moves")
            clock.add(ClockAnimation())
            clock.remove(animation)
            self.assertFalse(gc.isenabled(), "still held while anything moves")
            clock.remove(clock.running[0])
            self.assertTrue(gc.isenabled(), "back once nothing moves")
            clock.add(animation)
            clock.gc_limit.timeout.emit()
            self.assertTrue(gc.isenabled(), "a motion that never ends doesn't hold it for ever")
            self.assertEqual(clock.gc_limit.interval(), frame_clock.GC_HELD_MS)
            clock.remove(animation)
            gc.disable()
            clock.add(animation)
            clock.remove(animation)
            self.assertFalse(gc.isenabled(), "turned off by someone else: left off")
        finally:
            clock.timer.stop()
            gc.enable()

    def test_key_values_and_pause(self):
        animation = ClockAnimation()
        animation.setStartValue(1.0)
        animation.setKeyValueAt(0.4, 2.0)
        animation.setEndValue(1.5)
        animation.setDuration(100)
        animation.setEasingCurve(QEasingCurve(QEasingCurve.Type.Linear))
        self.assertAlmostEqual(animation.value_at(40), 2.0)
        self.assertAlmostEqual(animation.value_at(70), 1.75)
        animation.start()
        animation.pause()
        self.assertEqual(animation.state(), QAbstractAnimation.State.Paused)
        animation.setCurrentTime(100)
        self.assertEqual(animation.state(), QAbstractAnimation.State.Stopped)
        self.assertEqual(animation.currentValue(), 1.5)


if __name__ == "__main__":
    unittest.main()
