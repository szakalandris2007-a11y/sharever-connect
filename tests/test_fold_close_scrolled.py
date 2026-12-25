"""build13 (the owner): every Settings group closed badly. Scrolled down, at a whole-number scale, closing a group
made the page shorter than where it was scrolled to: the view had to come up, the fold's pictures couldn't
show that, and the group snapped shut with no motion at all. Now it folds live there, like at 150 %."""

import time

from sharever_connect.components import CLOSE_MS, FoldCard
from tests import test_fold_shot


class CloseScrolledTests(test_fold_shot.FoldShotTests):
    locals().update({n: None for n in dir(test_fold_shot.FoldShotTests) if n.startswith("test_")})

    def test_a_group_closing_at_the_bottom_still_moves(self):
        # build13 plan: a Settings page holds two or three groups, so a shorter window makes it scroll.
        window, groups = self.settings((1360, 640), whole=False)
        area = window.stack.currentWidget()
        bar = area.verticalScrollBar()
        for group in groups:
            group.set_expanded(True, animate=False)
        group = max(groups, key=lambda g: g.y())   # the bottom one: closing it pulls the view up
        self.pump(6)
        self.assertGreater(bar.maximum(), 0, "open, the page scrolls")
        bar.setValue(bar.maximum())
        self.pump(4)
        scrolled = bar.value()
        group.set_expanded(False)
        self.assertIsNone(group._shot, "no pictures: the page must come up with the group")
        self.assertTrue(group.motion.running, "it folds live, not at once")
        heights, values = [], []
        started = time.perf_counter()
        while group.motion.running and time.perf_counter() - started < 2:
            self.app.processEvents()
            heights.append(group.body.height())
            values.append(bar.value())
        took = (time.perf_counter() - started) * 1000
        self.assertGreater(len(set(heights)), 5, "the height passes through the run, frame by frame")
        self.assertGreater(took, CLOSE_MS * 0.6, "it takes about as long as opening")
        self.assertEqual(heights, sorted(heights, reverse=True), "it only ever closes")
        self.assertEqual(values, sorted(values, reverse=True), "the view comes up smoothly with it")
        self.assertLess(bar.value(), scrolled)
        self.assertFalse(group.expanded)
        self.assertEqual(group.body.height(), 0)

    def test_a_group_closing_with_room_below_still_folds_from_pictures(self):
        window, groups = self.settings((1360, 900))
        bar = window.stack.currentWidget().verticalScrollBar()
        group = groups[0]
        group.set_expanded(True, animate=False)
        self.pump(6)
        bar.setValue(0)
        self.pump(4)
        group.set_expanded(False)
        self.assertIsNotNone(group._shot)
        self.assertTrue(group._shot.running)
        group._shot.end()

    def test_pages_are_not_drawn_ahead_while_a_group_folds(self):
        """build13: right after start, drawing Support and Home ahead fell inside a closing group: 25-45 ms."""
        from unittest.mock import patch
        from sharever_connect import window as window_module
        window, groups = self.settings((1360, 900))
        group = groups[0]
        group.set_expanded(not group.expanded)
        self.assertTrue(group.motion.running or (group._shot is not None and group._shot.running))
        pages = [0, 1]
        with patch.object(window_module, "warm_page") as warm:
            window.warm_pages(pages)
        warm.assert_not_called()
        self.assertEqual(pages, [0, 1], "nothing taken from the list: it tries again after the motion")
        if group._shot is not None:
            group._shot.end()
