"""The Sharever tour (build13 plan): Sharever from A to Z over the real controls, across pages; offered once on
the first launch, resumable where it was left, Esc or Skip closes it, and Home's band collapses once it's done."""
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from sharever_connect.views.common import FRIENDS, HELP, HOME, SETTINGS, SUPPORT, WORLDS
from sharever_connect.views.tour import STEPS, TITLE, target
from tests import test_ui


class TourTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def window_with_tour(self):
        window = self.make(test_ui.IDLE)
        window.resize(1360, 900)
        for _ in range(4):
            self.app.processEvents()
        return window

    def test_offered_once_on_the_first_launch(self):
        window = self.window_with_tour()
        self.assertTrue(window.tour.isVisible(), "the first launch opens the tour")
        self.assertFalse(window.guide.isVisible(), "the tour replaced the setup guide there")
        self.assertTrue(window.ui.tour_offered)
        self.assertFalse(window.tour_wanted(), "never offered on launch again")

    def test_one_short_sentence_a_step_and_every_page(self):
        self.assertEqual(TITLE, "Take the Sharever tour")
        for step in STEPS:
            self.assertLessEqual(len(step.text), 100, step.key)
            self.assertNotIn(". ", step.text, f"{step.key}: one sentence")
            self.assertTrue(step.text.endswith("."), step.key)
        pages = {step.page for step in STEPS}
        self.assertTrue({HOME, WORLDS, FRIENDS, HELP, SETTINGS, SUPPORT} <= pages)
        keys = [step.key for step in STEPS]
        for key in ("welcome", "how", "server", "private", "your-pc", "ready", "worlds", "new-world", "friends", "games",
                    "help", "settings", "support", "later", "done"):
            self.assertIn(key, keys)

    def test_it_walks_the_pages_and_lights_the_real_controls(self):
        window = self.window_with_tour()
        tour = window.tour
        tour.open(0)
        for index, step in enumerate(STEPS):
            self.assertEqual(tour.index, index)
            if step.page is not None:
                self.assertEqual(window.stack.currentIndex(), step.page, step.key)
            widget = target(window, step.key)
            if step.key not in ("server", "your-pc", "done"):   # explained in the middle: no control is it
                self.assertIsNotNone(widget, step.key)
                self.assertTrue(widget.isVisible(), f"{step.key}: the light is on what its words name")
            if widget is not None and widget.isVisible():
                tour.glide.stop()
                tour._moved(tour.goal())
                self.assertFalse(tour.light.isEmpty(), step.key)
                self.assertTrue(tour.rect().contains(tour.card.geometry()), step.key)
                self.assertFalse(tour.card.geometry().intersects(tour.light.toRect().adjusted(4, 4, -4, -4)), step.key)
            tour.next.click()
        self.assertFalse(tour.isVisible())
        self.assertTrue(window.ui.tour_done)
        self.assertEqual(window.ui.tour_step, 0)

    def test_esc_closes_where_it_was_and_it_carries_on_from_there(self):
        window = self.window_with_tour()
        tour = window.tour
        tour.open(0)
        tour.next.click()
        tour.next.click()
        QTest.keyClick(tour, Qt.Key.Key_Escape)
        self.assertFalse(tour.isVisible())
        self.assertEqual(window.ui.tour_step, 2)
        home = window.views[HOME]
        self.assertEqual(home.tour_button.text(), "Continue the tour")
        home.tour_button.click()
        self.assertTrue(tour.isVisible())
        self.assertEqual(tour.index, 2)
        tour.skip.click()
        self.assertFalse(tour.isVisible())
        self.assertFalse(window.ui.tour_done, "Skip closes, it doesn't finish")

    def test_enter_moves_on(self):
        window = self.window_with_tour()
        window.tour.open(0)
        QTest.keyClick(window.tour, Qt.Key.Key_Return)
        self.assertEqual(window.tour.index, 1)

    def test_home_keeps_the_tour_card_once_done(self):
        window = self.window_with_tour()
        window.tour.close_tour()
        home = window.views[HOME]
        window.open_view(HOME)
        self.assertTrue(home.tour_button.isVisible())
        self.assertEqual(home.tour_button.text(), "Take the Sharever tour")
        self.assertTrue(home.connection.isVisible(), "this PC's status stays on Home")
        window.ui.set(tour_done=True, tour_step=0)
        home.refresh()
        self.assertFalse(home.tour_button.isVisible())
        self.assertTrue(home.tour.isVisible() and home.tour.objectName() == "card", "the card stays (20 Dec)")
        self.assertEqual((home.tour_title.text(), home.tour_again.text()), ("Sharever tour", "Take the tour again"))
        self.assertEqual(home.tour_stops.count.text(), "All 15 steps seen")
        self.assertTrue(all(tile.property("lit") for tile, _glyph in home.tour_stops.tiles.values()))
        self.assertTrue(home.tour_again.isVisible())
        self.assertTrue(home.connection.isVisible())
        home.tour_again.click()
        self.assertTrue(window.tour.isVisible())
        self.assertEqual(window.tour.index, 0)

    def test_help_takes_the_same_tour(self):
        window = self.window_with_tour()
        window.tour.close_tour()
        window.open_view(HELP)
        window.views[HELP].open_guide("tour")
        self.assertTrue(window.tour.isVisible())
        self.assertEqual(window.tour.index, 0)

    def test_home_has_no_how_it_works_or_good_to_know(self):
        window = self.window_with_tour()
        home = window.views[HOME]
        from PySide6.QtWidgets import QLabel
        texts = {w.text() for w in home.findChildren(QLabel)}
        self.assertNotIn("How it works", texts)
        self.assertNotIn("Good to know", texts)


if __name__ == "__main__":
    unittest.main()


class TourGlideTests(test_ui.ScreenTests):
    """The light glides at the screen's refresh rate and repaints only around itself (build14 audit: it stepped
    60 times a second on Qt's timer, and every step repainted the whole layer over the window)."""
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_a_glide_step_repaints_only_where_the_light_was_and_is(self):
        from unittest.mock import patch
        from PySide6.QtCore import QRectF
        from sharever_connect.frame_clock import ClockAnimation
        window = self.make(test_ui.IDLE)
        window.resize(1360, 900)
        tour = window.tour
        tour.open(0)
        self.assertIsInstance(tour.glide, ClockAnimation)
        self.assertFalse(tour.glide.big, "each step is small: it may step every refresh")
        tour.glide.stop()
        tour._moved(QRectF(100, 100, 200, 60))
        with patch.object(type(tour), "update") as update:
            tour._moved(QRectF(110, 104, 200, 60))
        update.assert_called_once()
        (area,), _ = update.call_args
        self.assertTrue(area.contains(100, 100) and area.contains(309, 163))
        self.assertLess(area.width() * area.height(), tour.width() * tour.height() // 20)
