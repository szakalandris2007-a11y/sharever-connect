"""The sidebar folds to icons and back (build13, András: "like Mossort, with an animation"), and the choice is
kept; while it folds the open page is a still picture, laid out once at the end. A world card's picture keeps
its words below it at any width (the fold widened the cards under their old height)."""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from sharever_connect.local import Preferences, PreferencesStore
from sharever_connect.views.common import WORLDS
from tests import test_ui


class SidebarFoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        self.screens = screens
        self.window = screens.make(test_ui.IDLE)
        self.window.guide.close_guide()
        self.window.resize(1360, 900)
        self.window.show()
        self.settle(0.3)

    def settle(self, seconds=0.5):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()

    def test_folding_shows_icons_only_and_is_remembered(self):
        window = self.window
        self.assertEqual(window.sidebar.width(), 280)
        self.assertEqual(window.fold_button.label, "Collapse")
        window.toggle_sidebar()
        self.assertIsNotNone(window.fold_cover, "the page is a picture while it folds")
        self.settle(0.6)
        self.assertEqual(window.sidebar.width(), 68)
        self.assertIsNone(window.fold_cover)
        self.assertTrue(window.stack.updatesEnabled())
        self.assertTrue(all(button.compact for button in window.nav.values()))
        self.assertFalse(window.account_title.isVisible())
        self.assertEqual(window.fold_button.label, "Expand")
        self.assertTrue(window.preferences.sidebar_collapsed)
        stored = PreferencesStore(window.store.path).load() if hasattr(window.store, "path") else None
        if stored is not None:
            self.assertTrue(stored.sidebar_collapsed, "kept for the next start")
        window.toggle_sidebar()
        self.settle(0.6)
        self.assertEqual(window.sidebar.width(), 280)
        self.assertFalse(any(button.compact for button in window.nav.values()))
        self.assertFalse(window.preferences.sidebar_collapsed)

    def test_the_page_takes_the_room_after_the_fold(self):
        window = self.window
        before = window.stack.width()
        window.toggle_sidebar()
        self.settle(0.6)
        self.assertEqual(window.stack.width(), before + 280 - 68)
        self.assertEqual(window.stack.maximumWidth(), 16777215, "the page's width is free again")

    def test_a_narrow_window_is_icons_only_with_no_fold_button(self):
        window = self.window
        window.resize(900, 700)
        self.settle(0.6)
        self.assertEqual(window.sidebar.width(), 68)
        self.assertTrue(window.fold_button.isHidden())
        window.toggle_sidebar()
        self.assertFalse(window.preferences.sidebar_collapsed, "nothing to fold in a narrow window")

    def test_there_is_no_fold_shortcut(self):
        from PySide6.QtGui import QShortcut
        keys = {shortcut.key().toString() for shortcut in self.window.findChildren(QShortcut)}
        self.assertNotIn("Ctrl+B", keys)
        self.assertNotIn("Ctrl+B", self.window.fold_button.toolTip())

    def test_the_window_never_gets_smaller_than_it_opens(self):
        window = self.window
        window.lock_minimum((0, 0, 2560, 1400))
        self.assertEqual((window.minimumWidth(), window.minimumHeight()), (1360, 900))
        window.resize(1000, 700)
        self.assertEqual((window.width(), window.height()), (1360, 900))
        window.lock_minimum((0, 0, 1366, 728))   # a small laptop: its work area is the floor
        self.assertEqual((window.minimumWidth(), window.minimumHeight()), (1360, 728))
        window.lock_minimum((0, 0, 1024, 600))   # never below the old floor, 800 x 600
        self.assertEqual((window.minimumWidth(), window.minimumHeight()), (1024, 600))
        window.setMinimumSize(800, 600)

    def test_a_folded_item_glides_its_icon_to_the_middle(self):
        button = self.window.nav[WORLDS]
        button.set_fold(0.5)
        self.assertFalse(button.compact)
        button.set_fold(1.0)
        self.assertTrue(button.compact)
        button.set_fold(0.0)

    def test_world_cards_keep_their_words_below_the_picture_at_any_width(self):
        from sharever_connect.components import Emblem
        window = self.window
        window.open_view(WORLDS)
        self.settle(0.6)
        for width in (1572, 1360, 1900):
            window.resize(width, 900)
            self.settle(0.5)
            bands = [e for e in window.views[WORLDS].findChildren(Emblem) if e.band and e.isVisible()]
            self.assertTrue(bands)
            for band in bands:
                card = band.parentWidget()
                bottom = band.mapTo(card, QPoint(0, band.height())).y()
                self.assertEqual(band.height(), band.heightForWidth(band.width()), f"at {width}")
                self.assertLessEqual(bottom + card.layout().spacing(), card.height(), f"at {width}")
                words = card.layout().itemAt(1).geometry()
                self.assertGreaterEqual(words.top(), bottom, f"the words start under the picture at {width}")


if __name__ == "__main__":
    unittest.main()
