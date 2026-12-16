"""No character in Connect's own text shows as an empty box (redesign phase 5): every non-ASCII character in the
UI's strings has a glyph in the font chain (Segoe UI Variable, Segoe UI, Segoe UI Emoji, Segoe UI Symbol), also offscreen."""
import io
import pathlib
import tokenize
import unittest

from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication

from sharever_connect.components import apply_theme, ui_families

ROOT = pathlib.Path(__file__).resolve().parent.parent / "sharever_connect"


def ui_characters():
    found = {}
    for path in sorted(ROOT.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type != tokenize.STRING:
                continue
            for char in token.string:
                if ord(char) > 127 and char not in "\ufe0f\u200d":   # emoji joiners and presentation selectors
                    found.setdefault(char, f"{path.relative_to(ROOT)}:{token.start[0]}")
    return found


class GlyphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_the_app_font_falls_back_to_emoji_and_symbols(self):
        families = self.app.font().families()
        for name in ("Segoe UI", "Segoe UI Emoji", "Segoe UI Symbol"):
            self.assertIn(name, families)
        self.assertEqual(families, ui_families())

    def test_every_character_in_the_ui_has_a_glyph(self):
        metrics = [QFontMetrics(QFont(name)) for name in ui_families()]
        characters = ui_characters()
        self.assertIn("🦖", characters)   # the scan reaches the strings it should (the welcome's dinosaur)
        missing = [f"{char!r} U+{ord(char):04X} ({where})" for char, where in characters.items()
                   if not any(m.inFontUcs4(ord(char)) for m in metrics)]
        self.assertEqual(missing, [], "\n" + "\n".join(missing))
