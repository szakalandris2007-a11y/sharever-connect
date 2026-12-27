"""F11, F5, the search and Esc's last steps (build27; sharever_connect/shortcuts.py and title_bar.FullScreen).

Offscreen: the real taskbar and a real second screen are in docs/title-bar-checklist.md."""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QKeyEvent, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QSlider, QSpinBox, \
    QTextEdit, QWidget

from sharever_connect import shortcuts, title_bar
from sharever_connect.components import Dialog
from sharever_connect.theme import Select
from sharever_connect.views.common import HELP, HOME, MODS, NEW_WORLD, SETTINGS, WORLDS
from tests import test_ui
from tests.test_settings_crash import Base
from tests.test_title_bar import WindowTests as TitleBar

ROOT = Path(__file__).resolve().parents[1]
NORMAL = QRect(40, 30, 700, 640)
ESC, F5, F11 = Qt.Key.Key_Escape, Qt.Key.Key_F5, Qt.Key.Key_F11


class Keys(Base):
    custom = False

    def app_window(self):
        with patch.object(title_bar, "wanted", return_value=self.custom):
            window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.tour.hide()
        window.setMinimumSize(400, 300)
        window.setGeometry(NORMAL)
        window.activateWindow()
        self.pump(4)
        window.stack.setFocus()
        return window

    def press(self, window, key, modifiers=Qt.KeyboardModifier.NoModifier):
        target = QApplication.focusWidget()
        QTest.keyClick(target if target is not None and window.isAncestorOf(target) else window, key, modifiers)
        self.pump(2)

    def find(self, window):
        self.press(window, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)

    def go(self, window, page):
        window.open_view(page)
        window.page_enter.end()
        self.pump(3)


