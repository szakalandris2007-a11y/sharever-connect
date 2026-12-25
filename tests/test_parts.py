"""The shared parts of a redesigned page (views/parts.py)."""

import unittest

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from sharever_connect.components import button
from sharever_connect.views.parts import (DIAL, Dial, FitLine, PictureButton, PictureRow, TabHead, Tiles, say, tile)

APP = QApplication.instance() or QApplication([])


class PartsTests(unittest.TestCase):
    def put(self, widget, width, height=0):
        page = QWidget()
        self.addCleanup(page.deleteLater)
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(widget)
        column.addStretch(1)
        page.resize(width, height or 400)
        page.show()
        for _ in range(6):
            APP.processEvents()
        return page

    def test_a_line_says_the_longest_words_that_fit(self):
        words = ("Newest save on Alexandria’s PC", "Newest save on another PC", "On another PC")
        line = FitLine("small", *words)
        page = self.put(line, 600)
        self.assertEqual((line.shown_text(), line.toolTip()), (words[0], ""))
        for width, wanted in ((line.fontMetrics().horizontalAdvance(words[1]) + 1, words[1]),
                              (line.fontMetrics().horizontalAdvance(words[2]) + 1, words[2])):
            page.resize(width, 400)
            APP.processEvents()
            self.assertEqual(line.shown_text(), wanted)
            self.assertIn(words[0], line.toolTip(), "the whole of it on hover")
        self.assertEqual(line.text(), words[0])
        line.say("Saved")
        self.assertEqual((line.words, line.shown_text()), (("Saved",), "Saved"))
        line.setText("Other")
        self.assertEqual(line.words, ("Other",))

    def test_tiles_fill_every_line_and_stand_equally_tall(self):
        made = [tile(name, "save", name, "One line" if index % 2 else "", lambda _tile: None)
                for index, name in enumerate("abcde")]
        tiles = Tiles(made, (2, 3), (1, 2, 2))
        page = self.put(tiles, 1000)
        for width, shape in ((1000, (2, 3)), (600, (1, 2, 2)), (1000, (2, 3))):
            page.resize(width, 600)
            for _ in range(4):
                APP.processEvents()
            self.assertEqual(tiles.shape, shape)
            left = list(made)
            for count in shape:
                line, left = left[:count], left[count:]
                self.assertEqual({t.geometry().top() for t in line}, {line[0].geometry().top()})
                self.assertEqual(line[0].geometry().left(), 0)
                self.assertEqual(line[-1].geometry().right(), width - 1)
                self.assertLessEqual(max(t.width() for t in line) - min(t.width() for t in line), 2)
            self.assertLessEqual(max(t.height() for t in made) - min(t.height() for t in made), 1)

    def test_a_hidden_tile_leaves_no_hole(self):
        made = [tile(name, "save", name, "") for name in "abc"]
        tiles = Tiles(made, (3,), (2, 1))
        self.assertGreater(tiles.heightForWidth(900), 40, "known before it is on screen")
        self.put(tiles, 900)
        made[1].hide()
        for _ in range(4):
            APP.processEvents()
        self.assertEqual((made[0].geometry().left(), made[2].geometry().right()), (0, 899))

    def test_new_words_on_a_tile(self):
        pressed = []
        one = tile("Saves", "save", "No save yet", "", pressed.append, mark=Dial("save"))
        self.assertTrue(one.line.isHidden())
        say(one, "Saved 14:05", ("8 saves on this PC", "8 saves"))
        self.assertEqual((one.value.text(), one.line.text(), one.line.isHidden()), ("Saved 14:05", "8 saves on this PC", False))
        self.assertEqual(one.accessibleName(), "Saves: Saved 14:05")
        one.click()
        self.assertEqual(pressed, [one])

    def test_a_ring_keeps_its_share_between_nothing_and_full(self):
        dial = Dial("Users", warns=True)
        for given, kept in ((None, None), (-1, 0.0), (0.4, 0.4), (3, 1.0)):
            dial.set_share(given)
            self.assertEqual(dial.share, kept)
            self.assertEqual(dial.grab().deviceIndependentSize().toSize().width(), DIAL)

    def test_a_head_puts_its_buttons_beside_the_title_or_under_it(self):
        send, more = button("Send to another PC", None), button("More", None)
        head = TabHead("8 saves", "Why there are so many", send, more, fact="1.3 GB")
        page = self.put(head, 900)
        self.assertEqual(send.geometry().center().y(), more.geometry().center().y())
        self.assertLess(send.geometry().top(), TabHead.HEIGHT)
        self.assertEqual(more.geometry().right(), 899)
        page.resize(230, 400)
        for _ in range(4):
            APP.processEvents()
        self.assertGreaterEqual(send.geometry().top(), TabHead.HEIGHT)
        head.say("9 saves", "")
        self.assertEqual((head.title.text(), head.fact.isHidden(), head.accessibleName()), ("9 saves", True, "9 saves"))

    def test_a_row_and_a_picture_button(self):
        change = button("Change", None)
        row = PictureRow("Lock", "Server password", "On", change, why="ARK asks for it when someone joins.")
        self.put(row, 500)
        self.assertEqual((row.title.text(), row.line.text()), ("Server password", "On"))
        row.say("")
        self.assertTrue(row.line.isHidden())

        class Red(PictureButton):
            def paint_picture(self, painter, box):
                painter.fillRect(QRectF(box), QColor("#AA0000"))

        red = Red("Noon")
        self.put(red, 200)
        self.assertEqual(red.grab().toImage().pixelColor(100, 20).name(), "#aa0000")
        self.assertEqual(red.accessibleName(), "Noon")


if __name__ == "__main__":
    unittest.main()
