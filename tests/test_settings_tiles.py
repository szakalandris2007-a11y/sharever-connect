"""Settings, the Setup guide and Diagnostics in tiles and pictures (0.5.6): what a tile does when it is pressed, how a
grid falls into lines, and what the guide keeps still."""

import unittest
from types import SimpleNamespace

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from sharever_connect.components import Toggle, apply_theme
from sharever_connect.views import diagnostics, guide
from sharever_connect.views.settings_tiles import SwitchBox, TileCard, TileGrid


class TilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def shown(self, *widgets, size=(900, 600)):
        window = QWidget()
        column = QVBoxLayout(window)
        for widget in widgets:
            column.addWidget(widget)
        column.addStretch(1)
        window.resize(*size)
        window.show()
        self.addCleanup(window.deleteLater)
        for _ in range(4):
            self.app.processEvents()
        return window

    def boxes(self, count):
        return [SwitchBox("bell", f"Switch {index}", Toggle(f"Switch {index}")) for index in range(count)]

    def test_a_press_anywhere_on_a_switch_turns_it_once(self):
        box = self.boxes(1)[0]
        toggle = box.findChild(Toggle)
        turned = []
        toggle.toggled.connect(turned.append)
        self.shown(box)
        QTest.mouseClick(box, Qt.MouseButton.LeftButton, pos=QPoint(20, box.height() // 2))
        self.assertEqual(turned, [True])
        QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
        self.assertEqual(turned, [True, False], "the switch itself still turns it, once")

    def test_a_switch_that_is_off_limits_doesnt_turn(self):
        box = self.boxes(1)[0]
        toggle = box.findChild(Toggle)
        toggle.setEnabled(False)
        self.shown(box)
        QTest.mouseClick(box, Qt.MouseButton.LeftButton, pos=QPoint(20, box.height() // 2))
        self.assertFalse(toggle.isChecked())

    def test_the_last_tile_fills_its_line_and_a_hidden_one_leaves_no_gap(self):
        boxes = self.boxes(3)
        grid = TileGrid(boxes, 2, 250)
        self.shown(grid)
        self.assertEqual(boxes[0].y(), boxes[1].y())
        self.assertGreater(boxes[2].width(), boxes[0].width() * 1.9)
        boxes[1].hide()
        for _ in range(4):
            self.app.processEvents()
        self.assertEqual(boxes[0].y(), boxes[2].y(), "the third moved up beside the first")

    def test_a_card_of_tiles_is_always_open(self):
        card = TileCard("bell", "Notifications", self.boxes(2))
        self.shown(card)
        card.header.clicked.emit()
        self.assertTrue(card.expanded)

    def test_a_checks_long_words_go_behind_its_question_mark_and_a_problems_never(self):
        long = "Running · " + "a very long explanation " * 4
        self.assertEqual(diagnostics.in_short(long, "success"), ("Running", long))
        self.assertEqual(diagnostics.in_short("OK", "success"), ("", ""))
        self.assertEqual(diagnostics.in_short(long, "warning"), (long, ""))

    def test_the_guide_keeps_its_size_and_its_buttons_on_every_step(self):
        ctx = SimpleNamespace(hosting=None, preparation=None, device=None, view=None)
        window = QWidget()
        window.resize(1100, 760)
        window.show()
        self.addCleanup(window.deleteLater)
        state = SimpleNamespace(welcomed=False, invited=False, hosted=False, guide_step=0, set=lambda **_: None)
        shown = guide.SetupGuide(ctx, state, window)
        places = set()
        shown.open(0)
        for index in range(len(guide.STEPS)):
            shown.go_to(index)
            shown.transition and shown.transition.stop()
            for _ in range(6):
                self.app.processEvents()
            places.add((shown.panel.height(), shown.primary.mapTo(window, QPoint(0, 0)).y()))
        self.assertEqual(len(places), 1, places)

    def test_a_place_without_a_drawing_shows_a_maps_card(self):
        from sharever_connect import map_art
        self.assertEqual(map_art.scene("no-such-place", "island"), ("card", "island"))
        for file in (map_art.ROOT.parent / "scenes").glob("*.jpg"):
            with self.subTest(file.name):
                image = map_art.make("scene", file.stem, 200, 90, 2.0)
                self.assertEqual((image.width(), image.height()), (400, 180))


if __name__ == "__main__":
    unittest.main()
