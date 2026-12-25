"""Settings › My game: ARK's own options for the player on this PC, as tiles that save at a press."""

import os
import stat
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea

from sharever_connect import ark_own_game as own, map_art
from sharever_connect.ark_join import ClientState
from sharever_connect.game_discovery import ASE_CLIENT, Installation
from sharever_connect.views import my_game
from sharever_connect.views.my_game_pictures import PICTURES
from tests.test_ark_own_game import ORIGINAL


class Preparation(QObject):
    changed = Signal()

    def __init__(self, *games):
        super().__init__()
        self.inventory = SimpleNamespace(installations=games)
        self.asked = []
        self.choose_installation = self.asked.append


class MyGameTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.game = Installation("ARK", self.folder / "ARK", self.folder / "x.exe", "client", ASE_CLIENT)
        self.ini = own.settings_path(self.game)
        self.ini.parent.mkdir(parents=True)
        self.ini.write_bytes(ORIGINAL.encode())
        self.client = ClientState.CLOSED
        self.enterContext(mock.patch.object(my_game, "ark_client_state", lambda: self.client))
        for work in (own.save, own.put_back):
            self.enterContext(mock.patch.dict(work.__kwdefaults__, client_state=lambda: self.client))
        self.prep = Preparation(self.game)
        self.page = my_game.MyGame(SimpleNamespace(preparation=self.prep, hosting=SimpleNamespace(
            state_dir=self.folder / "state")))
        self.area = QScrollArea()
        self.addCleanup(self.area.deleteLater)
        self.area.setWidgetResizable(True)
        self.area.setWidget(self.page)
        self.area.resize(1000, 900)

    def shown(self):
        self.area.show()
        self.until(lambda: self.page.values is not None or self.page.reason is not None)

    def until(self, done, seconds=8):
        end = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), end, "it took too long")
            self.app.processEvents()
            time.sleep(0.005)

    def tile(self, name):
        return next(tile for tile in self.page.tiles if tile.row.label == name)

    def press(self, name):
        tile = self.tile(name)
        QTest.mouseClick(tile, Qt.MouseButton.LeftButton, pos=tile.rect().center())

    def settled(self):
        self.until(lambda: not self.page.saving and not self.page.waiting)

    def lines(self):
        return self.ini.read_text().splitlines()

    def test_every_option_has_one_tile_and_a_picture(self):
        rows = [tile.row for tile in self.page.tiles if tile.row is not my_game.SMOOTH]
        self.assertEqual(sorted(key for row in rows for key in row.keys), sorted(own.BY_KEY))
        self.assertEqual(set(my_game.SMOOTH.keys), set(own.SMOOTH))
        self.assertEqual(my_game.SMOOTH.write(True), own.SMOOTH)
        self.assertEqual(my_game.SMOOTH.write(False), {key: own.BY_KEY[key].usual for key in own.SMOOTH})
        self.assertEqual(len({row.icon for row in rows}), len(rows))
        self.assertFalse([tile.row.label for tile in self.page.tiles if tile.row.id not in PICTURES
                          and tile.picture.pixmap().isNull()])
        art = map_art.ROOT / "cards"
        self.assertFalse([key for _, key, *_ in PICTURES.values() if not (art / f"map-{key}@1x.jpg").is_file()])

    def test_the_file_is_shown_and_a_press_is_saved(self):
        self.shown()
        self.assertIsNone(self.page.reason)
        self.assertTrue(self.page.note.isHidden())
        self.assertFalse(self.tile("Respawn without skins").toggle.isChecked())
        self.assertTrue(self.tile("Crosshair").toggle.isChecked())
        self.assertFalse(self.page.back.isVisible())
        self.press("Respawn without skins")
        self.assertTrue(self.tile("Respawn without skins").toggle.isChecked())
        self.settled()
        self.assertIn("DisableDefaultCharacterItems=True", self.lines())
        self.assertTrue(self.page.back.isVisible())

    def test_smooth_play_takes_its_six_and_gives_back_what_they_were(self):
        self.ini.write_bytes(ORIGINAL.replace("Scale=0.65", "Scale=0.3").encode())
        self.shown()
        self.press("Smooth play")
        self.assertTrue(all(tile.toggle.isChecked() for tile in self.page.tiles[:7]))
        self.settled()
        self.assertEqual({key: own.read(self.game)[key] for key in own.SMOOTH}, own.SMOOTH)
        self.press("Walk without sway")
        self.assertFalse(self.tile("Smooth play").toggle.isChecked())   # not all six any more
        self.press("Walk without sway")
        self.press("Smooth play")
        self.settled()
        self.assertEqual(own.read(self.game)["CameraShakeScale"], 0.3)
        self.assertFalse(any(tile.toggle.isChecked() for tile in self.page.tiles[:7]))

    def test_quick_presses_are_one_save(self):
        self.shown()
        with mock.patch.object(own, "save", wraps=own.save) as save:
            for name in ("Blood", "Menu music", "Motion blur"):
                self.press(name)
            self.settled()
            self.assertEqual(save.call_count, 1)
        self.assertLessEqual({"bNoBloodEffects=True", "DisableMenuMusic=True", "bMotionBlur=True"}, set(self.lines()))

    def test_back_to_my_old_settings_and_undo(self):
        self.shown()
        self.press("Blood")
        self.press("Smooth play")
        self.settled()
        smooth = own.read(self.game)
        self.page.back.click()
        self.until(lambda: self.page.back.text() == my_game.UNDO)
        self.until(lambda: self.tile("Blood").toggle.isChecked())
        self.assertEqual(own.read(self.game)["CameraShakeScale"], 0.65)
        self.page.back.click()
        self.settled()
        self.assertEqual(own.read(self.game), smooth)
        self.assertEqual(self.page.back.text(), my_game.BACK)

    def test_while_ark_runs_nothing_can_be_pressed_and_it_looks_again(self):
        self.client = ClientState.OPEN
        with mock.patch.object(my_game, "LOOK_AGAIN_MS", 50):
            self.page.looker.setInterval(50)
            self.shown()
            self.assertEqual(self.page.says.title.text(), "Close ARK first")
            self.assertTrue(self.page.act.isHidden())
            self.press("Blood")
            self.assertTrue(self.tile("Blood").toggle.isChecked())
            self.client = ClientState.CLOSED
            self.until(lambda: self.page.reason is None)
        self.assertTrue(self.page.note.isHidden())
        self.press("Blood")
        self.settled()
        self.assertIn("bNoBloodEffects=True", self.lines())

    def test_ark_opened_meanwhile_the_press_goes_back(self):
        self.shown()
        self.client = ClientState.OPEN
        self.press("Blood")
        self.until(lambda: self.page.reason is own.Saved.ARK_OPEN)
        self.until(lambda: self.tile("Blood").toggle.isChecked())
        self.assertEqual(self.ini.read_bytes(), ORIGINAL.encode())

    def test_a_locked_file_is_unlocked_in_one_press(self):
        self.shown()
        os.chmod(self.ini, stat.S_IREAD)
        allowed = os.access

        def access(path, mode):   # root may write anything: ask the file's own mark, as Windows does
            return allowed(path, mode) and not (mode & os.W_OK and not Path(path).stat().st_mode & stat.S_IWRITE)
        with mock.patch.object(own.os, "access", access):
            self.press("Blood")
            self.until(lambda: self.page.reason is own.Saved.READ_ONLY)
            self.assertFalse(self.tile("Blood").toggle.isChecked())   # it waits for the button
            self.assertEqual(self.page.act.text(), "Unlock it")
            self.page.act.click()
            self.settled()
        self.assertIsNone(self.page.reason)
        self.assertIn("bNoBloodEffects=True", self.lines())

    def test_no_file_yet_and_no_game(self):
        self.ini.unlink()
        self.shown()
        self.assertEqual(self.page.says.title.text(), "Start ARK once")
        self.prep.inventory = SimpleNamespace(installations=())
        self.prep.changed.emit()
        self.until(lambda: self.page.reason == my_game.NO_GAME)
        self.page.act.click()
        self.assertEqual(len(self.prep.asked), 1)

    def test_every_answer_has_its_words(self):
        fine = {own.Saved.DONE, own.Saved.SAME}
        self.assertEqual(set(my_game.REASONS), set(own.Saved) - fine | {my_game.NO_GAME})


if __name__ == "__main__":
    unittest.main()
