"""Step 8, 4K pass: what a maximized window on a big screen showed wrong."""

import time
import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect.components import apply_theme
from sharever_connect.views.common import SETTINGS, WORLDS
from tests import test_ui


def pump(app, seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()


class BigScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self, width, height):
        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make(test_ui.IDLE)
        window.guide.close_guide()
        window.tour.hide()
        window.resize(width, height)
        window.show()
        pump(self.app, 0.2)
        return window

    def test_world_cards_sit_right_under_the_tabs_from_the_first_frame(self):
        for size in ((2560, 1420), (1360, 900)):
            window = self.window(*size)
            view = window.views[WORLDS]
            window.open_view(WORLDS)
            self.app.processEvents()   # what the page change pictures, on its first frame
            first = view.split.height()
            pump(self.app, 0.3)
            self.assertEqual(first, view.split.height(), f"{size}: the cards moved after the page showed")

    def test_settings_cards_are_as_tall_as_their_words(self):
        apply_theme(self.app)
        window = self.window(2560, 1420)
        window.open_view(SETTINGS)
        pump(self.app, 0.3)
        page = window.views[SETTINGS]
        cards = [card for card in page.cards if card.isVisible()] + [page.you]
        self.assertGreaterEqual(len(cards), 5)

        def words(card):
            layout = card.layout()   # and the card's own border around it, which only its size hint counts
            border = max(0, card.sizeHint().height() - layout.sizeHint().height())
            return border + (layout.totalHeightForWidth(card.width()) if layout.hasHeightForWidth() else
                             layout.sizeHint().height())

        late = time.perf_counter() + 3   # on a busy PC the page is laid out a moment later; what stays wrong is found
        while any(card.height() > words(card) + 1 for card in cards) and time.perf_counter() < late:
            pump(self.app, 0.05)
        for card in cards:
            self.assertLessEqual(card.height(), words(card) + 1, card.accessibleName())

if __name__ == "__main__":
    unittest.main()


