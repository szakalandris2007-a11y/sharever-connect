"""Windows' permission for a world's firewall rules is asked for at the press of Start (25 Dec: a friend's start failed
because Windows asked minutes later, when nobody was at the PC). What the rules are never changes here."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import ark_firewall
from sharever_connect.ark_hosting import Ports
from sharever_connect.preparation_io import PrepareError, PromptMissed
from sharever_connect.views import firewall_first

PORTS = Ports(7777, 27015, 32330)


def at_once(owner, key, work, done, failed=None):
    try:
        result = work()
    except Exception as error:
        failed(error)
    else:
        done(result)
    return True


class RulesTests(unittest.TestCase):
    def ends(self, statuses, **setup):
        """How ensure_rules ends, and how often Windows was about to ask."""
        asked = []
        with patch.object(ark_firewall, "_status", side_effect=statuses), \
                patch.object(ark_firewall, "_powershell", return_value="powershell"), \
                patch.object(ark_firewall, "run_setup", **setup) as run:
            try:
                ark_firewall.ensure_rules("exe", PORTS, lambda: asked.append(run.call_count))
            except PrepareError as error:
                return type(error), str(error), asked
        return None, "", asked

    def test_each_reason_has_its_own_words(self):
        for (statuses, setup), wanted in (
                (([0], {}), (None, "", [])),
                (([2, 0], {"return_value": 0}), (None, "", [0])),
                (([2], {"side_effect": PromptMissed("no")}), (PromptMissed, ark_firewall.MISSED, [0])),
                (([2, 2], {"return_value": 0}), (PrepareError, ark_firewall.NOT_APPLIED, [0])),
                (([2], {"side_effect": PrepareError("P01")}), (PrepareError, ark_firewall.NOT_APPLIED, [0])),
                (([3], {}), (PrepareError, ark_firewall.FIREWALL_OFF, [])),
                (([1], {}), (PrepareError, ark_firewall.UNREAD, [])),
                ((OSError(), {}), (PrepareError, ark_firewall.UNREAD, []))):
            with self.subTest(statuses=statuses, setup=setup):
                self.assertEqual(self.ends(statuses, **setup), wanted)

    def test_a_missed_prompt_never_sends_the_player_to_the_firewall_settings(self):
        self.assertNotIn("Windows Firewall", ark_firewall.MISSED)   # views/repairs offers them on those words


class AskFirstTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window, self.toasts = QWidget(), []
        self.window.resize(1000, 700)
        self.addCleanup(self.window.deleteLater)
        self.ctx = SimpleNamespace(toast=lambda *words: self.toasts.append(words), firewall_dialog=None,
                                   hosting=SimpleNamespace(evidence=None, start_failure=None))
        self.enterContext(patch.object(firewall_first, "read_later", at_once))
        self.enterContext(patch.object(firewall_first, "server_program", lambda ctx: "exe"))

    def press(self, status):
        with patch.object(ark_firewall, "_status", return_value=status):
            firewall_first.ask_first(self.ctx, self.window)
        return self.ctx.firewall_dialog

    def test_nothing_shows_when_the_rules_are_there_or_windows_didnt_say(self):
        self.assertIsNone(self.press(0))
        self.assertIsNone(self.press(1))
        self.assertEqual(self.toasts, [])

    def test_a_firewall_that_is_off_is_said(self):
        self.assertIsNone(self.press(3))
        self.assertEqual(self.toasts, [("Windows Firewall is off", ark_firewall.FIREWALL_OFF, "warning")])

    def test_it_says_what_to_press_and_asks_again_after_a_miss(self):
        dialog = self.press(2)
        self.assertEqual(dialog.confirm_button.text(), "Continue")
        self.assertIn("then Yes", dialog.detail.text())
        with patch.object(ark_firewall, "ensure_rules", side_effect=PromptMissed(ark_firewall.MISSED)):
            dialog.accept()
        self.assertEqual((dialog.heading.text(), dialog.detail.text(), dialog.confirm_button.text(),
                          dialog.confirm_button.isEnabled()),
                         (firewall_first.MISSED_TITLE, firewall_first.MISSED, "Ask again", True))
        self.assertIs(self.press(2), dialog)                          # one question at a time
        with patch.object(ark_firewall, "ensure_rules") as rules:
            dialog.accept()
        rules.assert_called_once()
        self.assertIsNone(self.ctx.firewall_dialog)

    def test_it_goes_when_the_start_ended(self):
        dialog = self.press(2)
        dialog.look()
        self.assertIs(self.ctx.firewall_dialog, dialog)
        self.ctx.hosting.start_failure = {"reason": "x"}
        dialog.look()
        self.assertIsNone(self.ctx.firewall_dialog)
        self.assertIsNone(self.press(2))


if __name__ == "__main__":
    unittest.main()
