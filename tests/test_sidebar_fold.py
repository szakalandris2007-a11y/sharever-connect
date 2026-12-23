"""The sidebar folds to icons and back (build13, the owner: "like Mossort, with an animation"), and the choice is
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

    def settle_fold(self):
        """Until the fold has really ended (a loaded machine can take longer than its 220 ms), then a beat."""
        end = time.perf_counter() + 10
        while time.perf_counter() < end and (self.window.fold_cover is not None
                                             or self.window.sidebar.width() not in (68, 280)):
            self.app.processEvents()
        self.settle(0.1)

    def test_the_connect_badge_stays_when_folded(self):
        # the owner (21 Dec): "the Connect badge disappears when I collapse the side".
        window = self.window
        for width in (1360, 1100, 1920):
            with self.subTest(width=width):
                window.resize(width, 900)
                self.settle(0.2)
                if not window.preferences.sidebar_collapsed:
                    window.toggle_sidebar()
                self.settle_fold()
                badge = window.badge
                self.assertTrue(badge.isVisible())
                self.assertEqual(badge.text(), "Connect")
                right = badge.mapTo(window, badge.rect().topRight()).x()
                search = window.search_field.mapTo(window, QPoint(0, 0)).x()
                self.assertLess(right, search, "it never runs under the search")
                self.assertGreater(badge.width(), badge.fontMetrics().horizontalAdvance("Connect") - 2)
        window.toggle_sidebar()
        self.settle_fold()
        self.assertTrue(window.badge.isVisible())

    def test_folded_presence_dot_is_exactly_centred(self):
        # the owner (21 Dec, screenshot): folded, the account's dot sat left of the hover tile's middle.
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
        window = self.window
        window.toggle_sidebar()
        self.settle_fold()
        tile, dot = window.account, window.account_dot
        self.assertFalse(window.account_chevron.isVisible())
        centre = dot.mapTo(tile, dot.rect().center())
        self.assertLessEqual(abs(dot.mapTo(tile, QPoint(0, 0)).x() * 2 + dot.width() - tile.width()), 1)
        self.assertLessEqual(abs(dot.mapTo(tile, QPoint(0, 0)).y() * 2 + dot.height() - tile.height()), 1)

        def picture(ratio):
            image = QImage(round(tile.width() * ratio), round(tile.height() * ratio), QImage.Format.Format_ARGB32)
            image.setDevicePixelRatio(ratio)
            image.fill(0)
            tile.render(image)
            return image

        cases = [(hovered, short) for hovered in (False, True) for short in (False, True)]
        for hovered, short in cases:
            tile.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, hovered)   # the :hover tile's look
            if short:
                tile.setFixedHeight(22)   # a short window squeezes the tile below its margins and the dot
            else:
                tile.setMinimumHeight(0)
                tile.setMaximumHeight(16777215)
            tile.update()
            self.settle(0.1)
            self.assertLessEqual(abs(dot.mapTo(tile, QPoint(0, 0)).y() * 2 + dot.height() - tile.height()), 1, short)
            for ratio in (1.0, 1.25, 1.5, 2.0):
                with_dot = picture(ratio)
                dot.hide()
                without = picture(ratio)
                dot.show()
                xs, ys = [], []
                for y in range(with_dot.height()):
                    for x in range(with_dot.width()):
                        if with_dot.pixel(x, y) != without.pixel(x, y):
                            xs.append(x)
                            ys.append(y)
                self.assertTrue(xs, (hovered, ratio))
                middle_x = (min(xs) + max(xs) + 1) / 2
                middle_y = (min(ys) + max(ys) + 1) / 2
                # On screen the gaps either side differ by at most one device pixel (a 12 px dot in a 75 px tile
                # at 150 % can't split 63 evenly), at every scale, at rest and on hover.
                self.assertLessEqual(abs(middle_x - with_dot.width() / 2), 0.5, (hovered, short, ratio, "x", middle_x))
                self.assertLessEqual(abs(middle_y - with_dot.height() / 2), 0.5, (hovered, short, ratio, "y", middle_y))
        del centre
        tile.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
        tile.setMinimumHeight(0)
        tile.setMaximumHeight(16777215)
        window.toggle_sidebar()
        self.settle_fold()
        self.assertEqual(dot.mapTo(tile, QPoint(0, 0)).x(), 16, "unfolded: the dot is back at the row's start")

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
        window.lock_minimum((0, 0, 1366, 728), (8, 31, 8, 8))   # a small laptop: what it opens at there
        self.assertEqual((window.minimumWidth(), window.minimumHeight()), (1213, 616))
        window.lock_minimum((0, 0, 1024, 600), (8, 31, 8, 8))   # under 800 x 600 only where nothing more fits
        self.assertEqual((window.minimumWidth(), window.minimumHeight()), (905, 561))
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
