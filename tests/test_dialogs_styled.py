"""Every message looks like Connect's other dialogs (redesign phase 5): no Windows message box once the theme is
on, and the server-files question never downloads 36 GB on a stray Enter."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from sharever_connect import command_qt, components
from sharever_connect.components import Dialog, apply_theme


class StyledDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_a_message_is_a_connect_dialog_with_one_ok(self):
        shown = []
        with patch.object(Dialog, "exec", lambda dialog: shown.append(dialog) or 1), \
                patch.object(QMessageBox, "exec", side_effect=AssertionError("a Windows message box")):
            components.dialog(None, "Couldn’t open your browser", "Open sharever.app in your browser.", warning=True)
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0].heading.text(), "Couldn’t open your browser")
        self.assertIsNone(shown[0].cancel_button)
        self.assertEqual(shown[0].confirm_button.text(), "OK")
        shown[0].deleteLater()

    def answer(self, result):
        jobs = command_qt.CommandJobs.__new__(command_qt.CommandJobs)
        work = SimpleNamespace(lease=SimpleNamespace(is_set=lambda: False), device="pc")
        jobs.worker = SimpleNamespace(closed=False, work=work, device=SimpleNamespace(command_identity="pc"))
        jobs.install_prompt = (SimpleNamespace(deleteLater=lambda: None), work)
        finished, executed = [], []
        jobs._finish = lambda w, outcome: finished.append(outcome)
        jobs._execute = lambda *a, allow_install: executed.append(allow_install) or True
        jobs._installation_answer(work, "root", (), result)
        return finished, executed

    def test_download_goes_ahead_only_on_download(self):
        self.assertEqual(self.answer(QDialog.DialogCode.Accepted.value), ([], [True]))
        finished, executed = self.answer(QDialog.DialogCode.Rejected.value)
        self.assertEqual(executed, [])
        self.assertEqual(finished[0].state if hasattr(finished[0], "state") else finished[0][0], "rejected")

    def test_the_download_question_defaults_to_not_now(self):
        source = open(command_qt.__file__, encoding="utf-8").read()
        self.assertNotIn("QMessageBox", source)
        self.assertIn("prompt.cancel_button.setDefault(True)", source)
