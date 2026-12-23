"""A wheel turned right after a page change (build12, the owner: a ghost and a jump while scrolling fast). The
page scrolled under the fade's still picture of it, and the hand-over at the end jumped. Now the real page
shows from the first scroll, under the backdrop's fading picture of the column."""
import time
import unittest

from PySide6.QtCore import Qt

from sharever_connect.views.common import HOME, WORLDS
from tests import test_map_art_frames as T


class FadeScrollTests(T.MapArtFrameTests):
    locals().update({n: None for n in dir(T.MapArtFrameTests) if n.startswith("test_")})

    def test_a_scroll_during_the_fade_shows_the_real_page(self):
        window = self.worlds_window((1360, 900))
        window.open_view(WORLDS)
        fade = window.page_enter
        self.assertTrue(fade.running)
        self.assertEqual(fade.mode, "pictures")
        bar = window.stack.currentWidget().verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.value() + 40)
        self.assertEqual(fade.mode, "cover", "the real page shows from the first scroll")
        self.assertIsNone(fade.shot, "no picture of the page stays up")
        self.assertFalse(fade.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent))
        self.assertTrue(fade.running, "the fade itself goes on, from where it is")
        ended = time.perf_counter() + 2.0
        while fade.running and time.perf_counter() < ended:
            self.pump(1)
        self.assertFalse(fade.running)
        self.assertIsNone(fade.watched_bar)

    def test_a_fade_with_no_scroll_still_uses_its_pictures(self):
        window = self.worlds_window((1360, 900))
        window.open_view(HOME)
        window.page_enter.tween.finish()
        window.open_view(WORLDS)
        self.assertEqual(window.page_enter.mode, "pictures")
        window.page_enter.tween.finish()


if __name__ == "__main__":
    unittest.main()
