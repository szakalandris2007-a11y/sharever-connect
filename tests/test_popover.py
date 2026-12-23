"""The shared Popover (build9 feedback: menus that jumped, flickered and opened again when their own button was
pressed to close them). The behaviour matrix runs once on the component, then every real popup is opened and
closed through its own button."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from sharever_connect import popover as pop
from sharever_connect.popover import Chevron, PopMenu, Popover
from sharever_connect.views.common import HOME, SETTINGS
from tests.test_settings_crash import Base


def settle(popup):
    popup.motion.finish()
    QApplication.processEvents()


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(900, 600)
        layout = QVBoxLayout(self)
        self.a = QPushButton("A")
        self.b = QPushButton("B")
        self.away = QPushButton("Somewhere else")
        for item in (self.a, self.b, self.away):
            layout.addWidget(item)
        layout.addStretch()
        self.pa = Popover(self.a, QLabel("Panel A\nwith two lines"), "a", width=240)
        self.pb = Popover(self.b, QLabel("Panel B"), "b", width=200)
        self.pa.chevron = Chevron()
        self.opens = {"a": 0, "b": 0}

        def opener(name, popup):
            def run():
                self.opens[name] += 1
                popup.open()
            return run

        self.a.clicked.connect(opener("a", self.pa))
        self.b.clicked.connect(opener("b", self.pb))


class PopoverMatrixTests(Base):
    def setUp(self):
        self.host = Host()
        self.host.show()
        self.addCleanup(self.host.close)
        self.addCleanup(self.host.pa.hide_now)
        self.addCleanup(self.host.pb.hide_now)
        self.pump()

    def click(self, widget, point=None):
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         point or widget.rect().center())
        self.pump(2)

    def opened(self, popup):
        self.click(popup.trigger)
        settle(popup)
        popup.opened_at -= 5   # past the double-click guard
        self.assertEqual(popup.state, "open")

    def test_pressing_the_button_again_closes_and_never_reopens(self):
        pa = self.host.pa
        self.opened(pa)
        self.click(self.host.a)
        self.assertEqual(pa.state, "closing")
        settle(pa)
        self.assertEqual(pa.state, "closed")
        self.assertFalse(QWidget.isVisible(pa))
        self.assertEqual(self.host.opens["a"], 1, "the button must not have opened it again")

    def test_a_click_outside_and_esc_close_it(self):
        pa = self.host.pa
        self.opened(pa)
        self.click(self.host.away)
        settle(pa)
        self.assertEqual(pa.state, "closed")
        self.opened(pa)
        QApplication.sendEvent(self.host, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        settle(pa)
        self.assertEqual(pa.state, "closed")

    def test_another_button_closes_this_one_and_opens_its_own(self):
        self.opened(self.host.pa)
        self.click(self.host.b)
        settle(self.host.pa)
        settle(self.host.pb)
        self.assertEqual(self.host.pa.state, "closed")
        self.assertEqual(self.host.pb.state, "open")

    def test_double_and_triple_clicks_leave_it_open_without_a_flash(self):
        pa = self.host.pa
        for clicks in (2, 3):
            for _ in range(clicks):
                self.click(self.host.a)
            self.assertIn(pa.state, ("opening", "open"), f"{clicks} quick clicks")
            settle(pa)
            self.assertEqual(pa.state, "open")
            pa.hide_now()
            settle(pa)

    def test_five_fast_clicks_end_fully_open_or_fully_closed(self):
        pa = self.host.pa
        for _ in range(5):
            self.click(self.host.a)
            pa.opened_at -= 5   # each click counts, as with a slow double-click setting
        settle(pa)
        self.assertIn(pa.state, ("open", "closed"))
        self.assertEqual(pa.motion.value, 1.0 if pa.state == "open" else 0.0)
        self.assertEqual(QWidget.isVisible(pa), pa.state == "open")

    def test_a_press_while_closing_opens_again_from_where_it_is(self):
        pa = self.host.pa
        self.opened(pa)
        with patch.object(pop, "_reduced", return_value=False):
            self.click(self.host.a)
            self.assertEqual(pa.state, "closing")
            pa.motion.animation.setCurrentTime(pop.CLOSE_MS // 2)
            middle = pa.motion.value
            self.assertTrue(0.0 < middle < 1.0)
            self.click(self.host.a)
            self.assertEqual(pa.state, "opening")
            self.assertAlmostEqual(pa.motion.animation.startValue(), middle, places=3)
        settle(pa)
        self.assertEqual(pa.state, "open")

    def test_the_window_moving_or_losing_focus_closes_it(self):
        pa = self.host.pa
        self.opened(pa)
        self.host.move(self.host.pos() + QPoint(30, 0))
        self.pump(2)
        settle(pa)
        self.assertEqual(pa.state, "closed")
        self.opened(pa)
        QApplication.sendEvent(self.host, QEvent(QEvent.Type.WindowDeactivate))
        settle(pa)
        self.assertEqual(pa.state, "closed")

    def test_the_chevron_turns_with_it_and_back_from_where_it_is(self):
        pa = self.host.pa
        self.opened(pa)
        pa.chevron.motion.finish()
        self.assertEqual(pa.chevron.angle, 180)
        self.click(self.host.a)
        pa.chevron.motion.finish()
        self.assertEqual(pa.chevron.angle, 0)

    def test_it_stays_inside_the_window_and_starts_from_the_corner_nearest_its_button(self):
        pa = self.host.pa
        self.opened(pa)
        self.assertTrue(self.host.rect().contains(pa.geometry()))
        self.assertGreaterEqual(pa.geometry().top(), self.host.a.geometry().bottom() + pop.GAP)
        self.assertEqual(pa.origin.y(), 0)

    def test_it_never_leaves_the_app_filter_behind(self):
        pa = self.host.pa
        self.opened(pa)
        self.assertTrue(pa.watching)
        pa.hide_now()
        settle(pa)
        self.assertFalse(pa.watching)


class PopMenuTests(Base):
    def test_actions_rows_checks_and_esc(self):
        host = Host()
        host.show()
        self.addCleanup(host.close)
        menu = PopMenu(host.a)
        chosen = []
        first = menu.addAction("First", lambda: chosen.append("first"))
        menu.addSeparator()
        second = menu.addAction("Second")
        second.setCheckable(True)
        second.setChecked(True)
        second.triggered.connect(lambda: chosen.append("second"))
        hidden = menu.addAction("Hidden")
        hidden.setVisible(False)
        host.activateWindow()
        self.pump()
        menu.open()
        settle(menu)
        rows = [row for row in menu.rows if isinstance(row, pop.MenuRow)]
        self.assertEqual([row.words.text() for row in rows], ["First", "Second"])
        # Mouse only (the owner, build11): a row never takes the focus or shows a keyboard highlight.
        self.assertTrue(all(row.focusPolicy() == Qt.FocusPolicy.NoFocus for row in rows))
        self.assertNotIn(host.focusWidget(), rows)
        QTest.mouseClick(rows[1], Qt.MouseButton.LeftButton)
        self.pump(3)
        settle(menu)
        self.assertEqual(chosen, ["second"])
        self.assertEqual(menu.state, "closed")
        self.assertEqual(menu.actions()[0], first)
        menu.open()   # Esc still closes it
        settle(menu)
        QTest.keyClick(host, Qt.Key.Key_Escape)
        self.pump(3)
        settle(menu)
        self.assertEqual(menu.state, "closed")


class RealPopupTests(Base):
    def popups(self, window):
        home = window.views[HOME]
        pill = getattr(home, "connection", None)
        found = [("more", window.more_button, lambda: window.more_menu),
                 ("bell", window.bell, lambda: window.notes_panel.menu)]
        self.assertIsNotNone(pill)
        found.append(("pill", pill, lambda: pill.panel))
        return found

    def test_every_popup_opens_and_its_button_closes_it(self):
        window = self.window()
        window.resize(1360, 900)
        self.pump(4)
        for name, trigger, popup_of in self.popups(window):
            with self.subTest(popup=name):
                QTest.mouseClick(trigger, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                 trigger.rect().center())
                self.pump(3)
                popup = popup_of()
                self.assertIsNotNone(popup, name)
                settle(popup)
                self.assertEqual(popup.state, "open", name)
                self.assertTrue(window.rect().contains(popup.geometry()), name)
                popup.opened_at -= 5
                QTest.mouseClick(trigger, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                 trigger.rect().center())
                self.pump(3)
                settle(popup)
                self.assertEqual(popup.state, "closed", f"{name} opened again")
        window.hide()

    def test_a_settings_select_opens_its_list_and_closes_from_the_field(self):
        window = self.window()
        window.open_view(SETTINGS)
        window.page_enter.tween.finish()
        settings = window.views[SETTINGS]
        select = getattr(settings, "auto_stop_time", None)
        if select is None:
            self.skipTest("no select on this Settings page")
        settings.groups["Hosting on this PC"].set_expanded(True, animate=False)
        self.pump(6)
        select.showPopup()
        menu = select.popup_list()
        settle(menu)
        self.assertEqual(menu.state, "open")
        select.chevron.motion.finish()
        self.assertEqual(select.chevron.angle, 180)
        menu.opened_at -= 5
        QTest.mouseClick(select, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, select.rect().center())
        self.pump(3)
        settle(menu)
        self.assertEqual(menu.state, "closed")
        before = select.currentIndex()
        select.showPopup()
        settle(menu)
        target = (before + 1) % select.count()
        rows = [row for row in menu.rows if isinstance(row, pop.MenuRow)]
        rows[target].click()
        self.pump(3)
        settle(menu)
        self.assertEqual(select.currentIndex(), target)
        window.hide()


if __name__ == "__main__":
    unittest.main()
