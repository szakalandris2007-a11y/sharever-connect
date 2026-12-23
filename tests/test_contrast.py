"""Colours meet the plan's WCAG budget (redesign phase 7): text 4.5:1 on every surface it sits on, controls and
focus marks 3:1."""
import unittest

from sharever_connect.components import COLORS

SURFACES = ("canvas", "surface", "elevated", "hover")
TEXT = ("text", "secondary", "subtle", "muted", "success", "warning", "error", "accentHighlight")


def luminance(color):
    color = color.lstrip("#")
    channels = [int(color[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(one, two):
    high, low = sorted((luminance(one), luminance(two)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class ContrastTests(unittest.TestCase):
    def test_text_colours_read_on_every_surface(self):
        low = [f"{fg} on {bg}: {ratio(COLORS[fg], COLORS[bg]):.2f}" for fg in TEXT for bg in SURFACES
               if ratio(COLORS[fg], COLORS[bg]) < 4.5]
        self.assertEqual(low, [])

    def test_white_on_the_crimson_button(self):
        self.assertGreaterEqual(ratio("#FFFFFF", COLORS["accentAction"]), 4.5)

    def test_accent_marks_stand_out(self):
        # bars, the selected row's edge and the active nav mark: non-text, 3:1
        for bg in SURFACES:
            self.assertGreaterEqual(ratio(COLORS["accent"], COLORS[bg]), 3, bg)
