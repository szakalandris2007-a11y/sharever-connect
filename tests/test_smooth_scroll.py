"""Wheel scrolling (the owner, build11: "the pictures jump and scrolling is choppy"): a notch glides on an
ease-out, further notches keep the speed it has (no stall), and the page moves on whole device pixels."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea

from sharever_connect import theme
from sharever_connect.theme import SmoothScroll, pixel_grid


def notch(target, clicks=1):
    point = QPointF(10, 10)
    event = QWheelEvent(point, point, QPoint(0, 0), QPoint(0, -120 * clicks), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    return QApplication.sendEvent(target, event)


class SmoothScrollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.reduced = theme.reduces_motion
        theme.reduces_motion = lambda: False
        self.addCleanup(setattr, theme, "reduces_motion", self.reduced)
        self.area = QScrollArea()
        self.area.resize(300, 300)
        page = QLabel("x")
        page.setFixedSize(280, 6000)
        self.area.setWidget(page)
        self.addCleanup(self.area.deleteLater)
        self.area.show()
        self.scroll = SmoothScroll(self.area)
        self.addCleanup(self.scroll.stop)   # leave the shared clock resting for the next test
        self.bar = self.area.verticalScrollBar()

    def test_the_grid_is_whole_device_pixels(self):
        self.assertEqual([pixel_grid(r) for r in (1.0, 1.25, 1.5, 1.75, 2.0)], [1, 4, 2, 4, 1])

    def test_a_notch_is_an_ease_out_of_about_180_ms(self):
        self.assertTrue(notch(self.area.viewport()))
        scroll = self.scroll
        self.assertEqual(scroll.target, 60.0)
        self.assertAlmostEqual(scroll.length, theme.duration("scroll"))
        self.assertTrue(150 <= scroll.length <= 200)
        first, speed = scroll.at(scroll.length * 0.25)
        self.assertGreater(first, 60 * 0.5, "an ease-out covers most of the way early")
        self.assertAlmostEqual(scroll.at(0)[1], 3 * 60 / scroll.length)
        self.assertEqual(scroll.at(scroll.length), (60.0, 0.0))

    def test_more_notches_keep_the_speed_with_no_stall(self):
        scroll = self.scroll
        notch(self.area.viewport())
        mid = scroll.length * 0.3
        before, speed_before = scroll.at(mid)
        scroll.began -= mid   # as if 30 % of the glide had gone by
        notch(self.area.viewport())
        self.assertEqual(scroll.target, 120.0, "the second notch adds to where it was heading")
        self.assertAlmostEqual(scroll.origin, before, delta=1.5)   # a few ms of real time pass
        _, speed_after = scroll.at(0)
        self.assertGreaterEqual(speed_after, speed_before * 0.95, "never slower at a notch")
        values = [scroll.at(ms)[0] for ms in range(0, int(scroll.length) + 1, 2)]
        self.assertEqual(values, sorted(values), "only forward")
        self.assertLessEqual(max(values), 120.0 + 1e-6, "no overshoot")

    def test_the_page_lands_on_whole_device_pixels(self):
        scroll = self.scroll
        scroll.grid = lambda: 2   # 150 %
        notch(self.area.viewport())
        for ms in range(0, int(scroll.length), 3):
            scroll.place(scroll.at(ms)[0])
            self.assertEqual(self.bar.value() % 2, 0)

    def test_a_touchpad_passes_straight_through(self):
        point = QPointF(10, 10)
        event = QWheelEvent(point, point, QPoint(0, -7), QPoint(0, -21), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.ScrollUpdate, False)
        self.assertFalse(self.scroll.eventFilter(self.area.viewport(), event))

    def test_it_steps_every_refresh(self):
        notch(self.area.viewport())
        # The pages are opaque since 16 Dec (the owner chose 240 Hz): a step moves pixels and paints one strip,
        # well under one 240 Hz refresh, so the glide no longer waits for the big-area pace.
        self.assertFalse(self.scroll.ticker.big)

    def test_the_last_pixels_never_creep_after_the_page_seems_to_stop(self):
        # 16 Dec, measured at 150 % and 240 Hz: an ease-out's last 2 px steps came 20-50 ms apart. The tail now
        # goes at a floor speed, so the page moves at least every third refresh until it lands.
        from unittest.mock import patch
        from sharever_connect.frame_clock import clock
        scroll = self.scroll
        scroll.grid = lambda: 2
        period = max(1.0, clock().period_ms)
        now = [1000.0]
        with patch.object(theme.FrameClock, "now", staticmethod(lambda: now[0])):
            notch(self.area.viewport())
            ticker = scroll.ticker
            moves, values = [], [self.bar.value()]
            while scroll.ticker is ticker and now[0] < 2000:
                now[0] += period
                scroll._step(ticker)
                values.append(self.bar.value())
            self.assertEqual(values[-1], 60, "lands on the target")
            still = longest = 0
            for before, after in zip(values, values[1:]):
                still = still + 1 if before == after else 0
                longest = max(longest, still)
            self.assertLessEqual(longest, 2, f"the page stood still {longest} refreshes mid-glide: {values}")
            self.assertLessEqual(len(values) * period, theme.duration("scroll") + 4 * period, "no longer than a glide")


if __name__ == "__main__":
    unittest.main()


class EveryRefreshTests(unittest.TestCase):
    def test_a_glide_steps_every_refresh_on_an_opaque_page(self):
        """The pages are opaque since 16 Dec, so a scroll step is cheap: the glide is not a big-area motion
        that waits for every second or third refresh."""
        import inspect
        from sharever_connect.theme import SmoothScroll
        source = inspect.getsource(SmoothScroll.glide)
        self.assertIn("ClockAnimation(self)", source)
        self.assertNotIn("big=True", source)


class EndOfPageTests(SmoothScrollTests):
    """build13 (the owner: fast scrolling jumps): a notch at the end while a glide still heads there went on to
    Qt's own wheel scrolling, which put the bar at the end, and the glide's next step pulled it back."""

    def test_a_notch_at_the_end_during_a_glide_is_kept(self):
        self.bar.setValue(self.bar.maximum() - 100)
        self.scroll.stop()
        self.assertTrue(notch(self.area.viewport(), 3))   # heads for the end (clamped)
        self.assertEqual(self.scroll.target, float(self.bar.maximum()))
        before = self.bar.value()
        self.assertTrue(notch(self.area.viewport()), "kept: the glide is still going")
        self.assertEqual(self.bar.value(), before, "nothing jumped ahead of the glide")

    def test_at_rest_at_the_end_a_notch_goes_on(self):
        self.bar.setValue(self.bar.maximum())
        self.scroll.stop()
        self.assertFalse(self.scroll.eventFilter(self.area.viewport(), self.wheel()))

    def wheel(self):
        point = QPointF(10, 10)
        return QWheelEvent(point, point, QPoint(0, 0), QPoint(0, -120), Qt.MouseButton.NoButton,
                           Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
