"""A menu that hides an item builds its rows again: the old rows must vanish at once, not linger until the
deferred delete runs (build13 feedback: the ☰ menu showed old items piled up over Quit)."""
import unittest

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect.popover import MenuRow, PopMenu


class MenuRowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_rebuilt_menu_shows_only_its_new_rows(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        menu = PopMenu(host, "main")
        first = menu.addAction("Update Connect")
        menu.addAction("Check for updates")
        menu.addSeparator()
        menu.addAction("Quit Sharever")
        menu._rebuild_if_needed()
        menu.list.show()
        first.setVisible(False)
        menu._rebuild_if_needed()   # no event loop turn: the old rows are not deleted yet
        shown = [row.action.text() for row in menu.list.findChildren(MenuRow)
                 if row.parent() is menu.list and row.isVisibleTo(menu.list)]
        self.assertEqual(shown, ["Check for updates", "Quit Sharever"])


if __name__ == "__main__":
    unittest.main()
