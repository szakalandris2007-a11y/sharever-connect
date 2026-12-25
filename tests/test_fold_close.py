"""Closing a fold mirrors opening it (23 Dec, the owner, Review import: "ha bezárom ugrik egyet minden, szellemkép").
Review import's groups hid their values with a bare setVisible: the page settled over several event-loop passes
with paints in between, so the rows below jumped up, back and up again over stale pixels. Every Show/Hide now goes
through Reveal, and a Reveal that lands without a run lays the page out at once.

Per frame, on a held clock: what is on screen is what the window draws fresh, the widget below the fold only ever
moves one way and in small steps (its first close frame too), nothing drawn ahead stays on screen afterwards, and
the page ends exactly as it was before the fold opened."""

import math
import os
import tempfile
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from sharever_connect.components import (UNLIMITED, Collapsible, FadeCover, FoldCard, FoldCover, FoldShot, Reveal)
from sharever_connect.views import common as V
from tests import test_fold_frames as fold_frames
from tests.test_fold_frames import differing, wait
from tests.test_profiles_view import sample_zip


def places(root):
    """Where every widget on screen under ``root`` is: the layout, to compare before and after."""
    return [(type(w).__name__, w.objectName(), w.mapTo(root, QPoint(0, 0)).x(), w.mapTo(root, QPoint(0, 0)).y(),
             w.width(), w.height()) for w in root.findChildren(QWidget) if w.isVisible()]


