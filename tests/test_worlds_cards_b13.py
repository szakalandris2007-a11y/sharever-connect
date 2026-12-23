"""build13 feedback for Worlds: equal cards with no buttons (the whole card opens the world's page), a red
New world button, and one big "Create your first world" card when there are no worlds."""
import time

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

    def test_cards_are_equal_and_carry_no_buttons(self):
        window, view = self.open_worlds(TWELVE)
        self.assertEqual(view.new_world.property("kind"), "primary", "New world is the red button")
        lines = [row.line for row in view.rows_by_key().values()]
        self.assertEqual(len(lines), 12)
        self.assertEqual(len({line.height() for line in lines}), 1, "every card is as tall as the others")
        for line in lines:
            self.assertFalse([b for b in line.findChildren(QPushButton) if b.isVisible()], "no button on a card")
            words = line.layout().itemAt(1).geometry()
            self.assertLessEqual(line.height() - words.bottom(), 40, "no empty band under the words")

    def test_a_tall_card_stretches_only_its_own_line_of_cards(self):
        """build22 shot 19: a world with a long mods line made every card on the page as tall as itself, and
        a card in a taller cell sat low with an empty band above it."""
        from sharever_connect.components import label
        window, view = self.open_worlds(TWELVE)
        grid = view.list_layout
        cards = {}
        for index in range(grid.count()):
            row = grid.itemAt(index).widget()
            cards.setdefault(grid.getItemPosition(index)[0], []).append(row)
        self.assertGreater(len(cards), 1, "more than one line of cards")
        short = cards[1][0].line.height()
        tall = cards[0][0]
        tall.line.layout().addWidget(label("Get ready now: download 5 mods for the server. " * 6, "small", wrap=True))
        self.settle()   # the new line shows
        view.card_sizer.settle()
        self.settle()
        first = {row.line.height() for row in cards[0]}
        self.assertEqual(len(first), 1, "the cards of one line share its height")
        self.assertGreater(first.pop(), short + 40, "the long words made their own line taller")
        for line_no, rows in cards.items():
            if line_no == 0:
                continue
            for row in rows:
                self.assertEqual(row.line.height(), short, "the other lines keep their own height")
                words = row.line.layout().itemAt(1).geometry()
                self.assertLessEqual(row.line.height() - words.bottom(), 40, "no empty band under the words")
        for rows in cards.values():
            tops = {row.geometry().top() for row in rows}
            self.assertEqual(len(tops), 1)
        holder = cards[1][0]
        holder.setMinimumHeight(holder.height() + 200)
        self.settle()
        self.assertEqual(holder.line.geometry().top(), 0, "a taller cell never puts a band above the card")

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
