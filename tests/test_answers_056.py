"""Small faults of 0.5.5 fixed in 0.5.6: an answer to a press stays in sight, sizes past a thousand GB, a world found
under either of its keys, and unsaved changes asked about before signing out and before trying a start again."""
import unittest
import uuid
from unittest import mock

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QWidget

from sharever_connect.components import Dialog, label
from sharever_connect.views.state import GIB, size_text
from sharever_connect.views.worlds import key_of
from tests import test_ui


class Words(unittest.TestCase):
    def test_a_thousand_gb_is_a_tb(self):
        for size, words in ((None, "Unknown"), (850 * 1024**2, "850 MB"), (22.14 * GIB, "22.1 GB"),
                            (999 * GIB, "999 GB"), (1133 * GIB, "1.1 TB")):
            self.assertEqual(size_text(size), words)

    def test_a_world_is_found_under_either_key(self):
        world = uuid.UUID(int=77)
        kept, listed = ("local", world.hex), ("web", str(world))
        self.assertEqual(key_of({kept: 1}, listed), kept)
        self.assertEqual(key_of({listed: 1, kept: 2}, listed), listed)
        self.assertIsNone(key_of({("local", "my-own-world"): 1}, listed))
        self.assertIsNone(key_of({("local", "one"): 1}, ("local", "two")), "two names that aren't ids")


class InSight(test_ui.ScreenTests):
    locals().update({name: None for name in dir(test_ui.ScreenTests) if name.startswith("test_")})

    def open(self, height):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        box = Dialog(window, "Change the password", "One line.")
        self.addCleanup(box.deleteLater)
        tall = QWidget()
        tall.setFixedHeight(height)
        box.body.addWidget(tall)
        box.why = label("", "warning-small", wrap=True)
        box.why.hide()
        box.keep_in_sight(box.why)
        box.show()
        for _ in range(4):
            self.app.processEvents()
        return box

    def refuse(self, box):
        box.why.setText("ARK doesn’t take that password. " * 6)
        box.why.show()
        for _ in range(4):
            self.app.processEvents()
        place = QRect(box.why.mapTo(box, QPoint(0, 0)), box.why.size())
        self.assertTrue(box.rect().contains(place))
        self.assertGreaterEqual(place.height(), box.why.heightForWidth(place.width()), "whole")
        button = box.confirm_button.mapTo(box, QPoint(0, 0)).y()
        self.assertLessEqual(place.bottom(), button)
        self.assertLess(button - place.bottom(), 40, "right above the buttons")

    def test_an_answer_stands_above_the_buttons(self):
        box = self.open(120)
        self.assertIsNone(box.scroller)
        self.refuse(box)

    def test_also_while_the_rest_scrolls(self):
        box = self.open(3000)
        self.assertIsNotNone(box.scroller)
        self.assertFalse(box.scroller.isAncestorOf(box.why))
        self.refuse(box)
        self.assertLessEqual(box.height(), box.room(box.screen().availableGeometry()) + 1)

    def test_signing_out_asks_about_unsaved_changes(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        rows = mock.Mock()
        with mock.patch.object(window, "sign_out_rows", return_value=rows), \
                mock.patch("sharever_connect.window.may_quit", return_value=False) as may:
            window.ask_sign_out()
            rows.ask_sign_out.assert_not_called()
            may.return_value = True
            may.call_args.args[1]()   # what goes on once they are saved
            rows.ask_sign_out.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
