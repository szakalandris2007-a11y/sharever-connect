"""build13 feedback: the mouse's back button goes back one page, anywhere in the window; inside New world it
goes back a step first."""
import unittest

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from sharever_connect.views.common import FRIENDS, HELP, HOME, WORLDS
from tests import test_ui


def back_press(widget):
    event = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(5, 5), widget.mapToGlobal(QPointF(5, 5)),
                        Qt.MouseButton.BackButton, Qt.MouseButton.BackButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)


class BackButtonTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def pump(self, times=6):
        for _ in range(times):
            self.app.processEvents()

    def test_back_goes_one_page_back_from_anywhere_in_the_window(self):
        from sharever_connect.components import install_guard
        install_guard(self.app)
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        for page in (WORLDS, FRIENDS, HELP):
            window.open_view(page)
            self.pump()
        deep = window.views[HELP]
        back_press(deep)   # a press on the page itself, passed up through its parents: counts once
        self.pump()
        self.assertEqual(window.stack.currentIndex(), FRIENDS)
        back_press(window.sidebar)
        self.pump()
        self.assertEqual(window.stack.currentIndex(), WORLDS)
        back_press(window)
        self.pump()
        self.assertEqual(window.stack.currentIndex(), HOME)
        back_press(window)
        self.pump()
        self.assertEqual(window.stack.currentIndex(), HOME, "nothing before the first page")
