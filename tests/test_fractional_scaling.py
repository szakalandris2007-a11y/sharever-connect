"""Windows scaling that isn't a whole number (125 %, 150 %, 175 %), build11 feedback points 2 and 5.

At 150 % a page drawn into a picture by parts doesn't line up with the page Qt draws: a closing group showed a
dark band in the gaps and pieces of the next row under its edge (the "grey square"), and the page change ended
with a jump when its picture handed over to the real page. There neither uses a picture of the page: a group
folds live, and the page change fades the backdrop away over the real page."""

import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication

from sharever_connect import components, theme
from sharever_connect.views.setting_rows import OpenCard
from sharever_connect.views.common import HELP, SETTINGS
from tests.test_settings_crash import Base


def differing(a, b, box, step=2):
    count = 0
    for y in range(max(0, box.top()), min(a.height(), box.bottom()), step):
        for x in range(max(0, box.left()), min(a.width(), box.right()), step):
            p, q = a.pixelColor(x, y), b.pixelColor(x, y)
            if abs(p.red() - q.red()) + abs(p.green() - q.green()) + abs(p.blue() - q.blue()) > 30:
                count += 1
    return count


class FractionalTests(Base):
    def store(self, window):
        return window.backingStore().paintDevice().copy()

    def test_whole_ratio(self):
        for ratio, whole in ((1.0, True), (2.0, True), (1.25, False), (1.5, False), (1.75, False)):
            self.assertEqual(components.whole_ratio(SimpleNamespace(devicePixelRatioF=lambda r=ratio: r)), whole)

    def test_a_group_folds_live_and_leaves_nothing_behind_at_150_percent(self):
        window = self.window()
        window.resize(1360, 900)
        self.pump(4)
        for key in (HELP, SETTINGS):
            with self.subTest(key), patch.object(components, "whole_ratio", return_value=False):
                window.open_view(key)
                window.page_enter.end()
                self.pump(4)
                page = window.views[key]
                if key == SETTINGS:   # build13 plan: its groups live on its pages
                    page.open_section("worlds", open_groups=False)
                    self.pump(2)
                group = [c for c in page.findChildren(components.FoldCard) if c.isVisible() and not isinstance(c, OpenCard)][0]
                group.header.clicked.emit()
                self.assertIsNone(group._shot, "no pictures at a fractional scaling")
                group.motion.finish()
                self.pump(4)
                opened = QRect(group.mapTo(window, QPoint(0, 0)), group.size())
                group.header.clicked.emit()
                self.assertIsNone(group._shot)
                self.assertTrue(group.motion.running, "it still folds, live")
                ended = time.monotonic() + 3
                while group.motion.running and time.monotonic() < ended:
                    QApplication.processEvents()
                QApplication.processEvents()   # the landing's own paint: the close's last frame on screen
                # Asked for, and drawn right behind what waited (frame_ready): in the very next turn. Measured from
                # the landing to the paint: 0.6 to 2.6 ms, the same as before frame_ready.
                if window.__dict__.get("_frame_due"):
                    QApplication.processEvents()
                self.assertFalse(window.__dict__.get("_frame_due"), "one turn is enough")
                last = self.store(window)
                self.pump(6)
                settled = self.store(window)
                closed = QRect(group.mapTo(window, QPoint(0, 0)), group.size())
                below = QRect(opened.left() - 20, closed.bottom() + 1, opened.width() + 40,
                              opened.bottom() - closed.bottom() + 40)
                beside = QRect(opened.right() + 2, opened.top(), window.width() - opened.right() - 4, opened.height())
                self.assertEqual(differing(last, settled, below), 0, "below the closed group")
                self.assertEqual(differing(last, settled, beside), 0, "beside it")

    def test_whole_number_scaling_still_folds_from_pictures(self):
        window = self.window()
        window.resize(1360, 1400)   # the groups that fold are under the tiles
        window.open_view(SETTINGS)
        window.page_enter.end()
        window.views[SETTINGS].open_section("worlds", open_groups=False)   # its groups live on its pages
        self.pump(4)
        group = [c for c in window.views[SETTINGS].findChildren(components.FoldCard) if c.isVisible() and not isinstance(c, OpenCard)][0]
        group.header.clicked.emit()
        self.assertIsNotNone(group._shot)
        group._shot.finish()

    def test_the_page_change_fades_the_backdrop_off_the_real_page_at_150_percent(self):
        window = self.window()
        window.resize(1360, 900)
        self.pump(4)
        enter = window.page_enter
        with patch.object(type(enter), "devicePixelRatioF", return_value=1.5):
            window.nav[SETTINGS].click()
            self.assertEqual(enter.mode, "cover")
            self.assertIsNone(enter.shot, "no picture of the page")
            self.assertTrue(window.views[SETTINGS].isVisible(), "the real page is there at once")
            values = []
            ended = time.monotonic() + 3
            while enter.running and time.monotonic() < ended:
                QApplication.processEvents()
                values.append(enter.tween.value)
            last = self.store(window)
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(values, values[1:])), "it only fades in")
        self.assertEqual(values[-1], 1.0)
        self.assertEqual(enter.mode, "pictures")
        self.assertFalse(enter.isVisible())
        self.pump(6)
        area = window.stack.geometry()
        self.assertEqual(differing(last, self.store(window), area), 0, "the last frame is the page as it stays")


if __name__ == "__main__":
    unittest.main()
