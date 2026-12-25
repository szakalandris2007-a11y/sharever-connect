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

    # Its size, whatever the font, the screen and the words that come later (0.5.6: seen on Windows)
    def opened(self, *buttons, **words):
        from PySide6.QtWidgets import QWidget
        host = QWidget()
        host.resize(1200, 800)
        host.show()
        self.addCleanup(host.deleteLater)
        ask = Dialog(host, "Delete Friday Night?", "It is gone for everyone.", **words)
        for text in buttons:
            ask.actions.insertWidget(1, components.button(text, None))
        ask.room = lambda _screen: 700
        ask.said = components.label("Checking…", "small", wrap=True)
        ask.body.addWidget(ask.said)
        ask.show()
        self.addCleanup(ask.close)
        self.turns()
        return ask

    def turns(self):
        for _ in range(5):
            self.app.processEvents()

    def buttons(self, ask):
        found = (components.widget_at(ask.actions, index) for index in range(ask.actions.count()))
        return [control for control in found if control is not None and not control.isHidden()]

    def test_a_button_asks_for_its_words_also_when_they_change(self):
        ask = self.opened("Leave without a copy", confirm="Go", cancel="Stay in the world")
        for words in ("Go", "Send the save first, then go", "Go"):
            ask.confirm_button.setText(words)
            self.turns()
            for control in self.buttons(ask):
                with self.subTest(words, button=control.text()):
                    least = control.minimumWidth() or control.minimumSizeHint().width()
                    self.assertGreaterEqual(least, max(88, control.minimumSizeHint().width()))

    def test_its_width_comes_from_what_is_on_it_and_never_from_the_screen(self):
        from PySide6.QtCore import QSize
        for size in (QSize(200, 100), QSize(900, 500)):   # what Qt opens it with: two thirds of the screen at most
            with patch.object(Dialog, "sizeHint", lambda _dialog, size=size: size):
                self.assertEqual(self.opened(confirm="OK").width(), min(460, self.widest()))

    def widest(self):
        return max(460, int(QApplication.primaryScreen().availableGeometry().width() * 0.9))

    def test_it_grows_with_its_words_and_closes_up_after_them(self):
        ask = self.opened(confirm="OK")
        low = ask.height()
        ask.said.setText("Connect can’t check the saves on this PC right now. " * 6)
        self.turns()
        self.assertGreater(ask.height(), low + Dialog.BAND)
        self.assertGreaterEqual(ask.said.height(), ask.said.heightForWidth(ask.said.width()))
        ask.said.setText("Checking…")
        self.turns()
        self.assertEqual(ask.height(), low)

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

    def test_the_folder_picked_in_the_question_is_used_and_kept(self):
        for picked, used in (("new", "new"), ("root", "root")):
            with self.subTest(picked):
                jobs = command_qt.CommandJobs.__new__(command_qt.CommandJobs)
                work = SimpleNamespace(lease=SimpleNamespace(is_set=lambda: False), device="pc")
                jobs.worker = SimpleNamespace(closed=False, work=work, device=SimpleNamespace(command_identity="pc"))
                jobs.install_prompt = (SimpleNamespace(deleteLater=lambda: None, folder=picked), work)
                saved, roots = [], []
                jobs.preparation = SimpleNamespace(root="root")
                jobs.window = SimpleNamespace(ctx=SimpleNamespace(preparation=SimpleNamespace(
                    save_settings=lambda parent: saved.append(jobs.preparation.root))))
                jobs._execute = lambda w, root, manual, allow_install: roots.append(root) or True
                jobs._installation_answer(work, "root", (), QDialog.DialogCode.Accepted.value)
                self.assertEqual((roots, jobs.preparation.root), ([used], used))
                self.assertEqual(saved, ["new"] if picked == "new" else [])

    def test_the_download_question_defaults_to_not_now(self):
        source = open(command_qt.__file__, encoding="utf-8").read()
        self.assertNotIn("QMessageBox", source)
        self.assertIn("prompt.cancel_button.setDefault(True)", source)
