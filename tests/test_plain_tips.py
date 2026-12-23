"""Text from elsewhere in a tooltip shows as written, never as HTML (22 Dec review)."""

import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect.components import OneLine, plain_tip

APP = QApplication.instance() or QApplication([])


class PlainTipTests(unittest.TestCase):
    def test_a_cut_off_name_that_looks_like_html_is_escaped_in_its_tooltip(self):
        name = "<img src=\"file:///C:/x.png\" width=3000><b>Official</b> " + "y" * 120
        line = OneLine(name)
        line.resize(60, 20)
        line.setText(name)
        self.assertIn("&lt;img", line.toolTip())
        self.assertNotIn("<img", line.toolTip())

    def test_ordinary_text_is_left_as_it_is(self):
        self.assertEqual(plain_tip("Structures Plus (S+) · 3 < 4"), "Structures Plus (S+) · 3 < 4")
        self.assertEqual(plain_tip(None), "")


if __name__ == "__main__":
    unittest.main()
