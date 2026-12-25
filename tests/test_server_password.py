"""The server password on a world's Settings tab (0.5.6): one row that says whether ARK asks for one, changed right
there; the tab's search and Ctrl+K find it. Only the owner changes it, someone else only fills in a missing one."""

import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from sharever_connect.views.common import HOSTING
from sharever_connect.views.server_password import MISSING, OWNER, TITLE, PasswordRow
from sharever_connect.world_access import PASSWORD_RULE, Access
from tests import test_palette, test_unsaved

APP = QApplication.instance() or QApplication([])


class RowTests(unittest.TestCase):
    def row(self, access=Access(), owner=True, said=None, keeps=True):
        self.kept = [access]

        def keep(changed):
            if keeps:
                self.kept.append(changed)
            return keeps

        row = PasswordRow(lambda: self.kept[-1], keep, lambda: said, lambda: owner)
        row.resize(700, 60)
        row.show()
        self.addCleanup(row.deleteLater)
        self.addCleanup(row.hide)
        APP.processEvents()
        return row

    def test_none_is_set_right_there(self):
        row = self.row()
        self.assertEqual((row.state.text(), row.change.text(), row.field.isVisible()), ("Off", "Set", False))
        row.change.click()
        self.assertTrue(row.field.isVisible())
        row.field.setText("raptor-2026")
        row.change.click()
        self.assertEqual(self.kept[-1].password, "raptor-2026")
        self.assertGreater(self.kept[-1].password_set_at, 0, "an older one never replaces it")
        self.assertEqual((row.state.text(), row.change.text(), row.field.isVisible()), ("On", "Change", False))

    def test_the_password_itself_never_stands_on_the_page(self):
        row = self.row(Access(password="raptor-2026"))
        self.assertNotIn("raptor", row.state.text() + row.title.text() + row.title.toolTip())
        self.assertFalse(row.field.isVisible())

    def test_a_wrong_one_says_the_rule_and_keeps_what_was_typed(self):
        row = self.row()
        row.change.click()
        row.field.setText("no")
        row.change.click()
        self.assertEqual((row.problem.text(), row.problem.isVisible(), row.field.text()), (PASSWORD_RULE, True, "no"))
        self.assertEqual(len(self.kept), 1)
        QTest.keyClick(row.field, Qt.Key.Key_Escape)
        self.assertFalse(row.field.isVisible() or row.problem.isVisible(), "Esc leaves it as it was")

    def test_what_couldnt_be_saved_stays_in_the_field(self):
        row = self.row(keeps=False)
        row.change.click()
        row.field.setText("raptor-2026")
        row.change.click()
        self.assertEqual((row.field.isVisible(), row.field.text()), (True, "raptor-2026"))

    def test_emptying_it_takes_the_password_off(self):
        row = self.row(Access(password="raptor-2026"))
        row.change.click()
        row.field.clear()
        row.change.click()
        self.assertEqual((self.kept[-1].password, row.state.text()), ("", "Off"))

    def test_only_the_owner_changes_it(self):
        row = self.row(Access(password="raptor-2026"), owner=False)
        self.assertFalse(row.change.isVisible())
        self.assertIn(OWNER, row.title.mark.tip_text)

    def test_someone_else_fills_in_a_missing_one(self):
        row = self.row(Access(needs_password=True), owner=False, said=True)
        self.assertEqual((row.line.text(), row.change.text(), row.change.isVisible()), (MISSING[0], "Enter it", True))


class SearchTests(test_unsaved.UnsavedCase):
    """In the whole app: Ctrl+K, and the search on the world's Settings tab."""
    locals().update({n: None for n in dir(test_unsaved.UnsavedCase) if n.startswith("test_")})

    look = test_palette.Palette.look

    def hits(self):
        self.drop = self.window.open_search()
        self.addCleanup(self.drop.close_panel, at_once=True)
        self.look("server password")
        return [row for row in self.drop.results if row.title_text == TITLE]

    def test_a_pc_that_cant_host_isnt_offered_it(self):
        self.assertFalse(hasattr(self.window.ctx.hosting, "world_access"), "this window's stand-in can't")
        self.assertEqual(self.hits(), [])

    def test_ctrl_k_opens_the_worlds_settings_with_only_that_row(self):
        self.window.ctx.hosting.world_access = lambda world: Access(password="raptor-2026")
        row, = self.hits()
        self.assertEqual(row.kind, "ArkSetting")
        self.drop.choose(row)
        self.pump()
        page = self.window.views[HOSTING]
        self.assertEqual((self.window.stack.currentIndex(), page.tab), (HOSTING, "settings"))
        tab = page.settings_tab
        self.assertEqual(tab.search.text(), TITLE)
        self.assertTrue(tab.password_found.isVisible())
        self.assertEqual(tab.password_found.state.text(), "On")


if __name__ == "__main__":
    unittest.main()
