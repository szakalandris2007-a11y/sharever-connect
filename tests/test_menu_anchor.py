"""Every ⋯ menu opens at its own button (build12: the Worlds cards' menus opened in the window's middle, as
the button's clicked(bool) handed "False" to open() as the place to open at)."""
import unittest

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from sharever_connect.popover import GAP, PopMenu
from tests.test_settings_crash import Base


class MenuAnchorTests(Base):
    def setUp(self):
        self.host = QWidget()
        column = QVBoxLayout(self.host)
        top, bottom = QHBoxLayout(), QHBoxLayout()
        column.addLayout(top)
        column.addStretch(1)
        column.addLayout(bottom)
        self.high, self.low = QPushButton("⋯"), QPushButton("⋯")
        top.addStretch(1)
        top.addWidget(self.high)
        bottom.addStretch(2)
        bottom.addWidget(self.low)
        bottom.addStretch(1)
        self.host.resize(900, 600)
        self.host.show()
        self.addCleanup(self.host.close)
        self.pump(2)

    def menu_for(self, more):
        menu = PopMenu(more)
        for word in ("Rename", "Send save to…", "Delete world…"):
            menu.addAction(word)
        more.clicked.connect(menu.open)   # as the Worlds cards wire it
        self.addCleanup(menu.hide_now)
        return menu

    def test_a_menu_opens_under_its_button_right_edges_aligned(self):
        menu = self.menu_for(self.high)
        self.high.click()
        self.pump(2)
        button = QRect(self.high.mapTo(self.host, QPoint(0, 0)), self.high.size())
        self.assertEqual(menu.geometry().right(), button.right())
        self.assertEqual(menu.geometry().top(), button.bottom() + 1 + GAP)

    def test_near_the_bottom_it_opens_above_its_button(self):
        menu = self.menu_for(self.low)
        self.low.click()
        self.pump(2)
        button = QRect(self.low.mapTo(self.host, QPoint(0, 0)), self.low.size())
        self.assertEqual(menu.geometry().right(), button.right())
        self.assertEqual(menu.geometry().bottom(), button.top() - GAP - 1)


if __name__ == "__main__":
    unittest.main()
