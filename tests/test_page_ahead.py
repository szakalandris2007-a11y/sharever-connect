"""First visits start their fade at once (build9 follow-up): pages are shown ahead at idle, the leaving page's
picture comes from the screen, and a world list that arrives during the fade is laid out after it."""

import unittest
from unittest.mock import patch

from sharever_connect.views.common import HOME, SETTINGS, WORLDS
from tests.test_settings_crash import Base


class PageAheadTests(Base):
    def test_showing_a_page_ahead_leaves_the_screen_and_focus_as_they_were(self):
        window = self.window()
        changes = []
        window.stack.currentChanged.connect(changes.append)
        before = window.stack.currentIndex()
        window.show_ahead(SETTINGS)
        self.assertEqual(window.stack.currentIndex(), before)
        self.assertEqual(changes, [])
        self.assertTrue(window.stack.widget(before).isVisible())
        window.hide()

    def test_a_page_inside_settings_is_shown_ahead_and_nothing_is_left_open(self):
        """0.5.6: My game's first visit cost 53 ms in the press."""
        window = self.window()
        view = window.views[SETTINGS]
        changes, drawn = [], []
        window.stack.currentChanged.connect(changes.append)
        with patch.object(window.page_enter, "picture", lambda page: drawn.append(view.pages.currentWidget())):
            for key in view.AHEAD:
                window.show_part_ahead(SETTINGS, key)
        self.assertEqual(drawn, [view.section_pages[key] for key in view.AHEAD])
        self.assertEqual((changes, view.section, view.pages.currentWidget()), ([], None, view.home))
        self.assertTrue(view.home.isVisibleTo(view))
        window.open_view(SETTINGS)
        window.page_enter.tween.finish()
        with patch.object(window, "show_ahead") as again:   # Settings is on screen: never under the player's eyes
            window.show_part_ahead(SETTINGS, "game")
        again.assert_not_called()
        self.assertIs(view.pages.currentWidget(), view.home)
        window.hide()

    def test_not_while_a_fade_runs(self):
        window = self.window()
        window.open_view(SETTINGS)
        self.assertTrue(window.page_enter.running)
        with patch.object(window.page_enter, "picture") as picture:
            window.show_ahead(WORLDS)
        picture.assert_not_called()
        window.hide()

    def test_a_list_arriving_during_the_fade_is_laid_out_after_it(self):
        window = self.window()
        window.open_view(WORLDS)
        view = window.views[WORLDS]
        self.assertTrue(window.page_enter.running)
        with patch.object(view, "refresh") as refresh:
            view.web_changed()
            refresh.assert_not_called()
            window.page_enter.tween.finish()
            refresh.assert_called_once()
        window.hide()

    def test_the_leaving_picture_is_copied_from_the_screen_when_it_can_be(self):
        window = self.window()
        window.open_view(HOME)
        window.page_enter.tween.finish()
        self.pump(3)
        enter = window.page_enter
        column = enter.column_of(window.stack.currentWidget())
        picture = enter.on_screen(column)
        if picture is None:
            self.skipTest("this platform's backing store is not an image")
        ratio = window.devicePixelRatioF()
        self.assertEqual(picture.width(), round(column.width() * ratio))
        window.hide()


if __name__ == "__main__":
    unittest.main()
