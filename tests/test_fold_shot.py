"""Round 3: a Settings group folds from two pictures (FoldShot), with no layout per frame, and its last frame
is the laid-out page to the pixel."""

import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QImage, QPainter

from sharever_connect import components
from sharever_connect.components import FoldCard, FoldShot
from sharever_connect.views.common import SETTINGS
from sharever_connect.views.setting_rows import OpenCard
from tests import test_shell_motion

FRAME_BUDGET_S = test_shell_motion.FRAME_BUDGET_S


class FoldShotTests(test_shell_motion.ShellMotionTests):
    locals().update({n: None for n in dir(test_shell_motion.ShellMotionTests) if n.startswith("test_")})

    def settings(self, size=(1360, 900), whole=True):
        """More settings, its groups that fold closed and in sight: the tiles above them take the first 700 px."""
        window = self.window()
        window.resize(size[0], size[1] + 500 if whole else size[1])
        self.pump(4)
        window.open_view(SETTINGS)
        window.page_enter.tween.finish()
        page = window.views[SETTINGS]
        page.open_section("worlds")   # build13 plan: Settings' groups live on its pages; this one has three
        for group in page.groups.values():
            group.set_expanded(False, animate=False)
        self.pump(6)
        groups = [g for g in page.findChildren(FoldCard) if g.isVisible() and not isinstance(g, OpenCard)]
        self.assertTrue(groups, "Settings has folding groups")
        return window, groups

    def screen(self, window, widget):
        """``widget``'s area as the window draws it (backdrop included)."""
        corner = widget.mapTo(window, QPoint(0, 0))
        return window.grab(QRect(corner, widget.size())).toImage().convertToFormat(QImage.Format.Format_RGB32)

    def frame_at(self, shot, value):
        shot.value = value
        ratio = shot.devicePixelRatioF()
        image = QImage(shot.size() * ratio, QImage.Format.Format_RGB32)
        painter = QPainter(image)
        shot.frame(painter)
        painter.end()
        return image

    def run_shot(self, shot):
        slowest, last = 0.0, time.perf_counter()
        seen = []
        ended = last + 3
        while shot.running and time.perf_counter() < ended:
            self.app.processEvents()
            now = time.perf_counter()
            slowest = max(slowest, now - last)
            last = now
            seen.append(shot.value)
        return seen, slowest

    def check_group(self, size, index):
        window, groups = self.settings(size)
        group = groups[min(index, len(groups) - 1)]
        was = group.expanded
        with patch.object(components.Reveal, "_settle", wraps=group.motion._settle) as settle:
            group.header.clicked.emit()
            shot = group._shot
            self.assertIsInstance(shot, FoldShot, "it folds from pictures")
            shot_top = shot.top
            calls = settle.call_count
            animation = shot.animation
            animation.pause()
            values, slowest = [], 0.0
            while True:
                started = time.perf_counter()
                animation.setCurrentTime(min(animation.currentTime() + 16, animation.duration()))
                shot.repaint()
                slowest = max(slowest, time.perf_counter() - started)
                values.append(shot.value)
                if animation.currentTime() >= animation.duration():
                    break
            last = self.frame_at(shot, shot.value)   # the run's last frame
            shot.finish()
            self.assertEqual(settle.call_count, calls, "no layout while it moves")
        self.assertIsNone(group._shot, "the pictures go when it lands")
        self.assertNotEqual(group.expanded, was)
        self.pump(3)
        real = self.screen(window, window.views[SETTINGS].parentWidget())   # the viewport
        ratio = window.devicePixelRatioF()
        real_part = real.copy(QRect(0, round(shot_top * ratio), last.width(), last.height()))
        self.assertEqual(real_part.size(), last.size())
        differing = sum(1 for y in range(0, last.height(), 3) for x in range(0, last.width(), 3)
                        if real_part.pixel(x, y) != last.pixel(x, y))
        self.assertEqual(differing, 0, f"{size} group {index}: the last frame differs from the page")
        rising = not was
        steps = [b - a for a, b in zip(values, values[1:])]
        self.assertTrue(all(s >= -1e-9 for s in steps) if rising else all(s <= 1e-9 for s in steps), values)
        self.assertLess(slowest, FRAME_BUDGET_S, f"a fold frame took {slowest * 1000:.1f} ms")

    def test_a_group_opens_and_closes_from_pictures_ending_on_the_page_to_the_pixel(self):
        for size in ((1360, 900), (2560, 1380)):
            for index in (0, 2):
                self.check_group(size, index)   # opens (or closes) it
                self.check_group(size, index)   # and back

    def test_a_second_click_turns_it_round_from_where_it_is(self):
        window, groups = self.settings()
        group = groups[0]
        was = group.expanded
        group.header.clicked.emit()
        shot = group._shot
        shot.animation.setCurrentTime(120)
        midway = shot.value
        self.assertTrue(0 < midway < 1)
        group.header.clicked.emit()
        self.assertIs(group._shot, shot, "the same pictures, turned round")
        self.assertEqual(group.expanded, was)
        self.assertAlmostEqual(shot.animation.startValue(), midway, places=3)
        shot.finish()
        self.assertIsNone(group._shot)

    def test_a_scroll_ends_it_at_once(self):
        window, groups = self.settings()
        group = groups[0]
        group.header.clicked.emit()
        shot = group._shot
        self.assertIsNotNone(shot)
        bar = window.views[SETTINGS].parentWidget().parentWidget().verticalScrollBar()
        if bar.maximum() == 0:
            self.skipTest("nothing to scroll")
        bar.setValue(min(bar.maximum(), bar.value() + 40))
        self.assertIsNone(group._shot)
        self.assertFalse(shot.isVisible())

    def test_pictures_made_ahead_make_the_click_only_start_the_fold(self):
        window, groups = self.settings((2560, 1380))
        group = groups[0]
        self.assertTrue(FoldShot.prepare(group))
        self.pump(3)
        self.assertTrue(components.PREPARED.has(group), "nothing changed: the pictures still hold")
        with patch.object(FoldShot, "picture", wraps=FoldShot.picture) as picture:
            started = time.perf_counter()
            group.header.clicked.emit()
            spent = time.perf_counter() - started
            self.assertEqual(picture.call_count, 0, "both pictures were ready")
        shot = group._shot
        self.assertIsInstance(shot, FoldShot)
        self.assertEqual(len(shot.pictures), 2)
        self.assertLess(spent, 0.025, f"the click took {spent * 1000:.1f} ms")
        shot.finish()

    def test_a_change_under_the_pictures_spoils_them(self):
        window, groups = self.settings((1360, 900))
        group = groups[0]
        group.set_expanded(True, animate=False)
        self.pump(6)
        self.assertTrue(FoldShot.prepare(group))
        self.pump(3)
        group.rows[0].update()   # something below the header repaints (a row's state changed)
        self.pump(3)
        self.assertFalse(components.PREPARED.has(group))
        group.header.clicked.emit()
        self.assertIsNotNone(group._shot, "it still folds, from pictures made on the click")
        group._shot.finish()

    def test_the_pointer_on_a_header_prepares_its_pictures(self):
        window, groups = self.settings((1360, 900))
        group = groups[-1]
        components.PREPARED.forget(group)
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        QApplication.sendEvent(group.header, QEvent(QEvent.Type.Enter))
        ended = time.perf_counter() + 2
        while not components.PREPARED.has(group) and time.perf_counter() < ended:
            self.app.processEvents()
        self.assertTrue(components.PREPARED.has(group))


if __name__ == "__main__":
    unittest.main()