class FullScreenTests(Keys):
    def full(self, window):
        self.press(window, F11)
        self.assertTrue(window.isFullScreen())
        self.assertEqual(window.geometry(), window.screen().geometry(), "the whole screen, taskbar included")

    def back(self, window):
        self.assertFalse(window.isFullScreen() or window.isMaximized())
        self.assertEqual(window.geometry(), NORMAL)

    def test_f11_and_back_from_the_normal_size(self):
        window = self.app_window()
        self.full(window)
        self.press(window, F11)
        self.back(window)

    def test_from_maximised_it_comes_back_smaller(self):
        """The owner, 25 Dec: back to maximised, F11 looked as if it did nothing."""
        for leave in (F11, ESC):
            with self.subTest(leave=leave):
                window = self.app_window()
                window.showMaximized()
                self.pump()
                self.full(window)
                self.press(window, leave)
                self.back(window)

    def test_ten_quick_presses_end_at_the_normal_size(self):
        for maximized in (False, True):
            with self.subTest(maximized=maximized):
                window = self.app_window()
                if maximized:
                    window.showMaximized()
                for _ in range(10):
                    QTest.keyClick(window, F11)
                self.pump(4)
                self.back(window)
                self.assertTrue(window.updatesEnabled())

    def test_a_held_f11_is_one_press(self):
        window = self.app_window()
        for shortcut in window.findChildren(QShortcut):
            if shortcut.key().toString() in ("F11", "F5", "Ctrl+F"):
                self.assertFalse(shortcut.autoRepeat())

    def test_during_a_page_change_the_page_is_simply_there(self):
        window = self.app_window()
        window.open_view(WORLDS)
        QTest.keyClick(window, F11)
        self.app.processEvents()   # (offscreen the window's new size comes as an event)
        self.assertFalse(window.page_enter.running, "its pictures were of the other size")
        window.open_view(HELP)
        QTest.keyClick(window, F11)
        self.pump(3)
        self.assertFalse(window.page_enter.running)
        self.assertEqual(window.stack.currentWidget().size(), window.stack.contentsRect().size())
        self.back(window)

    def test_minimised_in_full_screen_and_back(self):
        for maximized in (False, True):
            with self.subTest(maximized=maximized):
                window = self.app_window()
                if maximized:
                    window.showMaximized()
                self.full(window)
                window.showMinimized()
                self.pump()
                self.assertTrue(window.isMinimized())
                window.restore_window()   # the tray, or a second start of Connect
                self.pump()
                self.assertTrue(window.isFullScreen() and not window.isMinimized())
                self.press(window, F11)
                self.back(window)

    def test_closed_to_the_tray_it_comes_back_at_its_normal_size(self):
        for maximized in (False, True):
            with self.subTest(maximized=maximized):
                window = self.app_window()
                if maximized:
                    window.showMaximized()
                self.full(window)
                with patch.object(window, "tray_available", return_value=True):
                    window.close()
                self.pump()
                self.assertFalse(window.isVisible())
                window.restore_window()
                self.pump()
                self.assertTrue(window.isVisible())
                self.back(window)

    def test_a_second_start_brings_it_forward_as_it_is(self):
        window = self.app_window()
        self.full(window)
        window.restore_window()
        self.pump()
        self.assertTrue(window.isFullScreen())
        self.press(window, F11)
        self.back(window)

    def test_left_by_windows_itself_nothing_of_it_stays(self):
        window = self.app_window()
        self.full(window)
        window.showNormal()
        self.pump()
        self.back(window)
        self.assertIsNone(window.full_screen.before)
        if window.full_screen.buttons is not None:
            self.assertFalse(window.full_screen.buttons.isVisible())

    def test_its_screen_changed_or_went(self):
        window = self.app_window()
        self.full(window)
        geometry, _screen, area = window.full_screen.before
        gone = Mock()   # it was on a screen that is unplugged since
        gone.geometryChanged.disconnect.side_effect = RuntimeError("deleted")
        window.full_screen.before = (geometry, gone, area)
        with patch.object(window, "screen_resized") as fitted:
            window.full_screen.leave()
        fitted.assert_called_once()
        self.assertFalse(window.isFullScreen())

    def test_the_whole_new_screen_is_covered(self):
        window = self.app_window()
        self.full(window)
        gone = Mock()
        gone.geometry.return_value = QRect(0, 0, 500, 400)
        with patch.object(window, "screen", return_value=gone), patch.object(window, "setGeometry") as covered:
            window.full_screen.look_at_screen()
            self.pump()
        covered.assert_called_once_with(QRect(0, 0, 500, 400))

    def test_it_is_never_remembered(self):
        window = self.app_window()
        before = window.store.load()
        self.full(window)
        self.assertEqual(window.store.load(), before)
        window.open_at_default_size()   # how every start opens
        self.assertFalse(window.full_screen.leave() and window.isFullScreen())

    def test_the_menu_enters_and_leaves(self):
        window = self.app_window()
        for words, full in (("Full screen", True), ("Leave full screen", False)):
            window.show_more_menu()
            self.pump()
            row = next(r for r in window.more_menu.rows if getattr(r, "action", None) is window.full_action)
            self.assertEqual((row.words.text(), row.right.text()), (words, "F11"))
            row.click()
            self.pump(3)
            self.assertEqual(window.isFullScreen(), full)
            self.assertEqual(window.more_menu.state, "closed", "no menu fades out where the button was")
        self.back(window)

    def bar_buttons(self, window):
        return window.full_screen.buttons

    def twice(self, widget, at):
        """A double click, and the button up again: else Qt holds it as pressed for every test after this one."""
        QTest.mouseDClick(widget, Qt.MouseButton.LeftButton, pos=at)
        QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=at)

    def test_the_top_bars_buttons_minimise_leave_and_close(self):
        window = self.app_window()
        self.full(window)
        buttons = self.bar_buttons(window)
        self.assertTrue(buttons.isVisible())
        self.assertEqual(buttons.maximize.accessibleName(), "Leave full screen")
        corner = buttons.close_button.mapTo(window, QPoint(buttons.close_button.width(), 0))
        self.assertEqual((corner.x(), corner.y()), (window.width(), 0))
        buttons.maximize.click()
        self.pump()
        self.back(window)
        if not self.custom:
            self.assertFalse(buttons.isVisible(), "Windows' own caption has them again")
            self.assertEqual(window.top_bar.layout().contentsMargins().right(), 16)
        self.full(window)
        buttons.minimize.click()
        self.pump()
        self.assertTrue(window.isMinimized())
        window.restore_window()
        with patch.object(window, "tray_available", return_value=True):
            buttons.close_button.click()
        self.assertFalse(window.isVisible())

    def test_a_double_click_on_the_empty_top_bar_leaves_it(self):
        window = self.app_window()
        empty = QPoint(window.top_bar.width() // 2, 60)
        self.full(window)
        window.refresh_button.setEnabled(False)   # as while it reads: the press goes on to the bar
        window.refreshing.press = lambda: False
        at = window.refresh_button.mapTo(window.top_bar, window.refresh_button.rect().center())
        self.twice(window.top_bar, at)
        self.assertTrue(window.isFullScreen(), "Refresh pressed twice")
        self.twice(window.top_bar, empty)
        self.pump()
        self.back(window)


@unittest.skipUnless(sys.platform == "win32", "Windows messages")
class OwnTitleBarTests(FullScreenTests):
    custom = True
    message, send = staticmethod(TitleBar.message), TitleBar.send

    def bar_buttons(self, window):
        self.assertIsNone(window.full_screen.buttons, "it has its own")
        return window.caption_buttons

    def test_no_edges_no_dragging_and_an_ordinary_button(self):
        window = self.app_window()
        window.showMaximized()
        self.pump()
        self.full(window)
        maximize = window.caption_buttons.maximize.mapTo(window, QPoint(20, 20))
        for point in (QPoint(0, 0), QPoint(0, 400), QPoint(500, 2), QPoint(500, 40), maximize):
            with patch.object(window.title_frame, "logical_point", return_value=point):
                self.assertEqual(self.send(window, self.message(title_bar.WM_NCHITTEST)), (True, title_bar.HTCLIENT))
        self.assertFalse(window.caption_buttons.maximize.property("ncHover"))

    def test_no_maximise_inset_in_full_screen(self):
        window = self.app_window()
        window.showMaximized()
        self.pump()
        rect = (ctypes.c_long * 16)(0, 0, 3840, 2160)
        work = QRect(0, 0, 3840, 2088)
        with patch.object(window.title_frame, "work_area", return_value=work):
            msg = self.message(title_bar.WM_NCCALCSIZE, 1, ctypes.addressof(rect))
            self.send(window, msg)
            self.assertEqual(list(rect[:4]), [0, 0, 3840, 2088], "maximised: the taskbar stays")
            self.full(window)
            rect[3] = 2160
            self.assertEqual(self.send(window, msg), (True, 0))
            self.assertEqual(list(rect[:4]), [0, 0, 3840, 2160], "full screen: all of it")


class ShortcutTests(Keys):
    def refreshing(self, window):
        presses = []
        window.refreshing.press = lambda: presses.append(1) or True
        return presses

    def test_f5_is_the_refresh_button(self):
        window = self.app_window()
        presses = self.refreshing(window)
        for page in (HOME, HELP, SETTINGS):
            self.go(window, page)
            self.press(window, F5)
        self.assertEqual(len(presses), 3)
        window.refresh_button.setEnabled(False)   # it is reading
        self.press(window, F5)
        window.refresh_button.setEnabled(True)
        window.refresh_button.hide()              # the sign-in screens have none
        self.press(window, F5)
        self.assertEqual(len(presses), 3)

    def test_f5_held_down_is_one_press(self):
        window = self.app_window()
        presses = self.refreshing(window)
        for repeat in (False, True, True, True):
            QApplication.sendEvent(window, QKeyEvent(QEvent.Type.KeyPress, F5, Qt.KeyboardModifier.NoModifier, "",
                                                     repeat))
        self.assertEqual(len(presses), 1)

    def test_ctrl_f_and_ctrl_k_are_one_search_on_every_page(self):
        window = self.app_window()
        for page in (HOME, WORLDS, MODS, HELP, SETTINGS):
            for key in (Qt.Key.Key_F, Qt.Key.Key_K):
                with self.subTest(page=page, key=key):
                    window.stack.setFocus()
                    self.go(window, page)
                    self.press(window, key, Qt.KeyboardModifier.ControlModifier)
                    self.assertIs(QApplication.focusWidget(), window.search_panel.typed)
                    self.press(window, ESC)
                    self.assertFalse(window.search_panel.isVisible())
                    self.assertEqual(window.stack.currentIndex(), page, "one step")

    def test_every_page_search_is_found_by_its_name(self):
        """A search field somebody adds later: its accessible name starts with Search or Find, or it is here."""
        window = self.app_window()
        fields = [f for f in window.stack.findChildren(QLineEdit) if "search" in f.placeholderText().lower()
                  or f.placeholderText().startswith("Find ")]
        self.assertGreaterEqual(len(fields), 4)
        self.assertEqual([f.placeholderText() for f in fields if not shortcuts.is_search(f)], [])

    def test_typing_goes_to_the_field_and_the_keys_still_work_there(self):
        window = self.app_window()
        presses = self.refreshing(window)
        self.go(window, HELP)
        box = QPlainTextEdit(window.stack.currentWidget())
        box.show()
        box.setFocus()
        QTest.keyClicks(box, "fF5 ")
        QTest.keyClick(box, Qt.Key.Key_Backspace)
        self.assertEqual(box.toPlainText(), "fF5")
        self.press(window, F5)
        self.press(window, F11)
        self.assertEqual((len(presses), window.isFullScreen()), (1, True))
        self.assertTrue(box.hasFocus())
        self.find(window)
        self.assertIs(QApplication.focusWidget(), window.search_panel.typed)
        self.assertEqual(box.toPlainText(), "fF5")

    def test_a_dialog_keeps_every_key(self):
        window = self.app_window()
        presses = self.refreshing(window)
        box = Dialog(window, "Start a crew", "Name it.", confirm="Start crew")
        field = QLineEdit()
        box.body.addWidget(field)
        box.open()
        box.activateWindow()
        field.setFocus()
        self.pump(2)
        for target in (field, window):   # also when the key still reaches the window under it
            for key, held in ((F5, Qt.KeyboardModifier.NoModifier), (Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier),
                              (F11, Qt.KeyboardModifier.NoModifier)):
                QTest.keyClick(target, key, held)
        self.pump(2)
        self.assertEqual(presses, [])
        self.assertFalse(window.search_field.hasFocus())
        self.assertFalse(window.isFullScreen())
        box.reject()
        box.deleteLater()

    def test_under_the_tour_and_the_guide_nothing_happens(self):
        window = self.app_window()
        presses = self.refreshing(window)
        window.open_guide(0)
        self.pump(2)
        self.press(window, F5)
        self.find(window)
        self.assertEqual(presses, [])
        self.assertFalse(window.search_field.hasFocus())

    def test_help_lists_them(self):
        window = self.app_window()
        words = [w.text() for w in window.views[HELP].shortcuts.findChildren(QLabel)]
        for shortcut in window.findChildren(QShortcut):
            key = shortcut.key().toString().replace("Left", "←").replace("Right", "→")   # "Left" read as the left Alt
            self.assertIn(key, words if key != "Ctrl+F" else " ".join(words))
        self.assertIn("Esc", words)


class EscTests(Keys):
    def test_one_step_at_a_time(self):
        window = self.app_window()
        self.go(window, HELP)
        self.press(window, F11)
        search = window.views[HELP].search
        search.setFocus()
        search.setText("join")
        window.show_more_menu()
        self.pump()
        self.press(window, ESC)
        self.assertFalse(window.more_menu.is_open())
        self.assertEqual((search.text(), window.isFullScreen()), ("join", True))
        self.press(window, ESC)
        self.assertEqual((search.text(), search.hasFocus(), window.isFullScreen()), ("", False, True))
        self.press(window, ESC)
        self.assertFalse(window.isFullScreen())
        self.press(window, ESC)   # and back to where the player came from
        self.assertEqual(window.stack.currentIndex(), HOME)
        self.press(window, ESC)   # nothing left
        self.assertTrue(window.isVisible())
        self.assertEqual(window.stack.currentIndex(), HOME)

    def test_it_goes_back_from_every_page_wherever_the_focus_is(self):
        window = self.app_window()
        for page in range(window.stack.count()):
            if page in (HOME, NEW_WORLD):
                continue
            self.go(window, HOME)
            self.go(window, page)
            if window.stack.currentIndex() != page:
                continue
            view = window.stack.currentWidget()
            spots = [None] + [w for w in view.findChildren(QWidget) if w.isVisible() and w.isEnabled()
                              and w.focusPolicy() != Qt.FocusPolicy.NoFocus and w.focusProxy() is None]
            kinds = {type(spot): spot for spot in spots}
            for kind, spot in kinds.items():
                with self.subTest(page=page, focus=kind.__name__):
                    self.go(window, HOME)
                    self.go(window, page)
                    if spot is not None:
                        spot.setFocus()
                    self.press(window, ESC)
                    window.page_enter.end()
                    self.assertEqual(window.stack.currentIndex(), HOME)

    def test_on_home_it_ends(self):
        window = self.app_window()
        for page in (HOME, WORLDS, HOME):
            self.go(window, page)
        self.press(window, ESC)
        self.assertEqual(window.stack.currentIndex(), HOME)

    def test_a_dialog_closes_wherever_the_focus_is(self):
        window = self.app_window()
        for kind in (QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, Select, QListWidget, QSlider):
            with self.subTest(kind=kind.__name__):
                box = Dialog(window, "Start a crew", "Name it.", confirm="Start crew")
                control = kind()
                box.body.addWidget(control)
                box.open()
                self.pump(2)
                control.setFocus()
                QTest.keyClick(control, ESC)
                self.pump(2)
                self.assertFalse(box.isVisible())
                box.deleteLater()

    def test_words_typed_in_a_field_stay(self):
        window = self.app_window()
        self.go(window, HOME)
        self.go(window, HELP)
        box = QPlainTextEdit(window.stack.currentWidget())
        box.show()
        box.setFocus()
        QTest.keyClicks(box, "half a question")
        self.press(window, ESC)
        self.assertEqual((box.toPlainText(), box.hasFocus()), ("half a question", False))
        self.assertEqual(window.stack.currentIndex(), HELP)
        self.press(window, ESC)
        self.assertEqual(window.stack.currentIndex(), HOME)

    def test_the_search_closes_first_also_without_the_focus(self):
        window = self.app_window()
        self.go(window, HOME)
        self.go(window, HELP)
        self.find(window)
        window.stack.setFocus()
        self.press(window, ESC)
        self.assertFalse(window.search_panel.isVisible())
        self.assertEqual(window.stack.currentIndex(), HELP)

    def test_unsaved_changes_are_asked_about(self):
        window = self.app_window()
        self.go(window, HOME)
        self.go(window, HELP)
        with patch.object(window, "may_leave_world", return_value=False) as asked:
            self.press(window, ESC)
        asked.assert_called_once()
        self.assertEqual(window.stack.currentIndex(), HELP)

    def test_a_dialog_over_it_keeps_the_page(self):
        window = self.app_window()
        self.go(window, HOME)
        self.go(window, HELP)
        box = Dialog(window, "Start a crew", "Name it.", confirm="Start crew")
        box.open()
        self.pump(2)
        window.keys.escape(QKeyEvent(QEvent.Type.KeyPress, ESC, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(window.stack.currentIndex(), HELP)
        box.reject()
        box.deleteLater()

    def test_held_down_it_is_one_step(self):
        window = self.app_window()
        self.press(window, F11)
        QApplication.sendEvent(window, QKeyEvent(QEvent.Type.KeyPress, ESC, Qt.KeyboardModifier.NoModifier, "", True))
        self.assertTrue(window.isFullScreen())

    def test_the_tour_guide_and_update_card_close_first_even_without_the_focus(self):
        window = self.app_window()
        self.press(window, F11)
        for name, open_ in (("guide", lambda: window.open_guide(0)), ("tour", lambda: window.open_tour(0)),
                            ("update_card", window.check_updates)):
            for focused in (True, False):
                with self.subTest(name, focused=focused):
                    open_()
                    self.pump(2)
                    layer = getattr(window, name)
                    self.assertTrue(layer.isVisible())
                    if not focused:
                        window.stack.setFocus()
                    self.press(window, ESC)
                    QTest.qWait(400)
                    self.assertFalse(layer.isVisible())
                    self.assertTrue(window.isFullScreen())

    def test_a_dialog_closes_first(self):
        window = self.app_window()
        self.press(window, F11)
        box = Dialog(window, "Start a crew", "Name it.", confirm="Start crew")
        box.open()
        self.pump(2)
        QTest.keyClick(box, ESC)
        self.pump(2)
        self.assertFalse(box.isVisible())
        self.assertTrue(window.isFullScreen())
        box.deleteLater()

    def test_a_mods_details_close_first_also_for_the_search(self):
        from sharever_connect.views.mod_sheet import ModSheet
        from tests.test_mod_sheet import full_item
        window = self.app_window()
        self.go(window, MODS)
        self.press(window, F11)
        with patch.object(ModSheet, "load", lambda self: None):
            sheet = ModSheet.show_over(window.views[MODS], full_item())
            self.pump(2)
            self.find(window)
            self.assertTrue(sheet.closing and window.search_panel.isVisible())
            self.press(window, ESC)
            self.assertFalse(window.search_panel.isVisible())
            QTest.qWait(400)
            sheet = ModSheet.show_over(window.views[MODS], full_item())
            self.pump(2)
        window.stack.setFocus()
        self.press(window, ESC)
        self.assertTrue(sheet.closing)
        self.assertTrue(window.isFullScreen())

    def test_new_worlds_question_still_comes_before_anything(self):
        window = self.app_window()
        self.go(window, NEW_WORLD)
        view = window.views[NEW_WORLD]
        self.press(window, F11)
        view.name_field.setText("Night")
        view.name_field.setFocus()
        with patch("sharever_connect.views.create_world.Dialog") as asked, \
                patch.object(type(view.draft), "touched", lambda self: True):
            asked.return_value.exec.return_value = 0   # Keep editing
            self.press(window, ESC)
        asked.assert_called_once()
        self.assertEqual((view.name_field.text(), window.isFullScreen()), ("Night", True))

    def test_settings_steps_back_first(self):
        window = self.app_window()
        self.go(window, SETTINGS)
        view = window.views[SETTINGS]
        view.open_section("more")
        self.press(window, F11)
        QTest.keyClick(view, ESC)
        self.assertIsNone(view.section)
        self.assertTrue(window.isFullScreen())


for _name in ("test_during_a_page_change_the_page_is_simply_there", "test_ten_quick_presses_end_at_the_normal_size",
              "test_a_second_start_brings_it_forward_as_it_is", "test_a_held_f11_is_one_press",
              "test_its_screen_changed_or_went", "test_the_whole_new_screen_is_covered",
              "test_it_is_never_remembered", "test_the_menu_enters_and_leaves"):
    setattr(OwnTitleBarTests, _name, None)   # the same with either title bar: once is enough


CHILD = "SHAREVER_KEYS_CHILD"
SCREENS = [{"name": "4K", "x": 0, "y": 0, "width": 3840, "height": 2160, "logicalDpi": 144, "logicalBaseDpi": 96,
            "dpr": 1},
           {"name": "Second", "x": 3840, "y": 0, "width": 1920, "height": 1080, "logicalDpi": 96, "logicalBaseDpi": 96,
            "dpr": 1}]


class TwoScreenTests(Keys):
    def test_each_screen_at_its_own_scale(self):
        """A 4K screen at 150 % and a second one at 100 %, made up for Qt's offscreen platform."""
        if not os.environ.get(CHILD):
            folder = tempfile.mkdtemp(dir=ROOT)
            self.addCleanup(__import__("shutil").rmtree, folder, True)
            screens = Path(folder, "screens.json")
            screens.write_text(json.dumps({"screens": SCREENS}), encoding="utf-8")
            env = dict(os.environ, **{CHILD: "1"}, QT_ENABLE_HIGHDPI_SCALING="1", QT_USE_PHYSICAL_DPI="0",
                       QT_QPA_PLATFORM="offscreen:configfile=" + os.path.relpath(screens).replace(os.sep, "/"))
            child = subprocess.run([sys.executable, "-m", "unittest", "tests.test_shortcuts.TwoScreenTests"], env=env,
                                   capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
            self.assertEqual(child.returncode, 0, child.stderr[-3000:])
            self.assertNotIn("skipped", child.stderr)
            return
        self.assertEqual([s.devicePixelRatio() for s in QApplication.screens()], [1.5, 1.0])
        # Read before there is a window: Python's object for a screen can go with a window that asked for it.
        screens = [(s.name(), s.geometry()) for s in QApplication.screens()]
        window = self.app_window()
        for name, geometry in screens:
            for maximized in (False, True):
                with self.subTest(name, maximized=maximized):
                    window.showNormal()
                    corner = geometry.topLeft()
                    window.setGeometry(QRect(corner + QPoint(60, 50), NORMAL.size()))
                    self.pump(3)
                    self.assertEqual(window.screen().name(), name)
                    before = window.geometry()
                    if maximized:
                        window.showMaximized()
                        self.pump()
                    self.press(window, F11)
                    self.assertEqual(window.geometry(), geometry)
                    self.press(window, F11)
                    self.assertEqual((window.geometry(), window.isMaximized()), (before, False))
                    self.assertEqual(window.screen().name(), name)


if __name__ == "__main__":
    unittest.main()
