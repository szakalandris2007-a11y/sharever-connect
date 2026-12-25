"""0.5.6: a window asks frame_ready before it draws from a filter, never from an event() of its own (a drawing that
failed inside one took Connect down on Windows), and words with a "?" break into lines once per width."""

import unittest
from unittest import mock

try:
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    from sharever_connect import components
    from sharever_connect.components import Dialog, FrameGate, HintedText, label
    from sharever_connect.window import MainWindow
except ImportError:   # no Qt here
    QApplication = None


@unittest.skipUnless(QApplication, "PySide6 is not installed")
class FrameGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_no_window_has_an_event_of_its_own_around_the_drawing(self):
        for window in (MainWindow, Dialog):
            self.assertNotIn("event", window.__dict__, f"{window.__name__}: use FrameGate")

    def test_a_dialog_grows_when_longer_words_come(self):
        dialog = Dialog(None, "A question", "Short.")
        self.addCleanup(dialog.deleteLater)
        self.assertIsInstance(dialog.frame_gate, FrameGate)
        dialog.show()
        self.app.processEvents()
        before = dialog.height()
        words = label("Much longer words. " * 30, wrap=True)
        dialog.layout().addWidget(words)
        for _ in range(6):
            self.app.processEvents()
        self.assertGreater(dialog.height(), before + 40)
        dialog.close()

    def test_a_window_draws_once_everything_is_laid_out(self):
        dialog = Dialog(None, "A question", "Short.")
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        with mock.patch.object(components, "frame_ready", return_value=False) as asked:
            self.assertTrue(dialog.frame_gate.eventFilter(dialog, QEvent(QEvent.Type.UpdateRequest)))
        asked.assert_called_once_with(dialog)
        with mock.patch.object(components, "frame_ready", return_value=True):
            self.assertFalse(dialog.frame_gate.eventFilter(dialog, QEvent(QEvent.Type.UpdateRequest)))
        dialog.close()


@unittest.skipUnless(QApplication, "PySide6 is not installed")
class HintedHeightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_words_are_broken_once_per_width(self):
        words = HintedText("How often wild creatures come back after they are gone", "In ARK's own words")
        self.addCleanup(words.deleteLater)
        with mock.patch.object(words, "split", wraps=words.split) as split:
            narrow = [words.heightForWidth(120) for _ in range(50)]
            wide = [words.heightForWidth(900) for _ in range(50)]
        self.assertEqual(split.call_count, 2)
        self.assertEqual((len(set(narrow)), len(set(wide))), (1, 1))
        self.assertGreater(narrow[0], wide[0])

    def test_a_hidden_question_mark_takes_no_room(self):
        """RC, 25 Dec: "Mods", a gap, "1 mod": the room of a "?" that wasn't there."""
        from sharever_connect.components import hinted
        words = hinted("Mods", "In the order ARK loads them.", "panel-title")
        self.addCleanup(words.deleteLater)
        whole = words.sizeHint().width()
        words.show_mark(False)
        self.assertLess(words.sizeHint().width(), whole - words.mark.width())
        self.assertGreaterEqual(words.sizeHint().width(), words.metrics().horizontalAdvance("Mods"))
        words.show_mark(True)
        self.assertEqual(words.sizeHint().width(), whole)

    def test_new_words_and_a_new_font_are_measured_again(self):
        words = HintedText("Short", "Why")
        self.addCleanup(words.deleteLater)
        one = words.heightForWidth(120)
        words.setText("Words that need a good deal more than one line at this width")
        self.assertGreater(words.heightForWidth(120), one)
        before = words.heightForWidth(120)
        font = words.text_label.font()
        font.setPixelSize(40)
        words.text_label.setFont(font)
        if words.text_label.font().pixelSize() == 40:   # a style sheet may keep its own size
            self.assertGreater(words.heightForWidth(120), before)


if __name__ == "__main__":
    unittest.main()
