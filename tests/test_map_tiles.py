"""v8 map art in the playground: the Games tile and the Create-world map picker."""

import unittest

from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from sharever_connect import map_art
from sharever_connect.components import COLORS, apply_theme
from sharever_connect.map_tiles import CHECK, GAME_SIZE, PICKER_PICTURE, GameTile, MapTile, map_names
from sharever_connect.playground import Playground


class MapTileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)
        if not map_art.readable():
            raise unittest.SkipTest("no JPEG reader")

    def settle(self, widget):
        widget.show()
        widget.grab()
        map_art.store().wait()
        import time
        ended = time.perf_counter() + 0.5   # the picture fades in over 160 ms
        while time.perf_counter() < ended:
            self.app.processEvents()
        widget.update()
        return widget.grab().toImage()

    def test_the_game_tile_shows_its_picture(self):
        tile = GameTile()
        self.assertEqual((tile.width(), tile.height()), GAME_SIZE)
        image = self.settle(tile)
        self.assertNotEqual(image.pixelColor(98, 30), QColor(map_art.PLACEHOLDER), "the picture, not the placeholder")
        tile.hide()

    def test_a_picture_on_screen_stays_when_another_size_of_it_arrives(self):
        """New world's preview went empty and faded in again whenever a card's bigger picture of its map was made."""
        tile = GameTile()
        self.addCleanup(tile.deleteLater)
        shown = self.settle(tile)
        self.assertEqual(tile.picture.level, 1.0)
        for size in ((391, 247), (tile.width(), tile.height())):   # another size, then its own once more
            map_art.store().images.pop(("game", "ark", *size, round(tile.devicePixelRatioF(), 3)), None)
            self.assertIsNone(map_art.store().get("game", "ark", *size, tile.devicePixelRatioF()))
            map_art.store().wait()
            self.assertEqual(tile.picture.level, 1.0, size)
            self.assertEqual(tile.grab().toImage(), shown, size)
        tile.hide()

    def test_a_gone_tile_is_neither_kept_nor_woken_by_new_pictures(self):
        # A tile's picture used to connect to the store's ``ready``: every tile ever made stayed alive and woke
        # for every picture, which grew into 60-90 ms stalls (21 Dec).
        import gc
        import weakref
        tile = GameTile(key="ark")
        picture = weakref.ref(tile.picture)
        self.settle(tile)
        tile.hide()
        tile.deleteLater()
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        del tile
        gc.collect()
        self.assertIsNone(picture(), "the store kept a gone tile's picture")
        watching = sum(len(pictures) for pictures in map_art.store().watchers.values())
        fresh = GameTile(key="ark")
        self.assertEqual(sum(len(pictures) for pictures in map_art.store().watchers.values()), watching + 1)
        image = self.settle(fresh)
        self.assertNotEqual(image.pixelColor(98, 30), QColor(map_art.PLACEHOLDER), "a new tile still gets its picture")
        fresh.hide()

    def test_the_chosen_map_has_an_accent_border_and_a_check(self):
        tiles = [MapTile(name) for name in map_names()[:2]]
        tiles[0].setChecked(True)
        image = self.settle(tiles[0])
        accent = QColor(COLORS["accent"])
        edge = image.pixelColor(tiles[0].width() // 2, tiles[0].height() - 1)
        self.assertLess(abs(edge.red() - accent.red()) + abs(edge.green() - accent.green()), 40, edge.name())
        badge = image.pixelColor(tiles[0].width() - 8 - CHECK // 2 - 6, 8 + CHECK // 2)
        self.assertGreater(badge.red(), 150, "the check badge")
        other = self.settle(tiles[1])
        self.assertNotEqual(other.pixelColor(tiles[1].width() // 2, 0), accent)
        self.assertEqual(PICKER_PICTURE, round(148 * 2143 / 3840))   # the whole picture, its own shape (the starting width)
        self.assertEqual(tiles[0].chip, "Base game" if tiles[0].map_name == "The Island" else tiles[0].chip)
        for tile in tiles:
            tile.hide()

    def test_every_map_has_its_chip(self):
        from sharever_connect.map_tiles import map_kind
        self.assertEqual(map_kind("The Island"), "base")
        self.assertEqual(map_kind("Ragnarok"), "free")
        self.assertEqual(map_kind("Genesis: Part 2"), "paid")
        self.assertEqual(MapTile("Scorched Earth").chip, "Paid expansion")
        self.assertEqual(MapTile("Fjordur").accessibleName(), "Fjordur, Free map")

    def test_the_playground_has_both(self):
        page = Playground()
        self.assertIn("Games", page.sections)
        self.assertIn("Map picker", page.sections)
        self.assertEqual(len(page.map_tiles), len(map_names()))
        page.map_tiles[1].click()
        self.assertEqual([t.isChecked() for t in page.map_tiles].count(True), 1)


if __name__ == "__main__":
    unittest.main()