def covers(root):
    """Pictures and covers a fold lays over the page while it moves, still on screen."""
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    return [type(w).__name__ for w in root.findChildren(QWidget)
            if isinstance(w, (FoldShot, FadeCover, FoldCover)) and w.isVisible()]


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM", "").split(":")[0] == "offscreen", "offscreen Qt only")
class FoldCloseTests(fold_frames.FoldFrameTests):
    locals().update({n: None for n in dir(fold_frames.FoldFrameTests) if n.startswith("test_")})

    def y_of(self, window, widget):
        return widget.mapTo(window, QPoint(0, 0)).y()

    def glides(self, label, stale, ys, closing, fresh=True):
        """``ys``: each new y of the widget below, frame by frame. One way only, small even steps, also the first."""
        self.assertGreater(len(stale), 40, f"{label}: it moves over the whole run, not at once")
        if fresh:
            self.assertEqual(max(stale), 0, f"{label}: a frame on screen isn't what the window draws: {stale}")
        steps = [b - a for a, b in zip(ys, ys[1:])]
        self.assertTrue(steps, f"{label}: what is below moved")
        self.assertTrue(all(s < 0 for s in steps) if closing else all(s > 0 for s in steps),
                        f"{label}: it only ever goes one way: {steps}")
        travel = abs(ys[-1] - ys[0])
        share = travel / len(stale)   # an even frame's share of the way
        if closing:
            self.assertLessEqual(abs(steps[0]), max(2, math.ceil(2 * share)), f"{label}: the first frame jumps: {steps}")
            self.assertLessEqual(max(abs(s) for s in steps), max(3, math.ceil(4 * share)), f"{label}: a snap: {steps}")

    def open_and_close(self, label, window, toggle, below, page, fold=None, body=None):
        """Open, then close; returns nothing, fails on a jump, a stale frame, a cover left or a changed layout."""
        before, y_before = places(page), self.y_of(window, below) if below is not None else None
        for closing in (False, True):
            pictured = []

            def turn():
                toggle()
                pictured.append(getattr(fold, "_shot", None) is not None)

            stale, ys = self.step(window, turn, below)
            run = f"{label} {'close' if closing else 'open'}"
            if pictured[0] or below is None:
                # Drawn from pictures (FoldShot) the real page is laid out once, under the picture: only what is on
                # screen counts, and every frame of it must be the window's own.
                self.assertGreater(len(stale), 40, f"{run}: it moves over the whole run")
                self.assertEqual(max(stale), 0, f"{run}: a frame on screen isn't what the window draws: {stale}")
            else:
                self.glides(run, stale, ys, closing)
            if body is not None:
                self.assertEqual(body.isHidden(), closing, f"{run}: the content hides only when it has closed")
        wait(30)
        self.assertEqual(covers(window), [], f"{label}: nothing drawn ahead stays on screen")
        if below is not None:
            self.assertEqual(self.y_of(window, below), y_before, f"{label}: what is below is back where it was")
        self.assertEqual(places(page), before, f"{label}: the page is as it was before it opened")
        screen = window.windowHandle().screen()
        shown = screen.grabWindow(window.winId()).toImage().convertToFormat(QImage.Format.Format_RGB32)
        fresh = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
        self.assertEqual(differing(shown, fresh), 0, f"{label}: no ghost left on screen")

    def new_world(self, size):
        window = self.window(size)
        view = window.views[V.NEW_WORLD]
        view.start()
        window.open_view(V.NEW_WORLD)
        window.page_enter.tween.finish()
        wait(350)
        view.show_part("play")
        wait(500)
        view.say_problem = self.fail
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        return window, view

    def test_review_import_groups_close_the_way_they_open(self):
        for size in ((1360, 900), (1280, 800)):
            window, view = self.new_world(size)
            view.import_path(sample_zip(self.folder))
            wait(600)
            panel = view.reviewing
            self.assertGreaterEqual(len(panel.rows), 3)
            for row in panel.rows[:3]:
                self.assertEqual(row.more.text(), "Show")
                self.open_and_close(f"{size} Review import · {row.group.title}", window, row.more.click,
                                    self.below(row), view.form, body=row.values)
                self.assertEqual(row.more.text(), "Show")
            window.close()
            self.retire(window)

    def test_a_review_group_closing_is_turned_round_without_a_jump(self):
        window, view = self.new_world((1360, 900))
        view.import_path(sample_zip(self.folder))
        wait(600)
        row = view.reviewing.rows[0]
        below = self.below(row)
        start = self.y_of(window, below)
        self.step(window, row.more.click, below)
        stale, ys = self.step(window, row.more.click, below, rapid=True)   # closing, then Show again mid-way
        self.check_moves("Review import, turned round", stale, ys, rapid=True)
        self.assertFalse(row.values.isHidden())
        self.assertEqual(row.more.text(), "Hide")
        self.step(window, row.more.click, below)
        self.assertEqual(self.y_of(window, below), start)
        self.assertEqual(covers(window), [])

    def test_with_less_motion_a_review_group_closes_in_one_step_with_no_bounce(self):
        """No run then: the values go at once. The page must settle in that one step (before: up, back, up)."""
        window, view = self.new_world((1360, 900))
        view.import_path(sample_zip(self.folder))
        wait(600)
        row = view.reviewing.rows[0]
        below = self.below(row)
        start = self.y_of(window, below)
        screen = window.windowHandle().screen()
        with mock.patch("sharever_connect.components.reduces_motion", return_value=True):
            for closing in (False, True):
                row.more.click()
                ys, stale = [], []
                for _ in range(6):
                    QApplication.processEvents()
                    ys.append(self.y_of(window, below))
                    shown = screen.grabWindow(window.winId()).toImage().convertToFormat(QImage.Format.Format_RGB32)
                    fresh = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
                    stale.append(differing(shown, fresh))
                self.assertEqual(len(set(ys)), 1, f"closing {closing}: settled in one step: {ys}")
                # The first may still be the page as it was, whole: the new one is drawn with the next refresh.
                self.assertEqual(max(stale[1:]), 0, f"closing {closing}: no stale frame: {stale}")
                self.assertEqual(row.values.isHidden(), closing)
        self.assertEqual(self.y_of(window, below), start)

    def test_how_it_plays_folds_close_the_way_they_open(self):
        """Adjust settings and Mods, then Mod settings, the card an import brings under them."""
        for size in ((1360, 900), (1280, 800)):
            window, view = self.new_world(size)
            for fold in (view.adjust, view.mods_card):
                self.open_and_close(f"{size} How it plays · {fold.title.text()}", window, fold.header.clicked.emit,
                                    self.below(fold), view.form, fold=fold, body=fold.body)
            view.import_path(sample_zip(self.folder))
            wait(600)
            view.go_on()   # Use everything: back on How it plays, with the import's Mod settings card
            wait(600)
            fold = view.mod_settings_card
            self.assertTrue(fold.isVisible(), "the import brought mod settings")
            area = window.stack.currentWidget()
            area.ensureWidgetVisible(fold, 0, 120)
            wait(200)
            self.open_and_close(f"{size} How it plays · Mod settings", window, fold.header.clicked.emit,
                                self.below(fold), view.form, fold=fold, body=fold.body)
            window.close()
            self.retire(window)

    def test_diagnostics_and_support_folds_close_the_way_they_open(self):
        window = self.window()
        for key, names in ((V.DIAGNOSTICS, ("all_checks", "activity")), (V.SUPPORT, ("costs", "supporters"))):
            window.open_view(key)
            window.page_enter.tween.finish()
            wait(400)
            view = window.views[key]
            for name in names:
                fold = getattr(view, name)
                area = window.stack.currentWidget()
                if hasattr(area, "ensureWidgetVisible"):
                    area.ensureWidgetVisible(fold, 0, 120)
                    wait(200)
                toggle = fold.header.click if isinstance(fold, Collapsible) else fold.header.clicked.emit
                if name == "all_checks":
                    fold.set_expanded(False, animate=False)   # the only one open from the start
                    wait(200)
                self.assertFalse(fold.expanded, f"{name} starts closed")
                self.open_and_close(f"{name}", window, toggle, self.below(fold), fold.parentWidget(), fold=fold,
                                    body=fold.body)

    def test_a_box_with_a_fixed_height_folds_and_keeps_its_height(self):
        """Show lines and an admin report's Diagnostics are 180 px text boxes: a fixed height is a minimum too,
        which held them open, so they came and went in one frame."""
        window = QWidget()
        # A real window has a title. Connect's guard (on once any test made its window) keeps a plain one without
        # off the screen, so the pictures of what is on screen were empty in the full run.
        window.setWindowTitle("Fold")
        self.addCleanup(window.deleteLater)
        column = QVBoxLayout(window)
        column.addWidget(QLabel("Above"))
        box = QPlainTextEdit("ActiveMods=731604991")
        box.setFixedHeight(180)
        box.hide()
        column.addWidget(box)
        below = QLabel("Below")
        column.addWidget(below)
        column.addStretch(1)
        window.resize(500, 500)
        window.show()
        wait(100)
        start = self.y_of(window, below)
        motion = Reveal.of(box)
        for closing in (False, True):
            stale, ys = self.step(window, lambda: motion.set_open(not closing), below)
            # The y only: a bare text box paints its own scroll bar a frame late, which is not the fold's doing.
            self.glides(f"fixed box {'close' if closing else 'open'}", stale, ys, closing, fresh=False)
            self.assertEqual(box.isHidden(), closing)
            self.assertEqual((box.minimumHeight(), box.maximumHeight()), (180, 180), "its own height is back")
            if not closing:
                self.assertEqual(box.height(), 180)
        self.assertEqual(self.y_of(window, below), start)
        plain = QLabel("free")   # a widget with no fixed height is left free, as before
        column.insertWidget(1, plain)
        Reveal.of(plain).set_open(False, animate=False)
        Reveal.of(plain).set_open(True, animate=False)
        self.assertEqual(plain.maximumHeight(), UNLIMITED)
        window.close()


if __name__ == "__main__":
    unittest.main()
