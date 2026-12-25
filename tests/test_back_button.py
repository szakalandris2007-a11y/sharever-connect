"""build13 feedback: the mouse's back button goes back one page, anywhere in the window; inside New world it
goes back a step first. 0.5.6: the forward button takes the step again."""
import itertools
import unittest

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from sharever_connect.views.common import FRIENDS, HELP, HOME, HOSTING, NEW_WORLD, WORLDS
from tests import test_ui, test_unsaved


PRESSES = itertools.count(1)


def back_press(widget, side=Qt.MouseButton.BackButton):
    event = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(5, 5), widget.mapToGlobal(QPointF(5, 5)),
                        side, side, Qt.KeyboardModifier.NoModifier)
    event.setTimestamp(next(PRESSES))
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

    def test_forward_takes_the_step_back_again(self):
        from sharever_connect.components import install_guard
        install_guard(self.app)
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        at = window.stack.currentIndex
        for page in (WORLDS, FRIENDS):
            window.open_view(page)
        side = Qt.MouseButton.ForwardButton
        back_press(window, side)
        self.assertEqual(at(), FRIENDS, "nothing to go forward to")
        back_press(window)
        self.pump()
        back_press(window)
        self.pump()
        self.assertEqual(at(), HOME)
        for page in (WORLDS, FRIENDS, FRIENDS):
            back_press(window, side)
            self.pump()
            self.assertEqual(at(), page)
        back_press(window)
        self.assertEqual(at(), WORLDS, "forward leaves its way back")
        window.open_view(HELP)
        back_press(window, side)
        self.assertEqual(at(), HELP, "a page opened by hand starts anew")
        back_press(window)
        self.assertEqual(at(), WORLDS)


class WorldTrailTests(test_unsaved.UnsavedCase):
    locals().update({n: None for n in dir(test_unsaved.UnsavedCase) if n.startswith("test_")})

    def at(self):
        return self.window.stack.currentIndex(), self.page.key, self.page.tab

    def test_a_world_is_found_again_on_its_tab(self):
        back, forward = self.window.go_back_page, self.window.go_forward_page
        self.show(self.key)
        self.page.show_tab("people")
        self.window.open_view(HOME)
        self.assertTrue(back())
        self.assertEqual(self.at(), (HOSTING, self.key, "people"))
        self.page.back.click()   # its own "‹ Worlds" is a step back too
        self.assertEqual(self.window.stack.currentIndex(), WORLDS)
        self.assertTrue(forward())
        self.assertEqual(self.at(), (HOSTING, self.key, "people"))
        self.assertTrue(forward())
        self.assertEqual(self.window.stack.currentIndex(), HOME)

    def test_from_world_to_world_and_back(self):
        self.show(self.key)
        self.page.show_tab("mods")
        self.view.select(self.other)
        self.pump()
        self.assertEqual(self.page.key, self.other)
        self.window.go_back_page()
        self.assertEqual(self.at(), (HOSTING, self.key, "mods"))
        self.window.go_forward_page()
        self.assertEqual(self.page.key, self.other)

    def test_a_world_that_is_gone_is_passed_over(self):
        self.window.open_view(HOME)
        self.window.open_view(WORLDS)
        self.show(self.key)
        self.window.open_view(HOME)
        self.view.rows_by_key = lambda: {}
        self.window.go_back_page()
        self.assertEqual(self.window.stack.currentIndex(), WORLDS)

    def test_a_search_comes_back(self):
        self.show(self.key)
        self.page.show_tab("settings")
        self.pump()
        tab = self.page.settings_tab
        tab.search_for("gather")
        self.window.go_back_page()
        self.assertEqual((tab.search.text(), self.at()[0]), ("", HOSTING))
        self.window.go_forward_page()
        self.assertEqual(tab.search.text(), "gather")

    def test_new_world_and_forward(self):
        self.window.open_view(WORLDS)
        self.window.open_view(NEW_WORLD)
        self.window.go_back_page()
        self.assertEqual(self.window.stack.currentIndex(), WORLDS)
        self.window.go_forward_page()
        self.assertEqual(self.window.stack.currentIndex(), NEW_WORLD)
        self.window.go_back_page()
        self.window.go_back_page()
        self.assertNotIn(self.window.stack.currentIndex(), (WORLDS, NEW_WORLD))


if __name__ == "__main__":
    unittest.main()
