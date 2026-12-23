"""Map art v2 on a maximized 2560 x 1440 screen: the Worlds page fades in and scrolls within the frame budget,
every card shows its map's whole picture, and nothing is decoded while scrolling."""
import time
from unittest.mock import patch

from sharever_connect import map_art
from sharever_connect.ark_worlds import World
from sharever_connect.components import Emblem
from sharever_connect.views.common import HOME, WORLDS
from tests import test_shell_motion, test_ui
from tests.test_feel import FRAME_BUDGET_S

MAPS = ("TheIsland", "Ragnarok", "ScorchedEarth_P", "Aberration_P", "Extinction", "TheCenter", "Valguero_P",
        "CrystalIsles", "LostIsland", "Fjordur", "Genesis", "Gen2")
TWELVE = tuple(World(f"w{n:02d}", MAPS[n], f"Test world {n + 1}", "x", n % 3 == 0) for n in range(12))


class MapArtFrameTests(test_shell_motion.ShellMotionTests):
    locals().update({n: None for n in dir(test_shell_motion.ShellMotionTests) if n.startswith("test_")})

    def worlds_window(self, size=(2560, 1380)):
        window = self.make(test_ui.IDLE, worlds=TWELVE)
        window.guide.close_guide()
        window.resize(*size)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(HOME)
        window.page_enter.tween.finish()
        self.pump(6)
        return window

    def bands(self, window):
        found = [row.line.findChild(Emblem) for row in window.views[WORLDS].rows_by_key().values()]
        return [band for band in found if band is not None and band.band]

    def settle_art(self):
        for _ in range(3):
            map_art.store().wait()
            self.pump(6)

    def test_every_card_shows_its_maps_whole_picture(self):
        for size in ((1360, 900), (2560, 1380)):
            window = self.worlds_window(size)
            window.open_view(WORLDS)
            window.page_enter.tween.finish()
            self.settle_art()
            bands = self.bands(window)
            self.assertEqual(len(bands), 12, size)
            for band in bands:
                with self.subTest(size=size, map=band.map_name):
                    self.assertEqual(band.height(), map_art.card_height(band.width()))
                    self.assertIsNotNone(band.band_art(), "decoded and ready")
            keys = {band.band_request()[1] for band in bands}
            self.assertEqual(len(keys), 12, "twelve maps, twelve pictures (Genesis 1 and 2 differ)")
            window.hide()

    def test_the_fade_into_worlds_and_a_scroll_keep_every_frame_in_budget(self):
        window = self.worlds_window()
        window.open_view(WORLDS)
        seen, slowest = self.column_run(window.page_enter)
        self.fade_through(seen, "fade into Worlds")
        self.assertLess(slowest, FRAME_BUDGET_S, f"fade: a frame took {slowest * 1000:.1f} ms")
        self.settle_art()
        bar = window.stack.currentWidget().verticalScrollBar()
        self.assertGreater(bar.maximum(), 0, "twelve taller cards scroll")
        made = []
        real = map_art.make
        with patch.object(map_art, "make", lambda *args: made.append(args) or real(*args)):
            slowest = 0.0
            for value in list(range(0, bar.maximum() + 1, 40)) + list(range(bar.maximum(), -1, -40)):
                started = time.perf_counter()
                bar.setValue(value)
                window.repaint()
                self.pump(1)
                slowest = max(slowest, time.perf_counter() - started)
        self.assertEqual(made, [], "nothing decoded while scrolling")
        self.assertLess(slowest, FRAME_BUDGET_S, f"scroll: a frame took {slowest * 1000:.1f} ms")
