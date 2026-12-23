"""The Mossort shell (redesign plan steps 1 and 2): the window's size rule, the curves, and the shell's motion
checked frame by frame.

Each motion test stops the run, steps it 16 ms at a time (one 60 Hz frame) and checks every frame: it only
moves one way, no frame jumps, it lands exactly where it was heading, and no frame costs more than 20 ms
to lay out and paint.
"""
import time
import unittest
from dataclasses import fields

from PySide6.QtCore import QPointF, QVariantAnimation
from PySide6.QtGui import QEnterEvent

from sharever_connect import theme
from sharever_connect.local import Preferences, valid_preference
from sharever_connect.views.common import HOME, SETTINGS, WORLDS
from sharever_connect.window import opening_geometry
from tests import test_ui

FRAME_MS = 16
FRAME_BUDGET_S = 0.020


class WindowRuleTests(unittest.TestCase):
    """Connect always opens at 1360 x 900, made to fit the screen, never below 800 x 600; nothing is stored."""

    def test_opens_at_the_default_size_centred(self):
        self.assertEqual(opening_geometry((1360, 900), (800, 600), (0, 0, 1920, 1040)), (280, 70, 1360, 900))

    def test_a_small_screen_keeps_some_desktop_around_the_window(self):
        self.assertEqual(opening_geometry((1360, 900), (800, 600), (0, 0, 1280, 680)), (64, 34, 1152, 612))
        self.assertEqual(opening_geometry((1360, 900), (800, 600), (0, 0, 700, 500)), (0, 0, 700, 500))

    def test_the_whole_window_with_its_title_bar_fits_every_screen(self):
        """23 Dec: on a 1080p laptop at 125% the title bar opened above the screen's top edge, so Minimize and
        Close were out of reach. Work areas in Qt's pixels (screen / scaling, minus a 48 px taskbar)."""
        frame = (8, 31, 8, 8)
        areas = {"1080p 100%": (0, 0, 1920, 1032), "1080p 125%": (0, 0, 1536, 816), "1080p 150%": (0, 0, 1280, 672),
                 "1080p 175%": (0, 0, 1097, 569), "1366x768": (0, 0, 1366, 720), "1280x720": (0, 0, 1280, 672),
                 "1366x768 125%": (0, 0, 1093, 566), "1440p": (0, 0, 2560, 1392), "4K 150%": (0, 0, 2560, 1392),
                 "taskbar on top": (0, 48, 1536, 816), "taskbar left": (62, 0, 1474, 864),
                 "second screen, left and above": (-1536, -300, 1536, 816)}
        for name, area in areas.items():
            for around in (frame, (0, 0, 0, 0)):   # Windows' title bar, and Connect's own
                with self.subTest(name, frame=around):
                    x, y, width, height = opening_geometry((1360, 900), (800, 600), area, around)
                    left, top = x - around[0], y - around[1]
                    right, bottom = x + width + around[2], y + height + around[3]
                    self.assertGreaterEqual((left, top), (area[0], area[1]))
                    self.assertGreaterEqual(top, area[1], "the title bar is on the screen")
                    self.assertLessEqual(right, area[0] + area[2])
                    self.assertLessEqual(bottom, area[1] + area[3])
                    self.assertLessEqual(abs((left - area[0]) - (area[0] + area[2] - right)), 1, "centred")
                    if min(area[2] * 0.9 - 16, area[3] * 0.9 - 39) >= 600 and area[2] * 0.9 - 16 >= 800:
                        self.assertGreaterEqual(height, 600)
                        self.assertGreaterEqual(width, 800)
        for name in ("1080p 100%", "1440p", "4K 150%"):
            self.assertEqual(opening_geometry((1360, 900), (800, 600), areas[name], frame)[2:], (1360, 900), name)
        self.assertLess(opening_geometry((1360, 900), (800, 600), areas["1080p 125%"], frame)[3], 816 * 0.9)

    def test_windows_says_how_big_its_frame_is(self):
        from sharever_connect.window import native_frame
        for scale in (1.0, 1.25, 1.5, 2.0):
            left, top, right, bottom = native_frame(scale)
            self.assertTrue(20 <= top <= 48 and 0 < left < 20 and left == right and 0 < bottom < 20, (scale, top))

    def test_follows_the_work_area_offset(self):
        self.assertEqual(opening_geometry((1360, 900), (800, 600), (1920, 40, 2560, 1400)),
                         (1920 + 600, 40 + 250, 1360, 900))

    def test_without_a_screen_it_keeps_the_default(self):
        self.assertEqual(opening_geometry((1360, 900), (800, 600)), (0, 0, 1360, 900))

    def test_the_place_is_not_remembered(self):
        self.assertNotIn("window", {field.name for field in fields(Preferences)})
        self.assertFalse(valid_preference("window", (0, 0, 1360, 900, 0)))

    def test_tokens(self):
        desktop = theme.TOKENS["desktop"]
        self.assertEqual((desktop["defaultWindow"], desktop["minimumWindow"]), ([1360, 900], [800, 600]))


