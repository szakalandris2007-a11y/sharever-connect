"""What a save action found is shown once nothing moves (28 Dec 2026: Check save's answer came while its menu was
closing, and one frame took 88 ms)."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import frame_clock
from sharever_connect.views import save_menu

WORLD = "0f8fad5b-d9cb-469f-a165-70867728950e"


class AnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.done = []
        self.page = SimpleNamespace(
            web=SimpleNamespace(draw=lambda: self.done.append("pages"),
                                social=SimpleNamespace(call=self.asked)),
            ctx=SimpleNamespace(toast=lambda *words: self.done.append(words[0]),
                                crew=SimpleNamespace(spawn=lambda work, then: then(self.verdict, None))))
        self.verdict = SimpleNamespace(state="up_to_date", text="This is the newest save.", code="C00")

    @staticmethod
    def asked(_path, _body, then, _action):
        then({"snapshots": []}, None, None)
        return True

    def test_check_save_waits_for_the_menu_and_says_it_after_the_pages_are_drawn(self):
        waiting = {}
        with patch.object(save_menu, "when_idle", waiting.__setitem__):
            save_menu.check_save(self.page, WORLD, "Island")
        self.assertEqual(self.done, [], "nothing while something may still move")
        work, = waiting.values()
        work()
        self.assertEqual(self.done, ["pages", "Check save · Island"])

    def test_with_nothing_moving_it_is_said_at_once(self):
        self.assertFalse(frame_clock.clock().running)
        save_menu.check_save(self.page, WORLD, "Island")
        self.assertEqual(self.done, ["pages", "Check save · Island"])


if __name__ == "__main__":
    unittest.main()
