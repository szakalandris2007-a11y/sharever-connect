"""A press on a Worlds card with the real mouse (0.5.6, the owner: "nem tudom rákattintani, mert rögtön a szerver page-re
dob be"): its button starts or joins, wherever on it the pointer is and while it still grows under it; anywhere else on
the card opens the world's page and starts nothing. The same at 150 %, in a process of its own."""

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from sharever_connect.views.common import HOSTING, WORLDS
from sharever_connect.views.start_join import WORDS
from tests import test_ui, test_unsaved

ROOT = Path(__file__).resolve().parent.parent
CHILD = "CARD_PRESS_CHILD"
GROWS_MS = 60   # in the middle of the hover's growth (pop.HOVER_IN_MS)


def points(rect):
    """The middle and just inside each edge."""
    mid = rect.center()
    return {"middle": mid, "left": QPoint(rect.left() + 1, mid.y()), "right": QPoint(rect.right() - 1, mid.y()),
            "top": QPoint(mid.x(), rect.top() + 1), "bottom": QPoint(mid.x(), rect.bottom() - 1)}


class Mouse:
    """The pointer's own way to a widget: onto the card first, then the press where it stands."""

    def settle(self, ms):
        until = time.monotonic() + ms / 1000
        while time.monotonic() < until:
            self.app.processEvents()
            time.sleep(0.002)

    def click(self, widget, at, hover_ms=0, from_below=60):
        window = widget.window().windowHandle()
        pos = widget.mapTo(widget.window(), at)
        QTest.mouseMove(window, pos - QPoint(0, from_below))
        self.settle(20)
        QTest.mouseMove(window, pos)
        self.settle(hover_ms)
        QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        self.settle(10)
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
        self.settle(20)


class StartOnACard(Mouse, test_unsaved.UnsavedCase):
    locals().update({name: None for name in dir(test_unsaved.UnsavedCase) if name.startswith("test_")})

    def card(self):
        view = self.window.views[WORLDS]
        self.window.open_view(WORLDS)
        self.settle(30)
        return next(row for row in view.rows_by_key().values() if row.go is not None)

    def test_the_button_starts_at_its_edges_and_while_it_grows(self):
        self.window.show()
        self.window.resize(1280, 860)
        for hover in (0, GROWS_MS, 400):   # 400: the page behind has been filled ahead by then (RowClicks)
            for where, at in points(self.card().go.rect()).items():
                with self.subTest(where, hover=hover), mock.patch.object(type(self.page), "press_main") as pressed:
                    row = self.card()
                    self.assertEqual(row.go.text(), WORDS)
                    self.click(row.go, at, hover)
                    pressed.assert_called_once_with(True)
                    self.assertEqual(self.page.key, row.key)

    def test_the_rest_of_the_card_only_opens_the_page(self):
        self.window.show()
        self.window.resize(1280, 860)
        row = self.card()
        go = row.go.geometry()
        for at in (QPoint(row.line.width() // 2, 30), QPoint(go.right() + 12, go.center().y()),
                   QPoint(go.center().x(), go.bottom() + 6)):
            with self.subTest(at), mock.patch.object(type(self.page), "press_main") as pressed:
                row = self.card()
                self.click(row.line, at)
                pressed.assert_not_called()
                self.assertEqual((self.window.stack.currentIndex(), self.page.key), (HOSTING, row.key))

    def test_a_press_that_began_elsewhere_opens_nothing(self):
        self.window.show()
        row = self.card()
        window, line = self.window.windowHandle(), row.line
        QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         line.mapTo(self.window, QPoint(40, 40)))
        away = line.mapTo(self.window, QPoint(40, line.height() + 5))
        QTest.mouseMove(window, away)
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, away)
        self.settle(20)
        self.assertEqual(self.window.stack.currentIndex(), WORLDS)


class JoinOnACard(Mouse, test_ui.ScreenTests):
    locals().update({name: None for name in dir(test_ui.ScreenTests) if name.startswith("test_")})

    def test_join_on_the_world_running_here_joins(self):
        """Its page has Live's buttons and no main one, so the card's Join only opened the page."""
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.resize(1280, 860)
        view = window.views[WORLDS]
        self.hosting.request_join = mock.MagicMock()
        for where, at in points(self.live(window, view).go.rect()).items():
            with self.subTest(where):
                row = self.live(window, view)
                self.assertEqual(row.go.text(), "Join")
                self.click(row.go, at, GROWS_MS)
                self.hosting.request_join.assert_called_once_with()
                self.assertEqual(window.stack.currentIndex(), HOSTING)
                self.hosting.request_join.reset_mock()

    def live(self, window, view):
        window.open_view(WORLDS)
        self.settle(30)
        return next(row for row in view.rows_by_key().values() if row.go is not None)


@unittest.skipIf(os.environ.get(CHILD), "this is that process")
class AtAnotherScale(unittest.TestCase):
    def test_at_150_percent(self):
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": "1.5", CHILD: "1",
               "QT_SCALE_FACTOR_ROUNDING_POLICY": "PassThrough", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
        ran = subprocess.run([sys.executable, "-m", "unittest", "tests.test_card_press"], cwd=ROOT, env=env,
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        self.assertEqual(ran.returncode, 0, ran.stderr[-3000:])


if __name__ == "__main__":
    unittest.main()
