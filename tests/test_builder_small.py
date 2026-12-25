"""The Builder in a small window (24 Dec, the owner's picture at 150 %: a chat 300 px wide, "Say..." in the box, the
heading cut). Where the chat and the pack don't both fit they show one at a time, with the tabs Chat and Pack (18).
Checked in windows of 800x600, 1366x768 and 1920x1080 at 100, 125, 150 and 175 %, and over the width where it
changes, back and forth. Made-up packs; nothing is called."""

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from PySide6.QtCore import QPoint
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QLabel, QPushButton

from sharever_connect import mods_api
from sharever_connect.components import OneLine
from sharever_connect.views import mods_builder
from tests import layout_fit
from tests import test_builder_rows as made
from tests.test_builder_rows import APP

ROOT = Path(__file__).resolve().parents[1]
CHILD = "BUILDER_SMALL_CHILD"
SCREENS = ((800, 600), (1366, 768), (1920, 1080))
WORDS = ("A pack for harder dinos with easy building on Ragnarok, with storage for a small group, and nothing that makes "
         "the first evening slow. Switch on what you like, and ask for less when the download is too big. ")
ASK = ("Fewer mods", "Something for the boss fights", "Which one is the biggest?")
BRIEF = "Ragnarok · Harder dinos · 4 players · up to 20 mods · PvE, with one big base for the whole group of friends"


def page_size(width, height, scale=1.0):
    """The page's room in a window that fills a screen of width x height at ``scale`` (never under 800x600), beside
    the app's sidebar and under its title bar."""
    width, height = max(800, int(width / scale)), max(600, int(height / scale))
    return width - (68 if width < 940 else 280), height - 40


