"""More and Less on the Builder's long texts (24 Dec, the owner: the opened lines slid into each other, and the text went
on in a second block). One label holds the text: closed its first two lines with one "…", open the whole of it.
In every frame of the motion no two texts on screen overlap, at small and large sizes and 100 to 175 %, also with
several folds pressed quickly, the window resized mid-way and an answer arriving. Nothing is called."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel

from sharever_connect import frame_clock, mods_api
from sharever_connect.mods_api import Pack, PackWarning
from sharever_connect.views import mods_builder
from tests import test_builder_rows as made
from tests.test_builder_rows import APP
from tests.test_fold_frames import UNPAINTED, differing

ROOT = Path(__file__).resolve().parents[1]
CHILD = "BUILDER_FOLD_CHILD"
LONG = ("Structures Plus makes building easier, with snap points, pipes and machines for a big base, and a tool to toggle "
        "every light at once, and it works beside Revive My Dino and Dino Storage v2 on every map of this pack. ") * 3
SIZES = ((600, 520), (1086, 700), (1680, 960))


def overlaps(root):
    """The pairs of texts (labels and buttons with words) whose visible parts overlap by more than a rounding."""
    parts = []
    for widget in root.findChildren(QLabel) + root.findChildren(QAbstractButton):
        if not widget.isVisibleTo(root) or not widget.text():
            continue
        area = QRect(widget.mapTo(root, QPoint(0, 0)), widget.size())
        parent = widget.parentWidget()
        while parent is not None and parent is not root:   # as clipped by everything around it
            area = area.intersected(QRect(parent.mapTo(root, QPoint(0, 0)), parent.size()))
            parent = parent.parentWidget()
        if area.width() > 1 and area.height() > 1:
            parts.append((area, widget))
    found = []
    for index, (area, widget) in enumerate(parts):
        for other, beside in parts[index + 1:]:
            shared = area.intersected(other)
            if shared.width() > 1 and shared.height() > 1 and not widget.isAncestorOf(beside) \
                    and not beside.isAncestorOf(widget):
                found.append((widget.text()[:30], beside.text()[:30], shared.width(), shared.height()))
    return found


class FoldCase(made.RowsCase):
    def setUp(self):
        super().setUp()
        flash = APP.cursorFlashTime()
        APP.setCursorFlashTime(0)   # the chat field's blinking cursor would differ between two pictures of a frame
        self.addCleanup(APP.setCursorFlashTime, flash)

    def answered(self, size, words=LONG):
        pack = made.pack_of(8)
        panel = self.panel(pack, (PackWarning("compatibility", "They clash", words, (made.mod(0),)),
                                  PackWarning("server", "Restart", "The world must restart once.", ())))
        self.add_answer(panel, words)
        area = self.shown(panel, size)
        area.setStyleSheet("QScrollArea { background: #0e0b0c; }")   # the window's own, behind the page
        self.settle()
        return panel, area

    def add_answer(self, panel, words=LONG):
        pack = panel.pack
        answer = mods_api.read_answer({"summary": words[:300], "points": [words[:240], "Both are light.", words[:230]],
                                       "loadOrder": [pick.id for pick in pack.core]}, "", pack)
        return panel.add_answer(answer, ("Is there a mod that has to be in?",), panel.pick_names(pack))

    def frames(self, panel, start, during=None):
        """Run what ``start`` sets off one display frame at a time on a held clock; ``during`` maps a frame's number
        to something that happens then. Each frame: no text over another, and what is on screen is what the window
        draws fresh (the chat's fold left what is below it a pass behind, drawn over what had moved already)."""
        window = panel.window()
        ratio = window.devicePixelRatioF()
        clock = frame_clock.clock()
        held = [frame_clock.FrameClock.now()]
        count = 0
        with mock.patch.object(frame_clock.FrameClock, "now", staticmethod(lambda: held[0])), \
                mock.patch.multiple(clock, big_every=1, flush_ms=0.0, seen={}):
            start()
            while clock.running and count < 400:
                clock.timer.stop()
                held[0] += 1000.0 / 60
                clock._tick(held[0], held[0])
                count += 1
                if during and count in during:
                    during[count]()
                QApplication.sendPostedEvents(None, 0)
                APP.processEvents()
                if during and (count in during or count - 1 in during):
                    APP.processEvents()   # a new answer or window size is laid out in the passes after it came
                shown = window.windowHandle().screen().grabWindow(window.winId()).toImage()
                self.assertEqual(overlaps(panel), [], f"frame {count}")
                fresh = QImage(window.size() * ratio, QImage.Format.Format_RGB32)
                fresh.setDevicePixelRatio(ratio)
                fresh.fill(UNPAINTED)
                window.render(fresh)
                self.assertEqual(differing(shown.convertToFormat(QImage.Format.Format_RGB32), fresh), 0,
                                 f"frame {count}: something is still drawn where it was")
        self.settle()
        self.assertEqual(overlaps(panel), [], "at rest")
        return count

    @staticmethod
    def folds(panel):
        bubble = panel.findChildren(mods_builder.AnswerBubble)[-1]
        found = [bubble.summary, *bubble.points, *(card.text for card in panel.warning_cards)]
        return [fold for fold in found if fold.isVisibleTo(panel)]   # in a small window the chat's or the pack's


class TextFold(FoldCase):
    def test_closed_two_lines_with_one_ellipsis_open_the_whole_text_in_place(self):
        for size in SIZES:
            with self.subTest(size=size):
                panel, area = self.answered(size, "word " * 200)
                fold = self.folds(panel)[0]
                fold.whole = " ".join(LONG.split())
                fold.measured = None
                fold.measure()
                self.settle()
                line = fold.words.fontMetrics().lineSpacing()
                self.assertTrue(fold.cut)
                self.assertLessEqual(fold.words.height(), 2 * line + 4)
                closed = fold.words.text()
                self.assertEqual(closed.count("…"), 1)
                self.assertTrue(closed.endswith("…"))
                self.assertTrue(fold.whole.startswith(closed[:-1]) and fold.whole[len(closed) - 1] in " ,;:.", closed)
                self.assertGreater(self.frames(panel, fold.more.click), 5, "it moved")
                self.assertEqual(fold.words.text(), fold.whole, "one running text, no …")
                self.assertEqual(fold.more.text(), "Less")
                self.assertEqual(fold.words.height(), fold.words.heightForWidth(fold.words.width()))
                texts = [part.text() for part in fold.findChildren(QLabel) if part.isVisibleTo(panel)]
                self.assertEqual(texts, [fold.whole], "never a second block")
                self.frames(panel, fold.more.click)
                self.assertEqual((fold.words.text(), fold.more.text()), (closed, "More"))
                area.hide()

    def test_more_stands_under_the_words_which_have_the_whole_width(self):
        panel, _area = self.answered(SIZES[0])
        folded = [fold for fold in self.folds(panel) if fold.cut]
        self.assertTrue(folded)
        for fold in folded:
            self.assertGreaterEqual(fold.more.y(), fold.words.geometry().bottom())
            self.assertEqual(fold.words.geometry().right(), fold.rect().right())

    def test_a_text_of_three_lines_or_less_is_never_folded(self):
        panel, _area = self.answered(SIZES[1])
        fold = self.folds(panel)[0]
        words = LONG.split()
        seen = set()
        for count in range(5, len(words)):
            fold.whole = " ".join(words[:count])
            fold.measured = None
            fold.measure()
            lines = mods_builder.line_ends(fold.whole, fold.words.font(), fold.words.width(), 9)[0]
            self.assertEqual(fold.cut, lines >= 4, f"{lines} lines")
            self.assertEqual(fold.more.isHidden(), lines < 4)
            if not fold.cut:
                self.assertEqual(fold.words.text(), fold.whole)
            seen.add(min(lines, 5))
        self.assertEqual(seen, {1, 2, 3, 4, 5})

    def test_what_the_player_opened_stays_open_over_widths(self):
        panel, area = self.answered((760, 700))
        fold = self.folds(panel)[0]
        self.frames(panel, fold.more.click)
        for width in (1680, 700, 900, 760):
            area.resize(width, 700)
            self.settle()
            self.assertEqual(fold.words.text(), fold.whole)
            self.assertEqual(fold.words.height(), fold.words.heightForWidth(fold.words.width()))
            self.assertEqual(overlaps(panel), [])


class Frames(FoldCase):
    """In each frame, at every size; the other scales run this same class in a process of their own."""

    def test_no_text_over_another_in_any_frame(self):
        for size, side in ((SIZES[0], "pack"), *((size, "chat") for size in SIZES)):
            with self.subTest(size=size, side=side):
                panel, area = self.answered(size)
                panel.show_side(side)
                self.settle()
                self.assertEqual(overlaps(panel), [])
                for fold in self.folds(panel):
                    if fold.cut:
                        self.frames(panel, fold.more.click)
                        self.frames(panel, fold.more.click)
                if panel.chat.isVisibleTo(panel):
                    more = panel.findChildren(mods_builder.AnswerBubble)[-1].order_more
                    self.frames(panel, more.click)
                    self.frames(panel, more.click)
                if panel.pack_card.isVisibleTo(panel):
                    for row in self.rows(panel)[1:4]:
                        self.frames(panel, row.header.clicked.emit)
                area.hide()

    def test_quick_presses_a_resize_and_an_answer_in_the_middle(self):
        for size in SIZES:
            with self.subTest(size=size):
                panel, area = self.answered(size)
                folds = [fold for fold in self.folds(panel) if fold.cut]
                self.assertGreaterEqual(len(folds), 2)

                def all_of_them(folds=folds):
                    for fold in folds:
                        fold.more.click()

                self.frames(panel, all_of_them, {3: folds[0].more.click, 5: folds[1].more.click,
                                                 6: folds[0].more.click, 8: folds[1].more.click})
                self.assertTrue(all(fold.words.text() == fold.whole for fold in folds))
                self.frames(panel, all_of_them, {
                    2: lambda: area.resize(size[0] - 60, size[1]), 4: lambda: area.resize(size[0] + 90, size[1]),
                    6: lambda: self.add_answer(panel), 9: lambda: area.resize(*size)})
                for fold in folds:
                    self.assertFalse(fold.opened)
                    self.assertEqual(fold.words.text(), fold.lead)
                    self.assertEqual(fold.words.height(), fold.words.heightForWidth(fold.words.width()))
                area.hide()


@unittest.skipIf(os.environ.get(CHILD), "the child process of a scale")
class Scales(unittest.TestCase):
    def test_the_same_at_125_150_and_175_percent(self):
        runs = {}
        for scale in ("1.25", "1.5", "1.75"):
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": scale, CHILD: "1",
                   "QT_SCALE_FACTOR_ROUNDING_POLICY": "PassThrough", "PYTHONIOENCODING": "utf-8"}
            runs[scale] = subprocess.Popen([sys.executable, "-m", "unittest", "tests.test_builder_text_fold.Frames"],
                                           cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        ends = {scale: (run, run.communicate(timeout=240)[1]) for scale, run in runs.items()}
        for scale, (run, err) in ends.items():
            self.assertEqual(run.returncode, 0, f"at {scale}: {err[-3000:]}")
            self.assertIn("Ran 2 tests", err)


if __name__ == "__main__":
    unittest.main()