class WarmUpTests(unittest.TestCase):
    """Pages drawn ahead after start wait while anything moves, not only big motion (step 8, 4K)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_small_motion_holds_the_warm_up_back_for_a_while(self):
        from unittest.mock import patch
        from sharever_connect import window as window_module
        from sharever_connect.frame_clock import clock
        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make(test_ui.IDLE)
        window.show()
        pump(self.app, 0.1)
        moving = type("Small", (), {"big": False, "_advance": lambda self, now: None})()
        clock().running.append(moving)
        self.addCleanup(lambda: moving in clock().running and clock().running.remove(moving))
        warmed = []
        with patch.object(window_module, "warm_page", lambda page, area: warmed.append(page)), \
                patch.object(window_module.QTimer, "singleShot", lambda *args: None), \
                patch.object(window, "show_ahead", lambda index: None):
            window.warm_pages([1])
            self.assertEqual(warmed, [], "the sidebar's pill still glides: nothing is drawn ahead")
            for _ in range(window_module.WARM_PATIENCE):
                window.warm_pages([1])
            self.assertEqual(len(warmed), 1, "something that never stops holds it back only for a while")


class SidebarFoldTests(unittest.TestCase):
    """The sidebar's fold (build14 feedback: "choppy, it jumps")."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self, width=1600, height=1000):
        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make(test_ui.IDLE)
        window.can_save = False
        window.resize(width, height)
        window.show()
        pump(self.app, 0.3)
        return window

    def fold_steps(self, window, seen):
        from PySide6.QtCore import QPoint
        steps = []

        def step(_value):
            steps.append((window.sidebar.mapTo(window, QPoint(0, 0)).x(),
                          window.fold_cover.x() if window.fold_cover is not None else None,
                          window.sidebar.width()))
            seen()
        window.fold.changed.connect(step)
        window.toggle_sidebar()
        pump(self.app, 0.6)
        window.fold.changed.disconnect(step)
        return steps

    def test_the_sidebar_stays_at_the_window_edge_and_the_page_lands_where_its_picture_was(self):
        window = self.window()
        for name in ("collapse", "expand"):
            steps = self.fold_steps(window, lambda: None)
            self.assertGreater(len(steps), 3, name)
            self.assertEqual({x for x, _cover, _width in steps}, {0}, f"{name}: the sidebar slid sideways")
            last_cover = [cover for _x, cover, _width in steps if cover is not None][-1]
            page_x = window.stack.mapTo(window.main_area, window.stack.rect().topLeft()).x()
            self.assertLessEqual(abs(last_cover - page_x), 1, f"{name}: the page jumped when the fold ended")

    def test_the_background_is_not_made_again_at_every_fold_step(self):
        window = self.window()
        backdrop = window.centralWidget()
        from sharever_connect.components import Backdrop
        self.assertIsInstance(backdrop, Backdrop)
        made = []
        original = backdrop.render_background
        backdrop.render_background = lambda: (made.append(1), original())[1]
        self.addCleanup(lambda: setattr(backdrop, "render_background", original))
        painted = []
        steps = self.fold_steps(window, lambda: (backdrop.repaint(), painted.append(1)))
        self.assertGreater(len(painted), 3)
        self.assertEqual(made, [], f"the whole 4K background was made again {len(made)} times in {len(steps)} steps")

    def test_a_fold_is_paced_by_what_folds_cost_not_by_cheaper_page_fades(self):
        import gc
        from unittest.mock import patch
        from sharever_connect import frame_clock
        self.enterContext(patch.object(frame_clock, "refresh_hz", return_value=240.0))
        clock = frame_clock.FrameClock()
        clock.set_size((2560, 1400))
        clock.seen[((2560, 1400), "page")] = [3.0]     # page fades: one refresh
        clock.seen[((2560, 1400), "sidebar")] = [7.0]  # folds: two
        fade, fold = frame_clock.ClockAnimation(big="page"), frame_clock.ClockAnimation(big="sidebar")
        clock.running = []
        clock.add(fade)
        self.assertEqual(clock.big_every, 1)
        clock.remove(fade)
        clock.add(fold)
        self.assertEqual(clock.big_every, 2)
        clock.remove(fold)
        clock.seen.pop(((2560, 1400), "sidebar"))
        clock.seen[((2560, 1400), "page")] = [7.0]
        unseen = frame_clock.ClockAnimation(big="never seen")
        clock.add(unseen)
        self.assertEqual(clock.big_every, 2, "a kind not seen yet is paced like the dearest one seen")
        clock.remove(unseen)   # the clock rests and gives garbage collection back (left held, it broke later tests)
        self.assertTrue(gc.isenabled())

    def test_the_background_drawn_straight_matches_the_whole_picture(self):
        window = self.window()
        backdrop = window.centralWidget()
        self.fold_steps(window, lambda: None)   # the pages' area moved: the picture is no longer kept
        pump(self.app, 0.1)
        backdrop.cache = type(backdrop.cache)()
        self.assertIsNotNone(backdrop.base)
        straight = backdrop.grab().toImage()
        backdrop.cache = backdrop.render_background()
        whole = backdrop.grab().toImage()
        self.assertEqual(straight.size(), whole.size())
        self.assertTrue(straight == whole, "the background drawn in parts differs from the whole picture")


class FoldHeaderTests(unittest.TestCase):
    """A fold's header stays under the pointer while the section opens and closes (build14: Support's slid up)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_support_folds_keep_their_header_in_place(self):
        from PySide6.QtCore import QPoint
        from sharever_connect.views.common import SUPPORT
        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make(test_ui.IDLE)
        window.can_save = False
        window.resize(1600, 2400)   # taller than the page: it has spare height to share
        window.show()
        window.open_view(SUPPORT)
        pump(self.app, 0.5)
        from sharever_connect.views.support import SupportView
        view = window.stack.currentWidget().findChild(SupportView) or window.stack.currentWidget()
        self.assertTrue(hasattr(view, "folds"))
        for card in view.folds:
            for open_ in (True, False):
                before = card.mapTo(window, QPoint(0, 0)).y()
                card.set_expanded(open_)
                pump(self.app, 0.6)
                self.assertEqual(card.mapTo(window, QPoint(0, 0)).y(), before, "the fold's header moved")
