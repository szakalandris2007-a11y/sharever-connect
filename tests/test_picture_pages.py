"""25 Dec (the owner): Friends, Recently deleted, Support and the bell in pictures. What must hold behind them: a deleted
world of the account shows and can come back, a notification keeps the picture it came with, tiles stay even."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from sharever_connect.ark_worlds import World
from sharever_connect.views.common import WORLDS
from sharever_connect.views.deleted_tiles import DeletedPicture
from sharever_connect.views.note_pictures import NotePicture, picture_for
from sharever_connect.views.picture_tiles import DaysRing, EvenTiles
from sharever_connect.window import MainWindow
from tests import test_ui

KEPT = {"worldId": "dddddddd-dddd-dddd-dddd-dddddddddddd", "name": "Crew Fjordur", "map": "Fjordur",
        "restorableUntil": "2999-01-01T10:00:00Z"}


class RecentlyDeletedTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def shown(self, found=(), rows=(), busy=False):
        window = self.make(test_ui.IDLE)
        view = window.views[WORLDS]
        view.trash = SimpleNamespace(rows=lambda: tuple(rows), live=bool(rows), read=lambda now=False: False)
        self.hosting.purge_deleted = MagicMock()
        view.show_deleted(list(found), busy)
        return view

    def words(self, view):
        return [w.text() for w in view.deleted_card.tiles.findChildren(QLabel)]

    def test_a_world_the_account_still_keeps_shows_with_its_days(self):
        """Before 25 Dec this list raised a TypeError (two functions named key_of) and never showed."""
        view = self.shown(rows=(KEPT,))
        self.assertFalse(view.deleted_card.isHidden())
        self.assertIn("Crew Fjordur", self.words(view))
        self.assertEqual(len(view.deleted_card.tiles.findChildren(DaysRing)), 1)
        self.assertEqual(view.deleted_card.title.text(), "Recently deleted · 1")
        view.bring_back_account = MagicMock()
        next(b for b in view.deleted_card.findChildren(QPushButton) if b.text() == "Bring back").click()
        self.assertEqual(view.bring_back_account.call_args.args, (KEPT, None))

    def test_the_same_world_deleted_here_too_is_one_tile(self):
        here = World("d" * 32, "Fjordur", "Crew Fjordur", "x")
        other = World("e" * 32, "Ragnarok", "Old one", "x")
        view = self.shown(((here, "2026-12-24T10:00:00Z", 3), (other, "2026-12-24T10:00:00Z", None)), (KEPT,))
        self.assertEqual(view.deleted_card.title.text(), "Recently deleted · 2")
        self.assertEqual(self.words(view).count("Crew Fjordur"), 1)
        self.assertEqual([p.words for p in view.deleted_card.tiles.findChildren(DeletedPicture)], ["", "No saves"])

    def test_while_a_world_runs_the_buttons_say_why_they_wait(self):
        view = self.shown(((World("e" * 32, "Ragnarok", "Old one", "x"), "2026-12-24T10:00:00Z", 1),), busy=True)
        for press in view.deleted_card.tiles.findChildren(QPushButton):
            self.assertFalse(press.isEnabled())
            self.assertIn("Stop the running world first", press.toolTip())


class NotePictureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self, running=None):
        worlds = [{"name": "Island", "mapId": "TheIsland"}, {"name": "Island Crew", "mapId": "Ragnarok"}]
        view = SimpleNamespace(web=SimpleNamespace(worlds=worlds), rows_by_key=dict)
        return SimpleNamespace(views={WORLDS: view}, ctx=SimpleNamespace(view=SimpleNamespace(world_map=lambda: running)))

    def test_a_world_named_in_it_lends_its_map_the_longest_name_first(self):
        self.assertEqual(picture_for(self.window(), "Island Crew is ready"), ("map", "Ragnarok"))
        self.assertEqual(picture_for(self.window(), "Saved", "Island"), ("map", "The Island"))
        self.assertIsNone(picture_for(self.window(), "Link copied"))

    def test_this_pcs_own_world_is_known_without_its_name(self):
        window = self.window("Fjordur")
        self.assertEqual(picture_for(window, "Your world is ready", "", "ready"), ("map", "Fjordur"))
        self.assertIsNone(picture_for(window, "Name copied"), "only what is about the world")
        self.assertIsNone(picture_for(SimpleNamespace(), "Your world is ready", "", "ready"), "before the pages are there")

    def test_the_picture_stays_when_the_notice_is_resolved(self):
        notes = []
        fake = SimpleNamespace(notes=notes, update_bell=lambda: None, notes_panel=None)
        MainWindow.remember_note(fake, "Carl wants to be your friend", "carl", kind="crashed", picture=("face", "C", "#8E2A35"))
        MainWindow.resolve_notes(fake, "crashed")
        self.assertEqual(notes[0][6:], (True, ("face", "C", "#8E2A35")))

    def test_every_kind_of_picture_draws(self):
        for picture in (None, ("map", "Ragnarok"), ("face", "C", "#8E2A35")):
            for tone in ("info", "success", "warning", "error"):
                for kind in ("", "network_ok"):
                    mark = NotePicture(picture, tone, kind)
                    self.addCleanup(mark.deleteLater)
                    self.assertFalse(mark.grab().isNull())


class FriendLineTests(unittest.TestCase):
    def test_a_line_only_when_it_says_more_than_the_dot(self):
        from sharever_connect.social import Person, Presence
        from sharever_connect.views.friends import tells
        for said, presence in ((True, None), (False, Presence()), (False, Presence(online=True)),
                               (True, Presence(known=False)), (True, Presence(online=True, activity="playing")),
                               (True, Presence(online=True, activity="connected", world_name="Island Crew"))):
            self.assertEqual(tells(Person("a", "Alex", presence=presence)), said, presence)


class EvenTilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_as_many_equal_columns_as_there_is_room_for(self):
        tiles = [QWidget() for _ in range(5)]
        for tile in tiles:
            tile.setFixedHeight(40)
        holder = EvenTiles(tiles, least=200, most=3, gap=10)
        self.addCleanup(holder.deleteLater)
        for width, columns in ((640, 3), (430, 2), (300, 1), (1400, 3)):
            boxes, tall = holder.lines.boxes(holder.rect().adjusted(0, 0, width - holder.width(), 0))
            self.assertEqual(len({box.x() for _item, box in boxes}), columns, width)
            self.assertLessEqual(max(b.width() for _i, b in boxes) - min(b.width() for _i, b in boxes), 1)
            self.assertLessEqual(max(b.right() for _i, b in boxes), width - 1)
            self.assertEqual(tall, -(-5 // columns) * 50 - 10)


class OwnSceneTests(unittest.TestCase):
    """25 Dec (the owner): no reused map pictures on buttons. A place shows its own picture, or its sign until it is drawn."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_its_own_picture_once_the_file_is_there_else_its_sign(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from PySide6.QtGui import QColor, QImage

        from sharever_connect import map_art
        from sharever_connect.views.picture_tiles import PictureChoice, ScenePicture
        with tempfile.TemporaryDirectory() as folder, patch.object(map_art, "ROOT", Path(folder) / "maps"):
            missing = PictureChoice("Start a crew", "Plus", "test-scene", lambda: None)
            self.addCleanup(missing.deleteLater)
            self.assertIsNone(missing.art)
            self.assertFalse(missing.grab().isNull())
            (Path(folder) / "scenes").mkdir()
            green = QImage(48, 18, QImage.Format.Format_RGB32)
            green.fill(QColor("#00FF00"))
            self.assertTrue(green.save(str(Path(folder) / "scenes" / "test-scene.jpg")))
            for made in (PictureChoice("Start a crew", "Plus", "test-scene", lambda: None),
                         ScenePicture("test-scene", "Bell")):
                self.addCleanup(made.deleteLater)
                made.resize(300, 120)
                made.grab()   # asks for it
                map_art.store().wait()
                art = getattr(made, "art", None) or made.picture
                self.assertIsNotNone(art.get(300, made.height()))

    def test_every_place_has_its_own_picture(self):
        from sharever_connect import map_art
        from sharever_connect.views import tour
        keys = [step.scene for step in tour.STEPS] + ["support-patreon", "support-coffee", "crew-start", "crew-join",
                                                      "crew-none", "notes-quiet"]
        self.assertEqual([key for key in keys if map_art.path("scene", key, 1) is None], [])
        self.assertEqual(len(set(keys)), len(keys))


if __name__ == "__main__":
    unittest.main()
