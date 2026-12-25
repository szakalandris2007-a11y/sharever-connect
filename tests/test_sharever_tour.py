"""The Sharever tour (build13 plan): Sharever from A to Z over the real controls, across pages; offered once on
the first launch, resumable where it was left, Esc or Skip closes it, and Home's band collapses once it's done."""
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from sharever_connect.views.common import FRIENDS, HELP, HOME, SETTINGS, SUPPORT, WORLDS
from sharever_connect.views.tour import HALO, STEPS, TITLE, target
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
        for key in ("welcome", "how", "server", "private", "your-pc", "ready", "worlds", "new-world", "friends", "mods",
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

    def test_whats_coming_folded_is_lit_alone(self):
        """24 Dec walk: folded, the frame went on over the empty room under it, as tall as Get ready to play."""
        window = self.window_with_tour()
        window.tour.close_tour()
        window.open_view(HOME)
        roadmap = window.views[HOME].roadmap
        for expanded in (True, False):
            roadmap.set_expanded(expanded, animate=False)
            for _ in range(4):
                self.app.processEvents()
            window.tour.open([step.key for step in STEPS].index("later"))
            for _ in range(4):
                self.app.processEvents()
            lit, card = window.tour.goal(), roadmap.fold
            self.assertAlmostEqual(lit.width(), card.width() + 2 * HALO, delta=1)
            self.assertLessEqual(lit.height(), card.height() + 2 * HALO + 1)
            window.tour.close_tour()
        self.assertLess(roadmap.fold.height(), 120)

    def test_in_a_small_window_the_card_hides_least_of_what_is_lit(self):
        """24 Dec walk: with no room beside the light the card stood over the middle of it, on the very words."""
        window = self.window_with_tour()
        window.setMinimumSize(700, 350)
        window.resize(966, 527)
        for _ in range(4):
            self.app.processEvents()
        tour = window.tour
        for key in ("welcome", "ready", "later"):
            with self.subTest(key):
                tour.open([step.key for step in STEPS].index(key))
                for _ in range(4):
                    self.app.processEvents()
                card, area = tour.card.geometry(), tour.rect()
                self.assertTrue(area.contains(card))
                here = tour.hidden_by((card.left(), card.top()), card.width(), card.height())
                middle = tour.hidden_by(((area.width() - card.width()) / 2, card.top()), card.width(), card.height())
                if here[0] or here[1]:   # beside the light it hides nothing at all
                    self.assertLess(here, middle)
                self.assertLess(here[1], tour.light.width() * tour.light.height() / 2, "most of it can be seen")
                if key in ("welcome", "later"):
                    self.assertEqual(here[0], 0, "never over the lit words and buttons: the page scrolls a little")

    def test_the_account_is_never_cut_in_a_short_window(self):
        """24 Dec walk: 7 px of the account at the sidebar's foot were outside a 966 x 527 window (a small laptop
        at 150 %)."""
        window = self.window_with_tour()
        window.tour.close_tour()
        window.setMinimumSize(700, 350)
        for height in (527, 560, 600, 680, 900, 527):
            with self.subTest(height):
                window.resize(966, height)
                for _ in range(4):
                    self.app.processEvents()
                rows = [*window.nav.values(), window.fold_button, window.account]
                self.assertLessEqual(window.account.geometry().bottom(), window.sidebar.height() - 4)
                for above, below in zip(rows, rows[1:]):
                    self.assertLessEqual(above.geometry().bottom(), below.geometry().top(), "no two rows overlap")
        window.resize(1360, 900)
        for _ in range(4):
            self.app.processEvents()
        gap = window.nav[WORLDS].y() - window.nav[HOME].y()
        self.assertEqual(gap, 58, "Mossort's own pitch where there is room")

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

    def test_homes_tour_card_keeps_its_words_together_and_everything_in_its_middle(self):
        window = self.window_with_tour()
        window.tour.close_tour()
        window.open_view(HOME)
        home = window.views[HOME]
        window.resize(1360, 900)
        for _ in range(6):
            self.app.processEvents()

        def middle(first, last=None):
            top = first.mapTo(home.tour, first.rect().topLeft()).y()
            last = last or first
            return (top + last.mapTo(home.tour, last.rect().bottomLeft()).y()) / 2

        title = home.tour_title
        self.assertFalse(home.tour_line.isVisible(), "no explaining line under it (25 Dec)")
        for what in (home.tour_icon, home.tour_stops, home.tour_button):
            self.assertAlmostEqual(middle(what), middle(title), delta=2)

    def test_home_keeps_the_tour_card_once_done(self):
        window = self.window_with_tour()
        window.tour.close_tour()
        home = window.views[HOME]
        window.open_view(HOME)
        self.assertTrue(home.tour_button.isVisible())
        self.assertEqual((home.tour_title.text(), home.tour_button.text()), ("Take the Sharever tour", "Start the tour"))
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
