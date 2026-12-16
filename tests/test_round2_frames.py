"""Round 2's new pages move as smoothly as the rest: the cross-fade into Home, Help and Support on a maximized
2560 x 1440 screen, and a Help answer group folding open, stay within the frame budget on every frame."""
import time

from sharever_connect.views.common import HELP, HOME, SETTINGS, SUPPORT
from tests import test_shell_motion
from tests.test_feel import FRAME_BUDGET_S


class RoundTwoFrameTests(test_shell_motion.ShellMotionTests):
    locals().update({n: None for n in dir(test_shell_motion.ShellMotionTests) if n.startswith("test_")})

    def big_window(self):
        window = self.window()
        window.resize(2560, 1380)
        self.pump(6)
        return window

    def test_the_fade_into_each_new_page_keeps_every_frame_in_budget(self):
        window = self.big_window()
        for target in (HOME, HELP, SUPPORT, HOME):
            window.nav[SETTINGS].click()
            window.page_enter.tween.finish()
            self.pump(4)
            window.nav[target].click()
            enter = window.page_enter
            self.assertTrue(enter.isVisible(), target)
            seen, slowest = self.column_run(enter)
            self.fade_through(seen, f"fade into {target}")
            self.assertLess(slowest, FRAME_BUDGET_S, f"page {target}: a frame took {slowest * 1000:.1f} ms")

    def test_a_help_answer_group_folds_open_within_the_budget(self):
        window = self.big_window()
        window.open_view(HELP)
        window.page_enter.tween.finish()
        self.pump(4)
        group = window.views[HELP].answer_groups[0]
        group.set_expanded(True)
        motion = group._shot or group.motion   # round 3: it folds from pictures (FoldShot)
        self.assertTrue(motion.running)
        slowest = 0.0
        while motion.running:
            animation = motion.animation
            started = time.perf_counter()
            animation.setCurrentTime(min(animation.currentTime() + 16, animation.duration()))
            self.pump(1)
            slowest = max(slowest, time.perf_counter() - started)
        self.assertTrue(group.expanded)
        self.assertLess(slowest, FRAME_BUDGET_S, f"a fold frame took {slowest * 1000:.1f} ms")

    def test_worlds_is_warmed_first(self):
        """16 Dec: Worlds is drawn off screen first, so its map pictures decode while nothing moves and the
        first visit's fade doesn't wait on them."""
        from unittest.mock import patch
        from sharever_connect import window as window_module
        from sharever_connect.views.common import WORLDS
        window = self.big_window()
        warmed = []
        with patch.object(window_module, "warm_page", lambda page, area: warmed.append(page)), \
                patch.object(window_module.QTimer, "singleShot", lambda *args: None):
            window.warm_pages()
        self.assertEqual(warmed, [window.stack.widget(WORLDS)])

    def test_pages_are_not_warmed_during_a_page_fade(self):
        """Laying out and painting a page ahead takes 10-20 ms at 2560: it waits until a page fade is over
        (the fade into Home missed its budget when the warmer's timer landed in it)."""
        from unittest.mock import patch
        from sharever_connect import window as window_module
        window = self.big_window()
        window.nav[SETTINGS].click()
        window.page_enter.tween.finish()
        self.pump(4)
        window.nav[HELP].click()
        self.assertTrue(window.page_enter.running)
        index = next(i for i in range(window.stack.count())
                     if window.stack.widget(i).isAncestorOf(window.views[SUPPORT])
                     or window.stack.widget(i) is window.views[SUPPORT])
        warmed = []
        with patch.object(window_module, "warm_page", lambda page, area: warmed.append(page)):
            window.warm_pages([index])
            self.assertEqual(warmed, [], "nothing is warmed while the fade runs")
            window.page_enter.tween.finish()
            self.pump(2)
            ended = time.perf_counter() + 2
            while not warmed and time.perf_counter() < ended:
                self.pump(1)
        self.assertEqual(warmed, [window.stack.widget(index)], "warmed once the fade is over")

    def test_a_banner_fade_mask_matches_its_curve(self):
        """The banner's left fade is made with Qt, not a Python loop per pixel (that held the worker thread's
        lock on Python for about 20 ms and stalled frames): each column still averages to its smoothstep."""
        from sharever_connect import map_art
        width, height = 600, 64
        mask = map_art.fade_mask(width, height, 1)
        for x in range(0, mask.width(), 5):
            exact = map_art.smoothstep(((x + 0.5) / width - map_art.FADE_FROM) / (map_art.FADE_TO - map_art.FADE_FROM)) * 255
            values = [mask.pixelColor(x, y).alpha() for y in range(height)]
            self.assertLess(abs(sum(values) / height - exact), 1.0, x)
            self.assertLessEqual(max(values) - min(values), 2, x)
        started = time.perf_counter()
        map_art.fade_mask(2111, 64, 2)
        self.assertLess(time.perf_counter() - started, 0.010)
