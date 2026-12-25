"""The top bar's search field (build11 feedback): Mossort's top-bar size, no key cap (no keyboard-navigation
visuals), Ctrl+K still focuses it, and only the visible pill takes the mouse."""

import unittest

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from sharever_connect.overlays import TopSearch
from tests.test_settings_crash import Base


def press(widget, point):
    event = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(point), widget.mapToGlobal(QPointF(point)),
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)
    return event.isAccepted()


class SearchFieldTests(Base):
    def test_it_is_mossorts_top_bar_size_with_no_key_cap(self):
        window = self.window()
        field = window.search_field
        self.assertEqual((field.width(), field.height()), (240, 36))
        self.assertIn("border-radius: 8px;", QApplication.instance().styleSheet().split("QLineEdit#topSearch {")[1])
        self.assertIn("font-size: 15px;", QApplication.instance().styleSheet().split("QLineEdit#topSearch {")[1])
        self.assertFalse([label for label in field.findChildren(QLabel) if "Ctrl" in label.text()])
        self.assertFalse(hasattr(field, "cap"))
        window.hide()

    def test_only_the_visible_pill_takes_a_click(self):
        window = self.window()
        field = window.search_field
        window.setFocus()
        self.pump(2)
        corner = QPoint(1, 1)   # inside the widget's rect, outside the 8 px radius
        self.assertFalse(field.on_pill(QPointF(corner)))
        self.assertFalse(press(field, corner), "a press outside the pill is not the field's")
        self.assertFalse(field.hasFocus())
        for point in (QPoint(field.width() // 2, field.height() // 2), QPoint(field.RADIUS, 2),
                      QPoint(2, field.height() // 2)):
            self.assertTrue(field.on_pill(QPointF(point)), point)
        self.assertTrue(press(field, field.rect().center()))
        window.hide()

    def test_the_cursor_is_an_i_beam_only_over_the_pill(self):
        field = TopSearch()
        field.show()
        self.addCleanup(field.close)
        for point, shape in ((QPoint(1, 1), Qt.CursorShape.ArrowCursor),
                             (field.rect().center(), Qt.CursorShape.IBeamCursor),
                             (QPoint(field.width() - 2, field.height() - 2), Qt.CursorShape.ArrowCursor)):
            event = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(point), field.mapToGlobal(QPointF(point)),
                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(field, event)
            self.assertEqual(field.cursor().shape(), shape, point)

    def test_ctrl_k_opens_the_search_ready_to_type(self):
        window = self.window()
        window.activateWindow()
        self.pump(2)
        QTest.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        self.pump(2)
        self.assertTrue(window.search_panel.isVisible())
        self.assertIs(window.focusWidget(), window.search_panel.typed)
        window.search_panel.close_panel()
        window.hide()

    def test_the_empty_field_says_ctrl_k_until_it_is_used(self):
        """the owner (build12): the field says how to open it while it is empty and not in use."""
        window = self.window()
        field = window.search_field
        window.setFocus()
        self.pump(2)
        self.assertTrue(field.shows_keys())
        self.assertEqual(field.KEYS, "Ctrl+K")
        image = field.grab().toImage()
        right = [image.pixelColor(x, y) for x in range(image.width() - 60, image.width() - 12)
                 for y in range(image.height())]
        self.assertGreater(len({c.rgb() for c in right}), 3, "the keys are drawn at the right end")
        field.setFocus()
        self.pump(2)
        self.assertFalse(field.shows_keys())
        field.clearFocus()
        field.setText("Island")
        self.assertFalse(field.shows_keys())
        field.clear()
        window.hide()

    def test_a_click_outside_leaves_the_field(self):
        """the owner (build12): once inside there was no way out by mouse. A press anywhere outside leaves it, and
        closes its results; Esc still does too."""
        window = self.window()
        field = window.search_field
        window.activateWindow()
        field.setFocus()
        self.pump(2)
        self.assertTrue(field.hasFocus())
        title = window.findChildren(QLabel)[0]
        press(window, QPoint(window.width() // 2, window.height() - 20))
        self.pump(2)
        self.assertFalse(field.hasFocus())
        field.setFocus()
        self.pump(2)
        QTest.keyClick(field, Qt.Key.Key_Escape)
        self.pump(2)
        self.assertFalse(field.hasFocus())
        self.assertTrue(title is not None)
        window.hide()


if __name__ == "__main__":
    unittest.main()
