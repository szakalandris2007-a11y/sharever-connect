"""build13 feedback for Worlds: equal cards with no buttons (the whole card opens the world's page), a red
New world button, and one big "Create your first world" card when there are no worlds."""
import time
from unittest import mock

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect.views.common import NEW_WORLD, WORLDS
from tests import test_ui
from tests.test_map_art_frames import TWELVE


class WorldsCardsTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def settle(self, seconds=0.3):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()

    def open_worlds(self, worlds):
        window = self.make(test_ui.IDLE, worlds=worlds)
        window.guide.close_guide()
        window.resize(1600, 1000)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        self.settle()
        return window, window.views[WORLDS]

    def test_cards_are_equal_and_carry_one_button(self):
        """build13 took Start and "…" off the cards; 0.5.6 (the owner's yes to the new look) puts one back."""
        window, view = self.open_worlds(TWELVE)
        self.assertEqual(view.new_world.property("kind"), "secondary", "the cards' own buttons are the red ones")
        lines = [row.line for row in view.rows_by_key().values()]
        self.assertEqual(len(lines), 12)
        self.assertEqual(len({line.height() for line in lines}), 1, "every card is as tall as the others")
        for line in lines:
            shown = [b for b in line.findChildren(QPushButton) if b.isVisible()]
            self.assertEqual(len(shown), 1, "one button on every card")
            low = max([line.layout().itemAt(1).geometry().bottom()] + [b.geometry().bottom() for b in shown])
            self.assertLessEqual(line.height() - low, 60, "no empty band under the words")

    def test_the_size_is_the_same_in_every_state_and_at_every_width(self):
        """The owner, 25 Dec: "nem egységes mindnek a mérete … a méret mindig ugyanaz"."""
        window, view = self.open_worlds(TWELVE)
        for width, height in ((1920, 1080), (1360, 900), (1100, 700), (901, 640), (900, 640)):
            window.resize(width, height)
            self.settle()
            view.card_sizer.settle()
            plain = {row.line.height() for row in view.rows_by_key().values()}
            self.assertEqual(len(plain), 1, width)
            with mock.patch.object(type(view), "blocked_reason", lambda *_args, **_more: "Not now. " * 20):
                view.signature = None
                view.refresh()
                self.settle()
                self.assertEqual({row.line.height() for row in view.rows_by_key().values()}, plain, width)
            view.signature = None
            view.refresh()
            for row in view.rows_by_key().values():
                self.assertEqual(row.line.y(), 0, "at the top of its place")

    def test_no_worlds_shows_one_big_card_that_makes_the_first(self):
        window, view = self.open_worlds(())
        self.assertTrue(view.empty.isVisible())
        self.assertEqual(view.empty.accessibleName(), "Create your first world")
        point = QPointF(view.empty.width() / 2, 12)
        for kind in (QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease):
            QApplication.sendEvent(view.empty, QMouseEvent(kind, point, view.empty.mapToGlobal(point),
                                                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                           Qt.KeyboardModifier.NoModifier))
        self.settle()
        self.assertEqual(window.stack.currentIndex(), NEW_WORLD, "a click anywhere on it opens New world")
