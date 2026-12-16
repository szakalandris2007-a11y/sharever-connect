"""Round 3: a select's list is built and styled while nothing moves, and opening it again reuses its rows."""

import unittest

from sharever_connect.popover import MenuRow
from sharever_connect.theme import Select
from sharever_connect.views.common import SETTINGS
from tests.test_settings_crash import Base


class SelectAheadTests(Base):
    def a_select(self, window):
        window.open_view(SETTINGS)
        window.page_enter.tween.finish()
        self.pump(3)
        selects = [s for s in window.views[SETTINGS].findChildren(Select) if s.count() > 1]
        if not selects:
            self.skipTest("no select on Settings")
        return selects[0]

    def test_the_window_prepares_every_list_ahead(self):
        window = self.window()
        select = self.a_select(window)
        window.warm_popups()
        menu = select.popup_list()
        self.assertFalse(menu.dirty, "built ahead")
        self.assertEqual(len([r for r in menu.rows if isinstance(r, MenuRow)]), select.count())
        window.hide()

    def test_opening_again_keeps_the_rows_and_moves_the_tick(self):
        window = self.window()
        select = self.a_select(window)
        select.prepare()
        menu = select.popup_list()
        rows = list(menu.rows)
        select.setCurrentIndex((select.currentIndex() + 1) % select.count())
        select.showPopup()
        self.assertEqual(menu.rows, rows, "the same rows")
        checked = [action.isChecked() for action in menu.actions()]
        self.assertEqual(checked.index(True), select.currentIndex())
        menu.close_popup(animate=False)
        window.hide()

    def test_new_items_build_new_rows(self):
        window = self.window()
        select = self.a_select(window)
        select.prepare()
        menu = select.popup_list()
        select.addItem("Another choice")
        select.prepare()
        self.assertEqual([a.text() for a in menu.actions()][-1], "Another choice")
        self.assertEqual(len([r for r in menu.rows if isinstance(r, MenuRow)]), select.count())
        select.removeItem(select.count() - 1)
        window.hide()


if __name__ == "__main__":
    unittest.main()
