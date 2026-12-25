"""Quitting while the crew still lacks the last save (25 Dec review): only a press on Quit anyway quits. Since 0.5.6
every dialog has a × in its corner, and in this one it stood for Quit anyway, as Esc always did."""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect import components
from sharever_connect import window as window_module

WORLD = "7b0e8a52-3c1d-4f6a-9e2b-5d4c3b2a1f00"


class QuitQuestionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def quit_with(self, answer):
        """What request_exit does when the question is answered by ``answer(dialog)``: ["quit"] or []."""
        done = []
        crew = SimpleNamespace(unsent_last_saves=lambda: [WORLD], crew_online=lambda worlds: True)
        fake = SimpleNamespace(preparation=None, activity=lambda: window_module.HostActivity.IDLE,
                               restore_window=lambda: None, finish_exit=lambda: done.append("quit"),
                               ctx=SimpleNamespace(crew=crew), crew_can_host=lambda worlds: True)

        def press():
            dialog = self.app.activeModalWidget()
            self.assertIsNotNone(dialog, "the question isn't open")
            self.assertEqual(dialog.heading.text(), "Your crew doesn’t have the last save yet")
            answer(dialog)

        def ask(parent, *args, **kwargs):   # the window here is a stand-in: the real question, without a parent
            return components.confirm(None, *args, **kwargs)

        QTimer.singleShot(300, press)
        with patch.object(window_module, "confirm", ask), patch.object(window_module, "may_quit", lambda *a: True):
            window_module.MainWindow.request_exit(fake)
        return done

    @staticmethod
    def button(dialog, words):
        return next(b for b in dialog.findChildren(QPushButton) if b.text() == words)

    def test_the_x_keeps_connect_open(self):
        self.assertEqual(self.quit_with(lambda dialog: dialog.close_x.click()), [])

    def test_esc_keeps_connect_open(self):
        self.assertEqual(self.quit_with(lambda dialog: QTest.keyClick(dialog, Qt.Key.Key_Escape)), [])

    def test_enter_keeps_connect_open(self):
        self.assertEqual(self.quit_with(lambda dialog: QTest.keyClick(dialog, Qt.Key.Key_Return)), [])

    def test_keep_connect_open_keeps_it_open(self):
        self.assertEqual(self.quit_with(lambda dialog: self.button(dialog, "Keep Connect open").click()), [])

    def test_only_quit_anyway_quits(self):
        self.assertEqual(self.quit_with(lambda dialog: self.button(dialog, "Quit anyway").click()), ["quit"])

    def test_the_way_to_stay_is_the_filled_button_and_stands_last(self):
        seen = []

        def look(dialog):
            row = [b.text() for b in dialog.findChildren(QPushButton) if b.text() and not b.isHidden()]
            seen.append((row, self.button(dialog, "Keep Connect open").property("kind"),
                         self.button(dialog, "Keep Connect open").isDefault()))
            dialog.close_x.click()

        self.quit_with(look)
        self.assertEqual(seen, [(["Quit anyway", "Keep Connect open"], "primary", True)])


if __name__ == "__main__":
    unittest.main()
