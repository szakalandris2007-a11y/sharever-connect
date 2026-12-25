"""Look faults outside the Mods pages (24 Dec): what the pictures showed, measured."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import components, theme

APP = QApplication.instance() or QApplication([])


class Look(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        components.apply_theme(APP)

    def shown(self, widget, width=None, height=None):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.hide)
        if width:
            widget.resize(width, height)
        widget.show()
        for _ in range(4):
            APP.processEvents()
        return widget


class SwitchLook(Look):
    def test_a_switch_set_without_signals_is_drawn_where_it_is(self):
        for kind in (components.Toggle, theme.Switch):
            for visible in (False, True):
                switch = kind("Test")
                self.addCleanup(switch.deleteLater)
                if visible:
                    self.shown(switch)
                for on in (True, False, True):
                    blocked = switch.blockSignals(True)
                    switch.setChecked(on)
                    switch.blockSignals(blocked)
                    self.assertEqual(switch.knob.value, float(on), (kind.__name__, visible, on))

    def test_a_switch_put_back_while_it_glides_ends_where_it_is(self):
        for kind in (components.Toggle, theme.Switch):
            switch = self.shown(kind("Test"))
            switch.click()
            self.assertTrue(switch.knob.running, "a press glides")
            switch.blockSignals(True)
            switch.setChecked(False)   # refused: put back without a signal
            switch.blockSignals(False)
            switch.knob.finish()
            self.assertEqual((switch.isChecked(), switch.knob.value), (False, 0.0), kind.__name__)


class WarningBarLook(Look):
    def test_its_sign_words_and_button_share_one_middle(self):
        for text in ("The ARK server closed before the world loaded.", "A reason that takes more than one line. " * 12):
            bar = components.WarningBar("Get help", lambda: None)
            bar.set_problem(text)
            self.shown(bar, 700, bar.heightForWidth(700))
            mark = next(part for part in bar.findChildren(components.QLabel) if part.width() == 20)
            for part in (mark, bar.next):
                self.assertAlmostEqual(part.geometry().center().y(), bar.text.geometry().center().y(), delta=1)


class PageLook(Look):
    def test_a_pages_summary_has_the_whole_rows_width_not_only_the_room_beside_the_buttons(self):
        from sharever_connect.pages import header
        page = components.QWidget()
        layout = components.QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        _heading, summary, actions = header(layout, "Mods", "Find mods, keep them in lists and share a list with a code.")
        actions.addWidget(components.button("Import", None))
        actions.addWidget(components.button("Enter a code", None))
        layout.addStretch(1)
        self.shown(page, 560, 300)
        self.assertEqual(summary.width(), 560)

    def test_the_ways_to_play_are_equally_wide_in_a_narrow_column(self):
        from sharever_connect.views.create_world import STYLES, Tile, TileRow
        cards = [Tile(title, mark) for _key, title, mark in STYLES]
        row = TileRow(cards)
        self.shown(row, 520, 420)
        for width in (520, 720, 1000):
            row.resize(width, 420)
            APP.processEvents()
            widths = [card.width() for card in cards]
            self.assertLessEqual(max(widths) - min(widths), 1, (width, widths))


if __name__ == "__main__":
    unittest.main()
