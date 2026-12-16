"""The app shell (redesign phase 2): Ctrl+R / F5 refresh the open page, and a page keeps its scroll position
and its focused control while another page is open."""
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from sharever_connect.pages import MAX_CONTENT
from sharever_connect.components import TOKENS
from sharever_connect.views.common import HELP, HOME, SETTINGS, WORLDS
from tests import test_layout_048


class ShellTests(test_layout_048.Scenes):
    def shell(self):
        window, view = self.worlds_window()
        window.guide.close_guide()
        self.at(window, 1280, 820, WORLDS)
        return window, view

    def test_ctrl_r_and_f5_are_the_pages_refresh(self):
        window, view = self.shell()
        keys = {shortcut.key().toString() for shortcut in window.shortcuts}
        self.assertTrue({"Ctrl+R", "F5", "Ctrl+K", "Ctrl+1"} <= keys, keys)
        with patch.object(view.reload, "click") as click:
            window.refresh_page()
        self.assertEqual(click.call_count, 1)   # Worlds: the same as its Refresh button
        self.assertIn("Ctrl+R", view.reload.toolTip())
        window.open_view(SETTINGS)
        self.pump()
        settings = window.views[SETTINGS]
        with patch.object(settings, "refresh") as refresh:
            window.refresh_page()
        self.assertEqual(refresh.call_count, 1)   # a page without a Refresh button reads its state again

    def test_a_page_keeps_its_scroll_position(self):
        window, view = self.shell()
        self.at(window, 1280, 600, WORLDS)
        scroll = window.stack.currentWidget().verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        scroll.setValue(scroll.maximum() // 2)
        kept = scroll.value()
        window.open_view(HOME)
        self.pump()
        window.open_view(WORLDS)
        self.pump()
        self.assertEqual(window.stack.currentWidget().verticalScrollBar().value(), kept)

    def test_a_page_gets_its_focused_control_back(self):
        window, view = self.shell()
        window.show()
        window.activateWindow()
        QTest.qWaitForWindowActive(window, 1000)
        window.open_view(HELP)
        self.pump()
        search = window.views[HELP].search
        search.setFocus(Qt.FocusReason.OtherFocusReason)
        self.pump()
        if QApplication.focusWidget() is not search:
            self.skipTest("this platform gives no focus to a window in the background")
        window.open_view(HOME)
        self.pump()
        self.assertIsNot(QApplication.focusWidget(), search)
        window.open_view(HELP)
        self.pump()
        self.assertIs(QApplication.focusWidget(), search)

    def test_the_tray_opens_worlds(self):
        window, view = self.shell()
        window.open_view(HOME)
        self.pump()
        with patch.object(window, "restore_window") as restore:
            next(action for action in window.tray_menu.actions() if action.text() == "Worlds").trigger()
        self.assertEqual(restore.call_count, 1)
        self.assertEqual(window.stack.currentIndex(), WORLDS)

    def test_the_content_width_is_a_token(self):
        self.assertEqual(MAX_CONTENT, TOKENS["desktop"]["maxContent"])
        self.assertEqual(MAX_CONTENT, 1280)   # Mossort's reading width (redesign phase 10)
