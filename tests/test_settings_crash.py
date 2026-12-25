"""The 0.4.9 build9 Settings crash: a long line of real data must never make a page wider than its window.

On a real PC the "Storage and ARK" group's one-line summary (what was found, with a long server path) was
wider than the page. The page's centring margins grew with its width, so the scroll area made it wider and
wider from inside its own resize until Qt ran out of stack and Connect closed. The test fixtures had only short
lines, so no test saw it. These tests use long, empty and odd lines on purpose.
"""

import unittest

from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget

from sharever_connect.components import FoldCard, OneLine, SettingRow
from sharever_connect.pages import CONTENT_COLUMN, page
from sharever_connect.views.common import SETTINGS
from tests import isolation, test_shell_motion, test_ui


class Base(unittest.TestCase):
    """ScreenTests' window making, without inheriting its tests."""

    setUpClass = classmethod(test_ui.ScreenTests.setUpClass.__func__)
    def tearDown(self):
        isolation.collect_after()
    make = test_ui.ScreenTests.make
    dispose = test_ui.ScreenTests.dispose
    retire = test_ui.ScreenTests.retire
    pump = test_shell_motion.ShellMotionTests.pump
    window = test_shell_motion.ShellMotionTests.window

LONG = ("Found ARK SE dedicated server, " + "\\​".join(["C:", "Users", "SomeoneWithALongName", "AppData", "Local",
        "Sharever", "Connect", "hosting", "server", "ShooterGame", "Binaries", "Win64"]) + " · 970 GB free · ") * 3
ODD = ["", " ", "​" * 40, "x" * 400, "🦖" * 60, "\n".join(["line"] * 6), "\\" * 200, LONG]


class OneLineTests(Base):
    def test_a_long_line_asks_for_no_width_and_keeps_its_text(self):
        line = OneLine(LONG, "small")
        self.assertEqual(line.minimumSizeHint().width(), 0)
        self.assertEqual(line.text(), LONG)
        line.resize(200, 20)
        line.show()
        self.pump()
        self.assertTrue(line.shown_text().endswith("…"))
        self.assertEqual(line.toolTip(), LONG)
        line.setText("Short")
        self.assertEqual(line.toolTip(), "")
        line.hide()

    def test_odd_text_never_raises(self):
        line = OneLine("", "small")
        for text in ODD:
            line.setText(text)
            for width in (0, 1, 40, 900):
                line.resize(width, 20)
                line.grab()


class PageWidthTests(Base):
    def scrolled(self, child):
        widget, layout = page()
        layout.addWidget(child)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        return scroll, widget

    def test_content_wider_than_its_column_settles_instead_of_growing_forever(self):
        wide = QLabel("w")
        wide.setMinimumWidth(CONTENT_COLUMN + 120)   # the build9 case: content wider than the page's column
        scroll, widget = self.scrolled(wide)
        scroll.resize(CONTENT_COLUMN + 40, 700)
        scroll.show()
        self.pump(6)
        first = widget.width()
        scroll.resize(CONTENT_COLUMN + 60, 700)
        self.pump(6)
        self.assertLess(widget.width(), CONTENT_COLUMN + 400, "the page grew past what its content needs")
        self.assertGreaterEqual(widget.width(), CONTENT_COLUMN + 120, "the content is never squeezed under its minimum")
        self.assertLessEqual(abs(widget.width() - first), 60)
        scroll.hide()

    def test_minimum_does_not_depend_on_the_present_width(self):
        holder = QWidget()
        QVBoxLayout(holder).addWidget(QLabel("x"))
        _scroll, widget = self.scrolled(holder)
        widget.resize(900, 600)
        at_900 = widget.minimumSizeHint().width()
        widget.resize(2400, 600)
        self.assertEqual(widget.minimumSizeHint().width(), at_900)


class SettingsRealDataTests(Base):
    def open_settings_with(self, text, size):
        window = self.window()
        window.resize(*size)
        settings = window.views[SETTINGS]
        for group in settings.groups.values():
            group.set_summary(text)
        for row in settings.findChildren(SettingRow):
            row.set_detail(text)
        window.nav[SETTINGS].click()
        self.pump(12)
        window.page_enter.tween.finish()
        self.pump(6)
        for group in settings.groups.values():
            group.set_expanded(True, animate=False)
            self.pump(2)
        self.pump(6)
        scroll = window.stack.currentWidget()
        self.assertIs(scroll.widget(), settings)
        self.assertLessEqual(settings.width(), scroll.viewport().width() + 1,
                             f"Settings is wider than its window with {text[:20]!r}")
        self.retire(window)   # done with it: the next size and text get a fresh window, not one more alive

    def test_settings_opens_with_long_empty_and_odd_lines(self):
        for size in ((1360, 900), (2560, 1440), (900, 640)):
            for text in ODD:
                with self.subTest(size=size, text=text[:12]):
                    self.open_settings_with(text, size)

    def test_every_group_summary_is_one_line_that_cannot_widen_the_page(self):
        window = self.window()
        for group in window.views[SETTINGS].groups.values():
            self.assertIsInstance(group.summary, OneLine)
        window.hide()


class FoldSummaryTests(Base):
    def test_set_summary_keeps_the_whole_text(self):
        fold = FoldCard("Storage", "Storage and ARK", "short")
        fold.set_summary(LONG)
        self.assertEqual(fold.summary.text(), LONG)
        self.assertEqual(fold.minimumSizeHint().width() < 600, True)


if __name__ == "__main__":
    unittest.main()
