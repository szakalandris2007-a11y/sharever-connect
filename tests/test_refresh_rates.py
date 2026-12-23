"""The animation clock follows the refresh rate of the screen Connect's window is on (the owner, 19 Dec: "always
follow the monitor's refresh rate, not everyone has a 240 Hz monitor"): one step a refresh at 60, 75, 120,
144, 165, 240 and 360 Hz (and 59.94 or 143.98), a new cadence when the window moves to another screen, and a
plain timer when Windows gives no compositor timing. Motion keeps its length in milliseconds at every rate."""
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import frame_clock

RATES = (59.94, 60.0, 75.0, 120.0, 143.98, 144.0, 165.0, 240.0, 360.0)


class Probe:
    big = False

    def __init__(self):
        self.steps = []

    def _advance(self, now):
        self.steps.append(now)


class RefreshRateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self, rate, dwm_rate=None):
        """A clock on a ``rate`` Hz screen; DWM timing at ``dwm_rate`` (None: no compositor timing)."""
        hz = [rate]
        self.enterContext(patch.object(frame_clock, "refresh_hz", side_effect=lambda: hz[0]))
        clock = frame_clock.FrameClock()
        if dwm_rate is None:
            clock.vsync.usable = False
        else:
            clock.vsync.usable = True
            clock.vsync.read_at = 1e12   # no fresh reading: the fake phase stays
            clock.vsync.vblank, clock.vsync.period = 0.0, 1000.0 / dwm_rate
        self.addCleanup(lambda: clock.timer.stop())   # the lambda keeps the clock (and its timer) alive
        return clock, hz

    def run_clock(self, clock, start_ms, end_ms, check_ms=0.25, fresh=True):
        probe = Probe()
        clock.running.append(probe)
        clock.timer.setInterval(1 if clock.vsync.usable else clock.interval_ms)
        real = [start_ms]
        if fresh:
            clock._hz_at = start_ms
        with patch.object(frame_clock.time, "perf_counter", side_effect=lambda: real[0] / 1000.0):
            step = check_ms if clock.vsync.usable else 1000.0 / clock.hz
            t = start_ms
            while t < end_ms:
                real[0] = t
                clock.tick()
                t += step
        clock.running.remove(probe)
        return probe.steps

    def test_one_step_a_refresh_at_every_common_rate(self):
        for rate in RATES:
            with self.subTest(rate=rate):
                clock, _ = self.make(rate, dwm_rate=rate)
                self.assertAlmostEqual(clock.period_ms, 1000.0 / rate)
                steps = self.run_clock(clock, 10.0, 510.0)
                gaps = [b - a for a, b in zip(steps, steps[1:])]
                self.assertTrue(all(abs(gap - 1000.0 / rate) < 0.05 for gap in gaps), (rate, gaps[:5]))
                self.assertLessEqual(abs(len(steps) - 500.0 * rate / 1000.0), 2, (rate, len(steps)))

    def test_no_compositor_timing_falls_back_to_a_plain_timer_at_the_screens_rate(self):
        for rate in (60.0, 144.0, 240.0):
            with self.subTest(rate=rate):
                clock, _ = self.make(rate, dwm_rate=None)
                self.assertEqual(clock.timer_ms(), max(1, int(1000.0 / rate)))
                steps = self.run_clock(clock, 0.0, 500.0)
                self.assertLessEqual(abs(len(steps) - 500.0 * rate / 1000.0), 2, (rate, len(steps)))

    def test_a_window_on_a_slower_screen_than_the_one_windows_times(self):
        """DWM times the main display: on a 60 Hz second screen the steps keep 60 Hz, not the main 240."""
        clock, _ = self.make(60.0, dwm_rate=240.0)
        steps = self.run_clock(clock, 10.0, 510.0)
        gaps = [b - a for a, b in zip(steps, steps[1:])]
        # Its own phase: each step is stamped with the real time it ran (to the 0.25 ms check), a period apart.
        self.assertTrue(all(abs(gap - 1000.0 / 60) < 0.3 for gap in gaps), gaps[:5])
        self.assertAlmostEqual(sum(gaps) / len(gaps), 1000.0 / 60, delta=0.05)

    def test_moving_the_window_to_another_screen_changes_the_cadence(self):
        clock, hz = self.make(240.0, dwm_rate=240.0)
        first = self.run_clock(clock, 10.0, 300.0)
        hz[0] = 60.0   # dragged onto a 60 Hz screen
        clock._hz_at = 300.0 - clock.HZ_REREAD_MS   # its next look at the screen is due
        second = self.run_clock(clock, 300.0, 800.0, fresh=False)
        self.assertEqual(clock.hz, 60.0)
        gaps = [b - a for a, b in zip(second, second[1:])]
        # Its own phase: each step is stamped with the real time it ran (to the 0.25 ms check), a period apart.
        self.assertTrue(all(abs(gap - 1000.0 / 60) < 0.3 for gap in gaps), gaps[:5])
        self.assertAlmostEqual(sum(gaps) / len(gaps), 1000.0 / 60, delta=0.05)
        self.assertGreater(len(first), 60)

    def test_the_rate_comes_from_the_windows_screen_and_has_a_floor(self):
        for given, wanted in ((143.98, 143.98), (59.94, 59.94), (0.0, 60.0), (1.0, 60.0),
                              (1000.0, frame_clock.MAX_HZ)):
            with self.subTest(given=given), patch.object(frame_clock, "screen_rate", return_value=given):
                self.assertAlmostEqual(frame_clock.refresh_hz(), wanted)

if __name__ == "__main__":
    unittest.main()


class EveryMotionOnTheClockTests(unittest.TestCase):
    """Qt's own animations (QVariantAnimation, QPropertyAnimation and their groups) step on a 16 ms timer: 60 steps
    a second on a 144 or 240 Hz screen. The build14 audit found the tour's light, Help's Take me there ring, Help's
    scroll glide, the setup guide's slide and pulse, and the launch fades on it. Every motion goes through the
    display clock (ClockAnimation) instead."""

    def test_no_motion_runs_on_qts_own_animation_timer(self):
        import pathlib
        import re
        root = pathlib.Path(frame_clock.__file__).parent
        found = []
        for path in sorted(root.rglob("*.py")):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if re.search(r"\b(QVariantAnimation|QPropertyAnimation|QParallelAnimationGroup|"
                             r"QSequentialAnimationGroup|QTimeLine)\(", code):
                    found.append(f"{path.relative_to(root)}:{number}")
        self.assertEqual(found, [], "motion on Qt's 60 Hz animation timer instead of the display clock")
