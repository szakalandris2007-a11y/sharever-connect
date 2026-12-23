"""A section opening keeps its rows inside its own padding the whole way (20 Dec: the world Settings tab's rows were
held 36 px wider while a category opened, then jumped to their real width when it landed)."""

import unittest

from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from sharever_connect import frame_clock
from sharever_connect.components import Reveal


class RevealPaddingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_rows_keep_the_same_width_while_opening_and_after(self):
        page = QWidget()
        self.addCleanup(page.deleteLater)
        column = QVBoxLayout(page)
        body = QWidget()
        body.setContentsMargins(18, 4, 18, 16)
        rows = QVBoxLayout(body)
        rows.setContentsMargins(9, 9, 9, 9)
        row = QLabel("A row that fits the width it is given")
        rows.addWidget(row)
        column.addWidget(body)
        column.addStretch(1)
        page.resize(600, 400)
        reveal = Reveal.of(body)
        reveal.set_open(False, animate=False)
        page.show()
        self.app.processEvents()
        widths = []
        reveal.set_open(True)
        for _ in range(200):
            if not reveal.running:
                break
            frame_clock.clock()._tick(frame_clock.FrameClock.now(), frame_clock.FrameClock.now())
            self.app.processEvents()
            if row.width() > 0 and row.isVisible():
                widths.append((row.x(), row.width()))
        reveal.finish()
        self.app.processEvents()
        landed = (row.x(), row.width())
        self.assertEqual(landed, (18 + 9, body.width() - 2 * (18 + 9)))
        self.assertTrue(widths, "it moved")
        self.assertEqual(set(widths), {landed}, "the row's place while opening is where it lands")


if __name__ == "__main__":
    unittest.main()
