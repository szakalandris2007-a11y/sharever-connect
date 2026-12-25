"""Round 3 map art: the website's ARK pictures on Worlds cards and the world page's banner, decoded off the UI
thread, kept per device size, faded in over a flat colour, never decoded while painting."""

import unittest
from unittest.mock import patch

from PySide6.QtGui import QColor

from sharever_connect import map_art
from tests.test_settings_crash import Base


class MapArtTests(Base):
    def test_this_qt_reads_jpeg(self):
        self.assertTrue(map_art.readable())

    def test_every_map_has_its_files(self):
        table = map_art.maps()
        self.assertIn("default", table)
        for name, item in table.items():
            for scale in map_art.SCALES:
                self.assertTrue((map_art.ROOT / "cards" / f"map-{item['card']}@{scale:g}x.jpg").is_file(), name)
            for scale in map_art.SCALES:
                self.assertTrue((map_art.ROOT / "banners" / f"banner-{item['banner']}@{scale:g}x.jpg").is_file())
        for scale in map_art.SCALES:
            self.assertTrue((map_art.ROOT / "game" / f"game-ark@{scale:g}x.jpg").is_file())

    def test_one_picture_per_map_and_every_catalog_map_resolves(self):
        from sharever_connect.ark_worlds import MAPS
        self.assertEqual(map_art.card_key("The Island"), "island")
        self.assertEqual(map_art.card_key("Nowhere"), "ark", "an unknown map: the default")
        self.assertEqual(map_art.banner_key("Nowhere"), "ark")
        self.assertNotEqual(map_art.card_key("Genesis: Part 1"), map_art.card_key("Genesis: Part 2"))
        self.assertNotEqual(map_art.banner_key("Genesis: Part 1"), map_art.banner_key("Genesis: Part 2"))
        for name, _package in MAPS.values():
            with self.subTest(map=name):
                self.assertIn(name, map_art.maps())
                self.assertNotEqual(map_art.card_key(name), "ark")
        files = sorted(p.name for p in (map_art.ROOT / "cards").glob("*@1x.jpg"))
        self.assertEqual(len(files), 13)
        self.assertFalse([f for f in files if f.rsplit("@", 1)[0].endswith(("-a", "-b", "-c"))])

    def test_the_card_picture_is_whole_never_cut(self):
        from PySide6.QtGui import QImageReader
        for scale in map_art.SCALES:
            size = QImageReader(str(map_art.ROOT / "cards" / f"map-island@{scale:g}x.jpg")).size()
            self.assertAlmostEqual(size.height() / size.width(), 2143 / 3840, delta=0.004)
        self.assertEqual(map_art.card_height(316), 176)
        image = map_art.make("card", "island", 316, map_art.card_height(316), 1.5)
        self.assertEqual((image.width(), image.height()), (474, 264))
        self.assertAlmostEqual(image.height() / image.width(), 2143 / 3840, delta=0.004)

    def test_the_smallest_file_that_covers_is_picked(self):
        self.assertTrue(map_art.path("card", "island", 1.0).name.endswith("@1x.jpg"))
        self.assertTrue(map_art.path("card", "island", 1.2).name.endswith("@1.5x.jpg"))
        self.assertTrue(map_art.path("card", "island", 5).name.endswith("@3x.jpg"))
        self.assertIsNone(map_art.path("card", "nothing", 1))

    def test_cover_fills_without_stretching(self):
        image = map_art.make("card", "island", 360, 116, 1.5)
        self.assertEqual((image.width(), image.height()), (540, 174))
        self.assertEqual(image.devicePixelRatio(), 1.5)

    def test_the_banner_is_as_tall_as_the_card_and_fades_in_from_the_left(self):
        image = map_art.make("banner", "island", 1000, 200, 1.0)
        self.assertEqual((image.width(), image.height()), (round(200 * 700 / 232), 200))
        width = image.width()
        self.assertLessEqual(image.pixelColor(int(width * 0.10), 100).alpha(), 1)
        middle = image.pixelColor(int(width * 0.33), 100).alpha()
        self.assertTrue(80 < middle < 180, middle)
        self.assertEqual(image.pixelColor(int(width * 0.6), 100).alpha(), 255)
        self.assertEqual(image.pixelColor(width - 1, 199).alpha(), 255)

    def test_the_fade_is_dithered_not_banded(self):
        mask = map_art.fade_mask(600, 32, 1)
        column = int(600 * 0.3)
        values = {mask.pixelColor(column, y).alpha() for y in range(32)}
        self.assertGreater(len(values), 1, "neighbouring rows differ by the dither")
        self.assertLessEqual(max(values) - min(values), 2)

    def test_pictures_are_made_off_the_ui_thread_and_kept(self):
        store = map_art.Store()
        made = []
        real = map_art.make

        def spy(*args):
            from PySide6.QtCore import QThread
            from PySide6.QtWidgets import QApplication
            made.append(QThread.currentThread() is QApplication.instance().thread())
            return real(*args)

        with patch.object(map_art, "make", spy):
            self.assertIsNone(store.get("card", "ragnarok", 300, 167, 1.0), "not ready on the first ask")
            store.wait()
            image = store.get("card", "ragnarok", 300, 167, 1.0)
        self.assertIsNotNone(image)
        self.assertEqual(made, [False], "decoded once, on a worker")

    def test_no_picture_decodes_during_a_page_fade(self):
        # 16 Dec: twelve decodes starting in the first frame of the first fade into Worlds took it from 10 ms to
        # 20-22 ms. Pictures asked for while a page changes or fades start once the fade is over.
        from PySide6.QtCore import QObject, Signal

        class Fade(QObject):
            ended = Signal()
            running = False

        store, fade = map_art.Store(), Fade()
        store.hold_during(fade)
        started = []
        store.pool.start = lambda job: started.append(job.request_key)
        store.pause()
        store.get("card", "ragnarok", 300, 167, 1.0)
        store.unpause()
        self.assertEqual(len(started), 1, "a page change that never fades lets it start at once")
        fade.running = True
        store.get("card", "theisland", 300, 167, 1.0)
        store.get("card", "theisland", 300, 167, 1.0)
        self.assertEqual(len(started), 1, "held while the fade runs, and asked for once")
        fade.running = False
        fade.ended.emit()
        self.assertEqual([key[1] for key in started], ["ragnarok", "theisland"])

    def test_a_card_band_shows_the_map_after_the_flat_colour(self):
        from sharever_connect.views.common import map_badge
        badge = map_badge("TheIsland", 44, world="w1")
        badge.band = True
        badge.radius = 16
        badge.setFixedSize(360, 116)
        first = badge.grab().toImage()
        self.assertEqual(first.pixelColor(180, 20).name(), QColor(map_art.PLACEHOLDER).name())
        map_art.store().wait()
        badge.show()
        self.pump(2)
        later = badge.grab().toImage()
        self.assertNotEqual(later.pixelColor(180, 20).name(), QColor(map_art.PLACEHOLDER).name())
        badge.hide()

    def test_a_picture_on_screen_stays_when_the_store_drops_it(self):
        # 24 Dec: the store keeps 160 pictures and drops the oldest, also one that is shown. The next repaint of a
        # world card, a world's page or New world's preview was an empty band, and the picture faded in again.
        import time
        from sharever_connect.map_tiles import GameTile
        from sharever_connect.views.common import map_badge
        from sharever_connect.views.create_world import MapThumb
        from sharever_connect.views.world_page import BannerCard

        def settle(widget):
            widget.show()
            widget.grab()
            map_art.store().wait()
            end = time.perf_counter() + 0.4   # it fades in
            while time.perf_counter() < end:
                self.pump(1)

        def band():
            made = map_badge("Ragnarok", 44, world="w1")
            made.band, made.radius = True, 16
            return made

        def preview():
            made = MapThumb(300, 180)
            made.set_map("The Island")
            return made

        def banner():
            made = BannerCard()
            made.set_map("The Center")
            return made

        for make in (band, preview, banner, GameTile):
            with self.subTest(make.__name__):
                widget = make()
                if make is not GameTile:
                    widget.resize(300, 180)
                settle(widget)
                shown = widget.grab().toImage()
                map_art.store().images.clear()
                self.assertEqual(widget.grab().toImage(), shown, "repainted with its picture")
                self.assertEqual(map_art.store().pending, set(), "nothing is read from the disk for it again")
                twin = make()   # another one of the same: it asks for the picture, the first one doesn't fade again
                twin.resize(widget.size())
                twin.grab()
                map_art.store().wait()
                self.assertEqual(widget.grab().toImage(), shown, "no second fade")
                twin.hide()
                widget.hide()


if __name__ == "__main__":
    unittest.main()
