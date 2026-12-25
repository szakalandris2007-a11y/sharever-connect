"""Connect is used with the mouse (the owner, build11): no keyboard navigation. Only text fields take the focus, so
Tab moves between a form's fields and nothing else; no button, link, card or menu row ever shows a keyboard
highlight. Typing, Enter (a dialog's default button), Esc, Ctrl+K and the few shortcuts (shortcuts.py) work."""

import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton, QWidget

from sharever_connect.components import TEXT_INPUTS, Dialog
from tests.test_settings_crash import Base


class MouseOnlyTests(Base):
    def test_on_every_page_only_text_fields_take_tab(self):
        window = self.window()
        keys = [key for key in window.nav if isinstance(key, int)]
        self.assertGreaterEqual(len(keys), 6, "every page in the sidebar")
        for key in keys:
            with self.subTest(page=int(key)):
                window.open_view(key)
                window.page_enter.end()
                self.pump(3)
                stray = [w for w in window.findChildren(QWidget) if w.isVisible()
                         and w.focusPolicy() & Qt.FocusPolicy.TabFocus
                         and not isinstance(w, TEXT_INPUTS)
                         and not (isinstance(w, QComboBox) and w.isEditable())]
                self.assertEqual([(type(w).__name__, w.objectName()) for w in stray], [])

    def test_a_click_never_gives_a_button_the_focus(self):
        window = self.window()
        window.activateWindow()
        self.pump(2)
        button = [b for b in window.findChildren(QPushButton) if b.isVisible() and b.isEnabled()][0]
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.pump(2)
        self.assertFalse(button.hasFocus())

    def test_a_dialog_takes_enter_and_esc_with_no_button_focused(self):
        window = self.window()
        for key, accepted in ((Qt.Key.Key_Return, True), (Qt.Key.Key_Escape, False)):
            with self.subTest(key):
                box = Dialog(window, "Start a crew", "Name it.", confirm="Start crew")
                field = QLineEdit()
                box.body.addWidget(field)
                box.show()
                box.activateWindow()
                field.setFocus()
                self.pump(2)
                self.assertEqual(box.confirm_button.focusPolicy(), Qt.FocusPolicy.NoFocus)
                QTest.keyClick(field, Qt.Key.Key_Tab)
                self.assertTrue(field.hasFocus() or box.focusWidget() is field, "Tab stays in the form's field")
                field.setText("Night")
                QTest.keyClick(field, key)
                self.pump(2)
                self.assertEqual(box.result() == Dialog.DialogCode.Accepted, accepted)
                self.assertFalse(box.isVisible())
                box.deleteLater()


if __name__ == "__main__":
    unittest.main()
