"""Settings' pages and New world's steps slide in (build14 polish): a short slide and fade on the display clock,
mirrored on the way back. The real widgets swap at once, so a click during the slide reaches the destination,
and the last frame is exactly the real page, so the hand-over changes no pixel."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt

from sharever_connect import components
from sharever_connect.frame_clock import ClockAnimation
from sharever_connect.views.common import SETTINGS
from tests import test_ui


class SwapSlideTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def window(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.tour.hide()
        window.resize(1360, 900)
        window.show()
        for _ in range(6):
            self.app.processEvents()
        return window

    def settle(self, ms=400):
        from PySide6.QtCore import QEventLoop, QTimer
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def test_a_settings_page_slides_in_and_back_out_mirrored(self):
        window = self.window()
        window.open_view(SETTINGS)
        self.settle()
        view = window.views[SETTINGS]
        key = next(iter(view.section_pages))
        view.open_section(key)
        slide = components.SwapSlide.of(view.pages)
        self.assertTrue(slide.running, "opening a page slides it in")
        self.assertIsInstance(slide.animation, ClockAnimation)
        self.assertTrue(slide.animation.big, "it covers much of the page: paced as big motion")
        self.assertGreater(slide.shift, 0, "in from the right")
        self.assertTrue(slide.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertIs(view.pages.currentWidget(), view.section_pages[key], "the real page is there at once")
        self.settle()
        self.assertFalse(slide.running)
        self.assertTrue(slide.isHidden())
        view.close_section()
        self.assertTrue(slide.running)
        self.assertLess(slide.shift, 0, "back out the other way")
        self.settle()
        self.assertFalse(slide.running)

    def test_a_click_during_the_slide_reaches_the_arriving_page(self):
        window = self.window()
        window.open_view(SETTINGS)
        self.settle()
        view = window.views[SETTINGS]
        view.open_section(next(iter(view.section_pages)))
        slide = components.SwapSlide.of(view.pages)
        self.assertTrue(slide.running)
        page = view.pages.currentWidget()
        point = page.mapTo(window, QPoint(page.width() // 2, 10))
        under = window.childAt(point)
        self.assertIsNotNone(under)
        self.assertIsNot(under, slide)
        self.assertTrue(page is under or page.isAncestorOf(under), "the click lands on the arriving page")

    def test_the_press_only_takes_the_ground_and_the_next_turn_the_page(self):
        """My game's page at 4K: both pictures in the press held it close to 50 ms (25 Dec)."""
        window = self.window()
        window.open_view(SETTINGS)
        self.settle()
        view = window.views[SETTINGS]
        view.open_section(next(iter(view.section_pages)))
        slide = components.SwapSlide.of(view.pages)
        self.assertTrue(slide.running)
        self.assertFalse(slide.isHidden(), "the page never shows whole before it slides")
        self.assertIsNotNone(slide.ground)
        self.assertIsNone(slide.shot, "drawn in the press")
        first = slide.grab().toImage()
        self.assertEqual(first.pixel(9, 9), slide.ground.pixel(9, 9))
        self.app.processEvents()
        self.assertIsNotNone(slide.shot)
        self.assertEqual(slide.animation.state(), ClockAnimation.State.Running)
        view.close_section()   # and back before the page was drawn: nothing is left over it
        slide.end()
        self.app.processEvents()
        self.assertFalse(slide.running)
        self.assertTrue(slide.isHidden())

    def test_the_last_frame_is_the_real_page(self):
        window = self.window()
        window.open_view(SETTINGS)
        self.settle()
        view = window.views[SETTINGS]
        view.open_section(next(iter(view.section_pages)))
        slide = components.SwapSlide.of(view.pages)
        self.assertTrue(slide.running)
        self.assertGreater(slide.shift, 0, "the next step comes in from the right")
        self.app.processEvents()   # the page's picture is taken one turn after the press
        self.assertIsNotNone(slide.shot)
        slide.animation.stop()
        slide.value = 1.0
        last = slide.grab().toImage()
        area = slide.geometry()
        slide.end()
        self.app.processEvents()
        real = window.centralWidget().grab(area).toImage()
        self.assertEqual(last.size(), real.size())
        # The arriving part is drawn over transparency and then laid on the ground, so a channel can round one
        # step apart from the window's own drawing; anything shifted or missing differs far more than that.
        worst = 0
        for y in range(0, last.height(), 3):
            for x in range(0, last.width(), 3):
                a, b = last.pixel(x, y), real.pixel(x, y)
                worst = max(worst, *(abs(((a >> s) & 255) - ((b >> s) & 255)) for s in (0, 8, 16)))
        self.assertLessEqual(worst, 2, "the slide's last frame differs from the real step")
        view.close_section()
        self.assertLess(slide.shift, 0, "the step before comes in from the left")

    def test_no_slide_when_motion_is_reduced(self):
        window = self.window()
        window.open_view(SETTINGS)
        self.settle()
        view = window.views[SETTINGS]
        with patch.object(components, "reduces_motion", return_value=True):
            view.open_section(next(iter(view.section_pages)))
        self.assertFalse(components.SwapSlide.of(view.pages).running)

    def test_a_scroll_during_the_slide_ends_it(self):
        window = self.window()
        window.open_view(SETTINGS)
        self.settle()
        view = window.views[SETTINGS]
        view.open_section(next(iter(view.section_pages)))
        slide = components.SwapSlide.of(view.pages)
        self.assertTrue(slide.running)
        view.pages.move(view.pages.pos() + QPoint(0, -40))   # what a scroll does to it
        slide._step(0.5)
        self.assertFalse(slide.running)
        self.assertTrue(slide.isHidden())


    def test_a_fold_opened_during_the_slide_ends_it(self):
        """Gate b32: a group opened while its page slid in folded under the slide's stale picture."""
        from sharever_connect.components import FoldCard
        from sharever_connect.views.setting_rows import OpenCard
        window = self.window()
        window.open_view(SETTINGS)
        self.settle()
        view = window.views[SETTINGS]
        window.resize(1360, 1400)   # the groups that fold are under the tiles
        self.settle()
        view.open_section("worlds")
        slide = components.SwapSlide.of(view.pages)
        self.assertTrue(slide.running)
        group = next(g for g in view.findChildren(FoldCard) if g.isVisible() and not isinstance(g, OpenCard))
        group.header.clicked.emit()
        self.assertFalse(slide.running, "the real page shows the fold")
        self.assertTrue(slide.isHidden())


if __name__ == "__main__":
    unittest.main()