class SmallCase(made.RowsCase):
    def builder(self, count=18, answers=1):
        pack = made.pack_of(count, long=True)
        panel = self.panel(pack, (made.warning("compatibility", made.mod(0), made.mod(1)),), details=lambda item: None,
                           use=lambda saved: None, create=lambda name, entries: None)
        panel.brief_line.setText(BRIEF)
        panel.pack_name.setText("A Very Long Name For A Pack That Its Player Typed " * 2)
        for turn in range(answers):
            panel.add_bubble(f"Message {turn}: can you make it a bit easier for new players?", mine=True)
            answer = mods_api.read_answer({"summary": WORDS, "points": [WORDS, "Both are light."],
                                           "loadOrder": [pick.id for pick in pack.core]}, "", pack)
            panel.add_answer(answer, ("Is there a mod that has to be in?",), panel.pick_names(pack))
        panel.show_suggestions(ASK)
        panel.redraw()
        return panel

    def rest(self):
        """The places are put back: what is scrolled from here is the player's."""
        until = time.monotonic() + mods_builder.PLACE_MS / 1000 + 0.05
        while time.monotonic() < until:
            APP.processEvents()

    def check_words(self, panel):
        """Nothing cut or over anything, and a word that is cut says so with "…"."""
        self.assertEqual(layout_fit.problems(panel), [])
        for part in panel.findChildren(QLabel) + panel.findChildren(QPushButton):
            if part.isVisibleTo(panel) and part.text() and not isinstance(part, OneLine) \
                    and not (isinstance(part, QLabel) and part.wordWrap()):
                room = part.contentsRect().width()
                needs = QFontMetrics(part.font()).horizontalAdvance(part.text())
                self.assertTrue(needs <= room + 1 or "…" in part.text(), f"{part.text()!r} has {room} px of {needs}")

    def check_chat(self, panel):
        self.assertGreaterEqual(panel.chat.width(), 420)
        self.assertGreaterEqual(panel.input.width(), 240)
        places = [part.mapTo(panel.chat, QPoint(0, part.height() // 2)).y() for part in (panel.input, panel.send_button)]
        self.assertLessEqual(abs(places[0] - places[1]), 2, "the box and Send on one line")
        self.assertGreater(panel.send_button.mapTo(panel.chat, QPoint(0, 0)).x(),
                           panel.input.mapTo(panel.chat, panel.input.rect().topRight()).x())
        for fold in panel.findChildren(mods_builder.Brief):
            if fold.isVisibleTo(panel):
                self.assertEqual(fold.words.geometry().right(), fold.rect().right(), "words have the whole width")
        for control in panel.suggestion_buttons:
            self.assertLessEqual(control.geometry().right(), panel.suggestions.width())


class Sizes(SmallCase):
    """The other scales run this class in a process of their own."""

    def test_nothing_is_cut_at_any_size(self):
        scale = float(os.environ.get("QT_SCALE_FACTOR", 1))
        for screen in SCREENS:
            with self.subTest(screen=screen, scale=scale):
                size = page_size(*screen, scale)
                panel = self.builder()
                area = self.shown(panel, size)
                self.assertEqual(panel.tabs.isVisibleTo(panel), panel.width() < mods_builder.WIDE)
                self.assertLessEqual(panel.width(), area.viewport().width(), "no wider than the page")
                self.check_chat(panel)
                self.check_words(panel)
                panel.show_side("pack")
                self.settle()
                self.assertTrue(panel.pack_card.isVisibleTo(panel))
                self.check_words(panel)
                area.hide()

    def test_the_message_box_is_in_sight_in_the_smallest_window(self):
        panel = self.builder()
        area = self.shown(panel, page_size(800, 600))
        bottom = panel.input.mapTo(area.viewport(), QPoint(0, panel.input.height())).y()
        self.assertLessEqual(bottom, area.viewport().height())


class Tabs(SmallCase):
    def test_the_pack_puts_a_dot_on_its_tab_and_never_switches(self):
        panel = self.builder(3)
        self.shown(panel, page_size(800, 600))
        tab = panel.tabs.tabs["pack"]
        panel.show_pack(made.pack_of(3))
        panel.show_side("pack")
        panel.show_side("chat")
        self.assertEqual(tab.text(), "Pack (2)", "as many as are on, as the pack's own line says")
        panel.show_pack(made.pack_of(3))   # the same again
        panel.redraw()
        self.assertEqual(tab.accessibleName(), "Pack (2)", "nothing changed: no dot")
        panel.show_pack(made.pack_of(5))
        panel.redraw()
        self.assertEqual((tab.text(), tab.accessibleName()), ("Pack (3)", "Pack (3), changed"))
        self.assertTrue(tab.dot.isVisibleTo(panel))
        self.assertFalse(panel.pack_card.isVisibleTo(panel), "it never switches by itself")
        self.click(tab)
        self.settle()
        self.assertTrue(panel.pack_card.isVisibleTo(panel))
        self.assertFalse(tab.dot.isVisibleTo(panel), "seen")
        self.assertEqual(tab.accessibleName(), "Pack (3)")

    def test_a_pack_that_comes_with_both_in_sight_has_no_dot(self):
        panel = self.builder(3)
        area = self.shown(panel, page_size(1920, 1080))
        panel.show_pack(made.pack_of(5))
        panel.redraw()
        area.resize(*page_size(800, 600))
        self.settle()
        self.assertEqual(panel.tabs.tabs["pack"].accessibleName(), "Pack (3)")

    def test_start_over_goes_back_to_the_chat_without_a_dot(self):
        panel = self.builder(3)
        self.shown(panel, page_size(800, 600))
        panel.show_side("pack")
        panel.start_over()
        self.assertEqual((panel.side, panel.pack_unseen, panel.tabs.tabs["pack"].text()), ("chat", False, "Pack"))


class Places(SmallCase):
    def at_top(self, panel):
        """The message at the top of the chat's own view."""
        value = panel.scroll.verticalScrollBar().value()
        return next(part for part in panel.scroll.messages() if part.geometry().bottom() > value)

    def test_what_was_typed_the_places_and_the_open_rows_stay(self):
        panel = self.builder(18, answers=4)
        area = self.shown(panel, page_size(800, 600))
        page, chat = area.verticalScrollBar(), panel.scroll.verticalScrollBar()
        self.rest()
        panel.input.setText("half a sentence")
        chat.setValue(chat.maximum() // 2)
        page.setValue(20)
        chat_at = chat.value()
        self.click(panel.tabs.tabs["pack"])
        self.rest()
        for row in self.rows(panel)[2:4]:
            row.set_expanded(True, animate=False)
        self.settle()
        page.setValue(300)
        for _ in range(3):
            panel.show_side("chat")
            self.assertEqual((page.value(), chat.value()), (20, chat_at), "in the same moment, not a pass later")
            self.rest()
            self.assertEqual((page.value(), chat.value(), panel.input.text()), (20, chat_at, "half a sentence"))
            panel.show_side("pack")
            self.assertEqual(page.value(), 300)
            self.rest()
            self.assertEqual(page.value(), 300)
        self.assertEqual([row.expanded for row in self.rows(panel)][:5], [False, False, True, True, False])

    def test_back_and_forth_over_the_width_where_it_changes(self):
        panel = self.builder(18, answers=4)
        change = mods_builder.WIDE
        area = self.shown(panel, (1200, 700))
        room = 1200 - panel.width()
        panel.input.setText("half a sentence")
        for row in self.rows(panel)[1:3]:
            row.set_expanded(True, animate=False)
        self.rest()
        chat = panel.scroll.verticalScrollBar()
        chat.setValue(chat.maximum() // 2)
        first = self.at_top(panel)
        area.verticalScrollBar().setValue(200)
        for width in (change + 40, change + 1, change, change - 1, change, change - 1, change - 200, change - 1, change,
                      change + 200, change - 2, change + 1):
            area.resize(width + room, 700)
            changes = []
            for _ in range(8):
                APP.processEvents()
                changes.append((panel.tabbed, panel.width()))
            room = area.width() - panel.width()   # the page's edges are narrower in a narrow page
            self.assertEqual(len(set(changes[1:])), 1, f"it settles at once at {width}: {changes}")
            self.assertEqual(panel.tabbed, panel.width() < change)
            self.assertEqual(panel.tabs.isVisibleTo(panel), panel.tabbed)
            self.assertIs(self.at_top(panel), first, f"the chat keeps its message at {width}")
            if not panel.tabbed:
                self.assertEqual(area.verticalScrollBar().value(), 200, f"the page its place at {width}")
        self.assertEqual(panel.input.text(), "half a sentence")
        self.assertEqual([row.expanded for row in self.rows(panel)][:4], [False, True, True, False])

    def test_the_end_of_the_chat_stays_the_end(self):
        panel = self.builder(5, answers=4)
        area = self.shown(panel, page_size(1920, 1080))
        panel.to_bottom()
        chat = panel.scroll.verticalScrollBar()
        for size in (page_size(800, 600), page_size(1366, 768), page_size(911, 512), page_size(1920, 1080)):
            area.resize(*size)
            self.settle()
            self.assertGreater(chat.maximum(), 0)
            self.assertEqual(chat.value(), chat.maximum(), f"at {size}")


@unittest.skipIf(os.environ.get(CHILD), "the child process of a scale")
class Scales(unittest.TestCase):
    def test_the_same_at_125_150_and_175_percent(self):
        runs = {}
        for scale in ("1.25", "1.5", "1.75"):
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": scale, CHILD: "1",
                   "QT_SCALE_FACTOR_ROUNDING_POLICY": "PassThrough", "PYTHONIOENCODING": "utf-8"}
            runs[scale] = subprocess.Popen([sys.executable, "-m", "unittest", "tests.test_builder_small.Sizes",
                                            "tests.test_builder_small.Places"], cwd=ROOT, env=env,
                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                           text=True, encoding="utf-8", errors="replace")
        ends = {scale: (run, run.communicate(timeout=240)[1]) for scale, run in runs.items()}
        for scale, (run, err) in ends.items():
            self.assertEqual(run.returncode, 0, f"at {scale}: {err[-3000:]}")
            self.assertIn("Ran 5 tests", err)


if __name__ == "__main__":
    unittest.main()