class CurveTests(unittest.TestCase):
    def test_soft_ease_is_mossorts_curve(self):
        curve = theme.soft_ease()
        # cubic-bezier(0.25, 0.1, 0.25, 1) ("ease"): known points, to two decimals.
        for x, y in ((0.25, 0.41), (0.5, 0.80), (0.75, 0.96)):
            self.assertAlmostEqual(curve.valueForProgress(x), y, delta=0.01)
        self.assertEqual((curve.valueForProgress(0), curve.valueForProgress(1)), (0, 1))

    def test_close_ease_speeds_up(self):
        curve = theme.close_ease()
        self.assertLess(curve.valueForProgress(0.5), 0.35)
        self.assertEqual(curve.valueForProgress(1), 1)

    def test_durations(self):
        self.assertEqual(theme.MS["pill"], 300)
        self.assertEqual(theme.MS["page"], 280)   # Mossort 400ba96: a cross-fade, no movement
        self.assertEqual(theme.MS["press"], 220)
        self.assertEqual(theme.PAGE_SLIDE, 0)


class ShellMotionTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def pump(self, times=4):
        for _ in range(times):
            self.app.processEvents()

    def window(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.open_view(HOME)
        theme_tween_finish(window)
        self.pump(6)
        return window

    def step(self, tween, measure):
        """Step ``tween``'s run frame by frame; (values per frame, slowest frame in seconds)."""
        animation = tween.animation
        self.assertIsNotNone(animation, "it should animate")
        animation.pause()
        self.pump(1)
        seen, slowest = [measure()], 0.0
        while tween.animation is animation and animation.state() != QVariantAnimation.State.Stopped:
            started = time.perf_counter()
            animation.setCurrentTime(min(animation.currentTime() + FRAME_MS, animation.duration()))
            self.pump(1)
            slowest = max(slowest, time.perf_counter() - started)
            seen.append(measure())
        self.pump(2)
        seen.append(measure())
        return seen, slowest

    def column_run(self, enter, limit_s=3.0):
        """Run the column fade on the clock to its end; (phase and value per frame, slowest frame in seconds)."""
        seen, slowest, last = [], 0.0, time.perf_counter()
        ended = last + limit_s
        while enter.running and time.perf_counter() < ended:
            self.app.processEvents()
            now = time.perf_counter()
            slowest = max(slowest, now - last)
            last = now
            seen.append((enter.phase, enter.tween.value))
        self.pump(2)
        return seen, slowest

    def fade_through(self, seen, name):
        """The old column goes (at once, as Mossort does it, or fading out when COLUMN_OUT_MS is set), then the new
        one fades in: never both at once, the old column only falling and the new one only rising."""
        phases = [phase for phase, _ in seen]
        order = [p for i, p in enumerate(phases) if i == 0 or phases[i - 1] != p]
        expected = ["out", "in"] if theme.COLUMN_OUT_MS > 0 else ["in"]
        self.assertEqual([p for p in order if p in ("out", "in")], expected, f"{name}: {order}")
        out = [value for phase, value in seen if phase == "out"]
        rising = [value for phase, value in seen if phase in ("in", "uncover")]
        self.assertTrue(all(b <= a + 1e-6 for a, b in zip(out, out[1:])), f"{name}: the old column came back")
        self.assertTrue(all(b >= a - 1e-6 for a, b in zip(rising, rising[1:])), f"{name}: the new column dipped")
        self.assertGreaterEqual(rising[-1], 0.999)

    def smooth(self, values, name):
        distance = abs(values[-1] - values[0])
        self.assertGreater(distance, 0, name)
        steps = [b - a for a, b in zip(values, values[1:])]
        rising = values[-1] > values[0]
        for step in steps:
            self.assertTrue(step >= 0 if rising else step <= 0, f"{name}: went back {values}")
        limit = distance * 0.16 + 2   # the 300 ms soft curve's fastest frame is ~9 % of the way
        for step in steps:
            self.assertLessEqual(abs(step), limit, f"{name}: a frame jumped {step}: {values}")
        self.assertLessEqual(abs(steps[-1]), limit / 2, f"{name}: it snapped at the end {values}")

    def test_the_pill_glides_to_the_open_page(self):
        window = self.window()
        pill = window.pill
        self.assertEqual(pill.geometry(), window.nav[HOME].geometry())
        for page in (WORLDS, SETTINGS, HOME):
            window.nav[page].click()
            seen, slowest = self.step(pill.tween, lambda: pill.y())
            self.smooth(seen, f"pill to {page}")
            self.assertEqual(pill.geometry(), window.nav[page].geometry())
            self.assertLess(slowest, FRAME_BUDGET_S, f"a pill frame took {slowest * 1000:.1f} ms")

    def test_a_second_click_turns_the_pill_where_it_is(self):
        window = self.window()
        pill = window.pill
        window.nav[SETTINGS].click()
        pill.tween.animation.pause()
        pill.tween.animation.setCurrentTime(120)
        self.pump(1)
        midway = pill.y()
        window.nav[WORLDS].click()
        self.assertEqual(pill.start.y(), midway, "it should start from where it is, not jump back")
        pill.tween.finish()
        self.assertEqual(pill.geometry(), window.nav[WORLDS].geometry())

    def test_a_page_fades_through_on_its_column_only(self):
        window = self.window()
        enter = window.page_enter
        window.nav[SETTINGS].click()
        self.assertTrue(enter.isVisible())
        self.assertIsNotNone(enter.old, "it fades out from the column on screen")
        self.assertEqual(enter.old.size(), enter.shot.size())
        from PySide6.QtCore import QRect
        stack = QRect(window.stack.mapTo(enter.parentWidget(), window.stack.rect().topLeft()), window.stack.size())
        self.assertTrue(stack.contains(enter.geometry()), "only the column, inside the page area")
        self.assertLess(enter.width(), stack.width(), "the sidebar side and the margins aren't repainted")
        seen, slowest = self.column_run(enter)
        self.fade_through(seen, "page fade")
        self.assertFalse(enter.isVisible(), "the picture should give way to the real page")
        self.assertIsNone(enter.shot)
        self.assertIsNone(enter.old)
        self.assertLess(slowest, FRAME_BUDGET_S, f"a page frame took {slowest * 1000:.1f} ms")

    def test_buttons_fade_their_colours(self):
        window = self.window()
        button = window.more_button
        self.assertIsInstance(button, theme.SoftButton)
        centre = QPointF(button.width() / 2, button.height() / 2)
        button.enterEvent(QEnterEvent(centre, centre, button.mapToGlobal(centre)))
        seen, _ = self.step(button.hover, lambda: button.hover.value)
        self.smooth([round(value * 1000) for value in seen], "hover")
        self.assertEqual(seen[-1], 1.0)

    def test_the_sidebar_never_changes_shape(self):
        """Design review: no item comes and goes (Hosting's did, moving everything 58 px). Worlds wears "Live"
        and stays selected while the live view is open; the live view goes back to Worlds."""
        from sharever_connect.views.common import HOSTING
        window = self.window()
        self.assertNotIn(HOSTING, window.nav)
        self.assertEqual(window.nav[WORLDS].tag_text(), "Live")
        before = [control.y() for control in window.nav.values()]
        window.open_view(HOSTING)
        window.pill.tween.finish()
        self.pump(4)
        self.assertEqual([control.y() for control in window.nav.values()], before)
        self.assertTrue(window.nav[WORLDS].isChecked())
        self.assertEqual(window.pill.geometry(), window.nav[WORLDS].geometry())
        window.views[HOSTING].back.click()
        self.assertEqual(window.stack.currentIndex(), WORLDS)

    def test_review_details(self):
        window = self.window()
        self.assertEqual(window.search_field.objectName(), "topSearch")   # a real field (round 2)
        self.assertFalse(window.search_field.hasFocus())          # nothing has the focus at start
        self.assertEqual(window.account_dot.width(), 8)            # an 8 px dot, no avatar
        self.assertEqual(window.account_detail.text(), "Online")
        self.assertEqual(window.wordmark.text(), "sharever.")

    def test_reduced_motion_is_instant(self):
        window = self.window()
        from unittest.mock import patch
        with patch("sharever_connect.components.reduces_motion", return_value=True):
            window.nav[WORLDS].click()
            self.assertFalse(window.pill.running)
            self.assertEqual(window.pill.geometry(), window.nav[WORLDS].geometry())
            self.assertFalse(window.page_enter.isVisible())


def theme_tween_finish(window):
    window.pill.tween.finish()
    window.page_enter.tween.finish()


if __name__ == "__main__":
    unittest.main()
