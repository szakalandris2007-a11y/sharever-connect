"""Nothing that is meant to be round is drawn square, at a normal and at the smallest window (25 Dec, seen on Windows)."""
import unittest

from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from sharever_connect.components import Pill
from sharever_connect.views.common import WORLDS
from tests.round_corners import rules, square
from tests.test_unsaved import UnsavedCase


class RoundCornerTests(UnsavedCase):
    locals().update({name: None for name in dir(UnsavedCase) if name.startswith("test_")})

    def test_no_page_has_a_square_that_should_be_round(self):
        sheet = QApplication.instance().styleSheet() or self.window.styleSheet()
        self.assertGreater(len(rules(sheet)), 20, "the theme's roundings were found")
        found = []
        for size in ((1360, 900), (900, 640)):
            self.window.resize(*size)
            for index in range(len(self.window.views)):
                self.window.open_view(index)
                QApplication.processEvents()
                found += square(self.window, sheet)
            self.window.open_view(WORLDS)
            worlds = self.window.views[WORLDS]
            worlds.select(next(iter(worlds.rows_by_key())))
            for tab in ("overview", "settings", "mods", "people", "saves"):
                self.page.show_tab(tab)
                QApplication.processEvents()
                found += square(self.window, sheet)
        self.assertEqual(sorted(set(found)), [])

    def test_the_check_sees_a_square(self):
        root = QWidget()
        box = QPushButton(root)
        box.setObjectName("dot")
        box.setGeometry(0, 0, 22, 22)
        root.show()
        self.assertEqual(len(square(root, "QPushButton#dot { border-radius: 13px; }")), 1)
        self.assertEqual(square(root, "QPushButton#dot { border-radius: 11px; }"), [])
        root.close()

    def test_a_tag_is_round_at_any_height(self):
        for height in (18, 23, 31):
            tag = Pill("Ready", "success")
            tag.setFixedHeight(height)
            tag.show()
            picture = tag.grab().toImage()
            corner, middle = picture.pixelColor(0, 0), picture.pixelColor(picture.width() // 2, 0)
            self.assertNotEqual(corner.name(), middle.name(), f"{height} px: its corner is empty, its edge isn't")
            tag.close()


if __name__ == "__main__":
    unittest.main()
