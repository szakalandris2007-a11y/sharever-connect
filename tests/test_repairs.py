"""An error whose cure Connect knows has the button for it: in a message and on the card of a failed start."""
import unittest
from types import SimpleNamespace
from unittest import mock

from sharever_connect.ark_workshop import PrepareError   # noqa: F401 - its words are what players read
from sharever_connect.ark_worlds import CHECK_PLACE, CHECK_TITLE
from sharever_connect.views import repairs
from sharever_connect.views.repairs import repair
from tests import test_ui


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.window = mock.Mock()
        self.ctx = SimpleNamespace(window=self.window)

    def button(self, words):
        found = repair(self.ctx, words)
        return found[0] if found else None

    def test_what_an_error_says_becomes_its_button(self):
        with mock.patch.object(repairs.os, "name", "nt"):
            for words, button in (
                    (f"The server files are damaged. {CHECK_PLACE}.", CHECK_TITLE),
                    ("There isn’t enough free space for a backup. Free some space and try again.", "Free up space"),
                    ("There isn’t enough free space on C: for this mod. Free up space there, then try again.",
                     "Free up space"),
                    ("Windows Firewall is off for this world. Turn it back on, then try again.", "Open Windows Firewall"),
                    ("Sharever didn’t let this PC see your friends’ worlds. Sign in again.", "Sign in"),
                    ("ARK was opened, so Connect stopped adding mods. Close ARK, then press Get mods ready again.",
                     "Show ARK"),
                    ("You’re offline. Go online to host.", "Go online")):
                self.assertEqual(self.button(words), button, words)

    def test_nothing_is_promised_where_words_are_all_there_is(self):
        for words in ("", "The download didn’t finish. Check your internet connection and try again.",
                      "Sign in to Steam on this PC first, then try again.", "Restart your PC, then try again."):
            self.assertIsNone(self.button(words), words)
        self.assertIsNone(repair(SimpleNamespace(), f"{CHECK_PLACE}."))

    def test_windows_own_pages_are_not_offered_elsewhere(self):
        with mock.patch.object(repairs.os, "name", "posix"):
            self.assertIsNone(self.button("Free up space, then try again."))

    def test_the_press_does_it(self):
        repair(self.ctx, "Sign in again.")[1]()
        self.window.request_signin.assert_called_once_with()
        repair(self.ctx, f"{CHECK_PLACE}.")[1]()
        self.assertEqual(self.window.take_me_there.call_args.args[1], f"setting:{CHECK_TITLE}")
        repair(self.ctx, "Go online first.")[1]()
        self.window.change_appear_offline.assert_called_once_with(False)


class WindowTests(test_ui.ScreenTests):
    locals().update({name: None for name in dir(test_ui.ScreenTests) if name.startswith("test_")})

    def test_an_error_message_has_the_button_and_others_stay_as_they_are(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        with mock.patch.object(window.toasts, "show") as show:
            window.toast("World not started", f"The server files are damaged. {CHECK_PLACE}.", "error")
            self.assertEqual(show.call_args.args[3][0], CHECK_TITLE)
            undo = ("Undo", lambda: None)
            window.toast("World not started", f"{CHECK_PLACE}.", "error", undo)
            self.assertIs(show.call_args.args[3], undo)
            window.toast("Done", f"{CHECK_PLACE}.", "success")
            self.assertIsNone(show.call_args.args[3])


if __name__ == "__main__":
    unittest.main()
