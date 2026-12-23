"""The top bar's search field keeps its size and its drawn pill under the mouse and while typing (build13
feedback: "the search field shrinks on hover")."""
import unittest

from PySide6.QtCore import QPointF
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect.components import apply_theme
from sharever_connect.overlays import TopSearch


class TopSearchSteadyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def pill(self, field):
        image = field.grab().toImage()
        rows = [y for y in range(image.height()) if any(image.pixelColor(x, y).alpha() > 0 and
                                                         image.pixelColor(x, y).lightness() > 20
                                                         for x in range(0, image.width(), 4))]
        return field.size(), (rows[0], rows[-1]) if rows else None

    def test_hover_and_focus_keep_the_field_as_it_is(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        field = TopSearch(host)
        host.resize(400, 80)
        host.show()
        self.app.processEvents()
        before = self.pill(field)
        point = QPointF(30, 18)
        self.app.sendEvent(field, QEnterEvent(point, point, field.mapToGlobal(point)))
        for _ in range(20):
            self.app.processEvents()
        self.assertEqual(self.pill(field), before)
        field.setFocus()
        field.setText("ark")
        self.app.processEvents()
        self.assertEqual(field.size(), before[0])

    def test_a_field_that_hides_never_hands_its_focus_to_the_search(self):
        """22 Dec (shot 04): with Browse's search field in use, a click on My lists hid that field and Qt passed
        its focus on to the next field, the top bar's Search: its "Ctrl+K" went and a caret blinked there. The
        search takes the focus only by a click or Ctrl+K."""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QHBoxLayout, QLineEdit
        host = QWidget()
        self.addCleanup(host.deleteLater)
        row = QHBoxLayout(host)
        field = QLineEdit()
        top = TopSearch()
        row.addWidget(field)
        row.addWidget(top)
        host.show()
        host.activateWindow()
        field.setFocus()
        self.app.processEvents()
        field.hide()
        self.app.processEvents()
        self.assertIsNot(host.focusWidget(), top, "the search keeps its Ctrl+K")
        self.assertTrue(top.focusPolicy() & Qt.FocusPolicy.ClickFocus, "a click still goes in")
        top.setFocus(Qt.FocusReason.ShortcutFocusReason)   # Ctrl+K
        self.assertIs(host.focusWidget(), top)


if __name__ == "__main__":
    unittest.main()
