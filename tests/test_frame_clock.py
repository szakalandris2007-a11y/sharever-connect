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

    def test_paced_by_the_vblanks_one_step_a_refresh_never_back_in_time(self):
        """19 Dec (240 Hz screen, "a ghost image on fast scrolling"): a 4 ms timer ticks 250 times a second
        against 240 refreshes, so some refreshes got two steps. Paced by the compositor's vblanks, each refresh
        gets one step, at the time its frame shows, and that time only moves forward."""
        clock = frame_clock.FrameClock()
        clock.vsync.usable = True
        clock.vsync.read_at = 1e12   # no fresh reading: the fake phase below stays
        clock.vsync.vblank, clock.vsync.period = 0.0, 1000.0 / 240
        clock.vsync.expected = 1000.0 / 240   # the window is on this 240 Hz screen
        stepped = []

        class Probe:
            big = False

            def _advance(self, now):
                stepped.append(now)

        clock.running.append(Probe())
        clock.timer.setInterval(1)
        real = [10.0]
        with patch.object(frame_clock.time, "perf_counter", side_effect=lambda: real[0] / 1000.0):
            for ms in [x * 0.5 for x in range(20, 120)]:   # a 0.5 ms check, 10 to 60 ms
                real[0] = ms
                clock.tick()
            clock.vsync.vblank = -0.003   # a new phase reading, a few microseconds earlier
            for ms in [x * 0.5 for x in range(120, 140)]:
                real[0] = ms
                clock.tick()
        gaps = [b - a for a, b in zip(stepped, stepped[1:])]
        self.assertTrue(all(gap > 0 for gap in gaps), "never back in time")
        self.assertTrue(all(abs(gap - 1000.0 / 240) < 0.01 for gap in gaps), gaps)
        self.assertEqual(len(stepped), 15, "one step for each refresh from 10 to 70 ms")
        clock.running.clear()
        clock.timer.stop()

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

    def test_the_ui_thread_gets_the_interpreter_back_at_once_while_something_moves(self):
        """A worker running Python held the UI thread 15-18 ms (Python's 5 ms switch, then Windows' 15.6 ms
        timer tick): while something moves both are 1 ms, and they are back as they were once nothing moves."""
        import sys
        before = sys.getswitchinterval()
        periods = []
        clock = frame_clock.FrameClock()
        animation, other = ClockAnimation(), ClockAnimation()
        with patch.object(frame_clock, "_timer_period", periods.append):
            try:
                clock.add(animation)
                self.assertEqual(sys.getswitchinterval(), frame_clock.MOTION_SWITCH_S)
                clock.add(other)
                clock.remove(animation)
                self.assertEqual(sys.getswitchinterval(), frame_clock.MOTION_SWITCH_S, "anything still moves")
                clock.remove(other)
                self.assertEqual(sys.getswitchinterval(), before, "back once nothing moves")
                self.assertEqual(periods, [True, False], "the fine timer is asked for once and given back once")
                clock.remove(other)
                self.assertEqual(periods, [True, False])
            finally:
                clock.timer.stop()
                sys.setswitchinterval(before)

    def test_the_1_ms_hold_is_capped_and_comes_back_only_after_a_pause(self):
        """Like the collector's hold: a motion that never ends (a pulse that loops by starting again) doesn't keep
        the process at 1 ms. Given back after UI_HELD_MS, held again only after the clock stood still; a pulse
        marked ``holds_ui`` False never holds it; the saved interval is the module's, so a new clock gives back
        what an old one held, and timeBeginPeriod / timeEndPeriod stay one to one."""
        import sys
        before = sys.getswitchinterval()
        periods = []
        clock = frame_clock.FrameClock()
        animation = ClockAnimation()
        now = [1000.0]
        with patch.object(frame_clock, "_timer_period", periods.append), \
                patch.object(frame_clock.time, "perf_counter", lambda: now[0] / 1000.0):
            try:
                clock.add(animation)
                self.assertEqual(sys.getswitchinterval(), frame_clock.MOTION_SWITCH_S)
                self.assertTrue(clock.ui_limit.isActive())
                self.assertLessEqual(clock.ui_limit.interval(), frame_clock.UI_HELD_MS)
                clock.ui_limit.timeout.emit()
                self.assertEqual(sys.getswitchinterval(), before, "given back after UI_HELD_MS")
                # The loop starts again at once: one long motion, not a new one.
                clock.remove(animation)
                now[0] += 5
                clock.add(animation)
                self.assertEqual(sys.getswitchinterval(), before, "no pause yet: not held again")
                clock.remove(animation)
                now[0] += frame_clock.UI_REARM_IDLE_MS + 1
                clock.add(animation)
                self.assertEqual(sys.getswitchinterval(), frame_clock.MOTION_SWITCH_S, "after a pause: held")
                clock.remove(animation)
                self.assertEqual(sys.getswitchinterval(), before)
                # A pulse that waits never holds it.
                pulse = ClockAnimation()
                pulse.holds_ui = False
                now[0] += 10_000
                clock.add(pulse)
                self.assertEqual(sys.getswitchinterval(), before, "a waiting pulse doesn't hold the 1 ms")
                clock.add(animation)
                self.assertEqual(sys.getswitchinterval(), frame_clock.MOTION_SWITCH_S, "a page change does")
                clock.remove(animation)
                self.assertEqual(sys.getswitchinterval(), before, "the pulse alone doesn't keep it")
                clock.remove(pulse)
                # An orphaned clock can't leave it at 1 ms: the next clock gives it back.
                clock.add(animation)
                self.assertEqual(sys.getswitchinterval(), frame_clock.MOTION_SWITCH_S)
                with patch.object(frame_clock, "_clock", clock), \
                        patch.object(clock, "parent", return_value=object()):
                    fresh = frame_clock.clock()
                self.assertIsNot(fresh, clock)
                self.assertEqual(sys.getswitchinterval(), before, "released when the clock was replaced")
                clock.remove(animation)
                self.assertEqual(periods.count(True), periods.count(False), "timeBegin/EndPeriod balanced")
            finally:
                clock.timer.stop()
                clock.ui_limit.stop()
                frame_clock._release_switch()
                sys.setswitchinterval(before)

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
