"""Polish (idle CPU): a turning arc that nobody can see doesn't tick. The sign-in setup row's mark and the busy
buttons' spinners turn only while they are on screen."""
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect.components import Spinner, apply_theme


class IdleTimerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.enterContext(patch("sharever_connect.views.signin.reduces_motion", return_value=False))
        self.enterContext(patch("sharever_connect.components.reduces_motion", return_value=False))

    def holder(self):
        box = QWidget()
        box.resize(100, 100)
        self.addCleanup(box.deleteLater)
        return box

    def test_a_setup_mark_turns_only_while_on_screen(self):
        from sharever_connect.views.signin import StepMark
        box = self.holder()
        mark = StepMark()
        mark.setParent(box)
        mark.set_state("now")
        self.assertFalse(mark.turn.isActive(), "hidden: no ticks")
        box.show()
        self.app.processEvents()
        self.assertTrue(mark.turn.isActive(), "on screen: it turns")
        box.hide()
        self.app.processEvents()
        self.assertFalse(mark.turn.isActive(), "its page hidden: it rests")
        box.show()
        self.app.processEvents()
        self.assertTrue(mark.turn.isActive())
        mark.set_state("done", animate=False)
        self.assertFalse(mark.turn.isActive())

    def test_spinners_rest_when_none_is_on_screen(self):
        box = self.holder()
        spinner = Spinner(box)
        box.show()
        self.app.processEvents()
        self.assertTrue(Spinner._timer.isActive())
        box.hide()
        Spinner._turn()
        self.assertFalse(Spinner._timer.isActive(), "nothing to turn: the shared timer rests")
        box.show()
        self.app.processEvents()
        self.assertTrue(Spinner._timer.isActive(), "a spinner shown again starts it")
        self.assertTrue(spinner.isVisible())
