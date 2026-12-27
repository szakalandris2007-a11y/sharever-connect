"""A list's own picture: drawn anew without the photo's notes, sent, shown everywhere, taken away with Undo."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QColorSpace, QImage, QPixmap

from sharever_connect import list_pictures as lp
from sharever_connect.mods_api import ModsApi, ModsError
from sharever_connect.views import mods_admin, mods_art, mods_list
from sharever_connect.views.mod_picker import ListChoice, ListChoiceRow
from sharever_connect.views.mods_community import CommunityCard
from tests import test_mods_page as page_tests
from tests.fake_mods_server import FakeModsServer


def NOW(_owner, _key, work, done, failed=None):   # noqa: N802
    done(work())


def noisy(width, height):
    """The hardest picture to make small: every point another colour."""
    return QImage(os.urandom(width * height * 4), width, height, QImage.Format.Format_RGB32).copy()


def markers(data):
    """The parts of a JPEG up to its picture data."""
    found, at = [], 2
    while data[at] == 0xFF and data[at + 1] != 0xDA:
        found.append(data[at + 1])
        at += 2 + int.from_bytes(data[at + 2:at + 4], "big")
    return found


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)


class Prepare(Folder):
    def path(self, image, name="a.png", **texts):
        for key, words in texts.items():
            image.setText(key, words)
        path = self.folder / name
        self.assertTrue(image.save(str(path)))
        return str(path)

    def test_the_middle_square_at_512_without_anything_else(self):
        image = QImage(1200, 600, QImage.Format.Format_RGB32)
        image.fill(QColor("#0000FF"))
        for x in range(300, 900):
            for y in range(0, 600, 1):
                image.setPixel(x, y, 0xFFFF0000)
        data = lp.prepare(self.path(image, Comment="where I live"))
        made = QImage.fromData(data)
        self.assertEqual((made.width(), made.height()), (512, 512))
        for x, y in ((6, 6), (505, 505), (256, 256)):
            self.assertGreater(QColor(made.pixel(x, y)).red(), 240, "only the middle")
        self.assertNotIn(b"where I live", data)
        self.assertTrue(set(markers(data)) <= {0xE0, 0xDB, 0xC0, 0xC2, 0xC4, 0xDD}, [hex(m) for m in markers(data)])

    def test_the_busiest_picture_still_fits(self):
        self.assertLessEqual(len(lp.prepare(self.path(noisy(900, 900)))), lp.PICTURE_BYTES)

    def test_a_small_and_a_see_through_picture(self):
        image = QImage(20, 40, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        made = QImage.fromData(lp.prepare(self.path(image)))
        self.assertEqual((made.width(), QColor(made.pixel(9, 9)).lightness() < 40), (512, True))

    def test_a_picture_with_a_colour_profile(self):
        """26 Dec, the owner's own picture: Paint, phones and most editors write one into the file, and it failed with
        "Something went wrong on Sharever"."""
        spaces, formats = QColorSpace.NamedColorSpace, QImage.Format
        for space in (spaces.SRgb, spaces.DisplayP3, spaces.AdobeRgb, spaces.ProPhotoRgb):
            for kind in (formats.Format_RGBA8888, formats.Format_RGB32, formats.Format_RGBA64):
                for name in ("a.png", "a.jpg"):
                    with self.subTest(space=space.name, kind=kind.name, name=name):
                        image = QImage(377, 367, kind)
                        image.fill(QColor("#FF7F27"))
                        image.setColorSpace(QColorSpace(space))
                        path = self.path(image, name)
                        self.assertTrue(QImage(path).colorSpace().isValid(), "the file has it")
                        data = lp.prepare(path)
                        made = QImage.fromData(data)
                        self.assertEqual((made.width(), made.height()), (512, 512))
                        colour = QColor(made.pixel(256, 256))
                        self.assertTrue(colour.red() > 240 and 90 < colour.green() < 170 and colour.blue() < 80,
                                        colour.name())
                        self.assertTrue(set(markers(data)) <= {0xE0, 0xDB, 0xC0, 0xC2, 0xC4, 0xDD}, "it doesn't go along")

    def test_a_fault_of_connects_own_never_blames_sharever(self):
        image = noisy(40, 40)
        with mock.patch.object(lp, "square", side_effect=AttributeError("width")), \
                self.assertLogs("sharever.own_pictures", "WARNING"), self.assertRaises(ValueError) as caught:
            lp.prepare(self.path(image))
        self.assertEqual(str(caught.exception), lp.CANNOT_READ)

    def test_what_is_no_picture_is_refused_in_words(self):
        path = self.folder / "a.jpg"
        path.write_bytes(b"not a picture")
        for wrong in (str(path), str(self.folder / "none.png")):
            with self.assertRaises(ValueError) as caught:
                lp.prepare(wrong)
            self.assertEqual(str(caught.exception), lp.CANNOT_READ)

    def test_no_temporary_file_stays(self):
        with mock.patch.object(tempfile, "tempdir", str(self.folder)):
            os.mkdir(self.folder / "x")
            lp.encode(lp.square(noisy(600, 600)))
            self.assertEqual(os.listdir(self.folder), ["x"])


class Reading(unittest.TestCase):
    def test_only_bytes_that_match_their_sha_are_taken(self):
        import base64
        data = lp.encode(lp.square(noisy(100, 100)))
        entry = {"sha": hashlib.sha256(data).hexdigest(), "jpeg": base64.b64encode(data).decode()}
        self.assertEqual(lp.read_picture(entry), (entry["sha"], data))
        for wrong in ({**entry, "sha": "0" * 64}, {**entry, "jpeg": "%%"}, {**entry, "jpeg": 5}, {**entry, "sha": None}):
            self.assertIsNone(lp.read_picture(wrong))

    def test_a_list_says_whether_the_server_takes_pictures(self):
        server = FakeModsServer()
        api = ModsApi(server.post)
        self.assertFalse(api.save(name="A", mods=(page_tests.S_PLUS,)).takes_picture)
        server.pictures_live = True
        made = api.save(name="B", mods=(page_tests.S_PLUS,))
        self.assertEqual((made.takes_picture, made.picture), (True, None))


class OnThePages(page_tests.Base):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.server.pictures_live = True
        self.ctx.toast = lambda title, body="", tone="", action=None: self.toasts.append((title, body, tone, action))
        self.store = lp.ListPictures(self.folder / "cache")
        self.store.soon.setInterval(0)
        for target in (mock.patch.object(lp, "read_later", NOW),
                       mock.patch.object(lp, "shared", lambda root=None: self.store)):
            target.start()
            self.addCleanup(target.stop)
        self.file = str(self.folder / "mine.png")
        noisy(700, 500).save(self.file)

    def settle(self):
        self.store.ask()

    def open_mine(self):
        made = self.api.save(name="My pack", mods=(page_tests.S_PLUS,))
        self.view.model.reload(("mine",))
        self.view.open_list(made)
        return made, self.view.screen

    def pick(self, screen):
        with mock.patch.object(lp, "choose", lambda _parent: self.file):
            screen.choose_picture()

    def test_choose_shows_everywhere_and_undo_takes_it_back(self):
        made, screen = self.open_mine()
        self.assertIn(mods_list.CHOOSE_PICTURE, screen.tool_buttons)
        self.assertNotIn(mods_list.REMOVE_PICTURE, screen.tool_buttons)
        self.pick(screen)
        self.assertTrue(screen.full.picture)
        self.assertIsNotNone(screen.picture.source, "at once, without asking for it")
        self.assertIn(mods_list.CHANGE_PICTURE, screen.tool_buttons)
        self.assertEqual(self.api.get(made.id).revision, 1, "followers' worlds see no change")
        self.view.close_list()
        self.view.show_tab("mine")
        card = next(card for card in self.view.cards["mine"] if card.item.id == made.id)
        self.assertIsNotNone(card.picture.source)
        self.view.open_list(card.item)
        self.view.screen.remove_picture()
        self.assertIsNone(self.view.screen.picture.source)
        self.assertNotIn(made.id, self.server.picture_bytes)
        undo = self.toasts[-1][3]
        self.assertEqual(undo[0], "Undo")
        undo[1]()
        self.assertIn(made.id, self.server.picture_bytes)
        self.assertIsNotNone(self.view.screen.picture.source)

    def test_without_the_server_part_nothing_is_offered(self):
        self.server.pictures_live = False
        _made, screen = self.open_mine()
        self.assertFalse({mods_list.CHOOSE_PICTURE, mods_list.CHANGE_PICTURE} & set(screen.tool_buttons))
        self.assertEqual(screen.picture.words, "")
        self.assertTrue(screen.picture.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

    def test_unsaved_changes_stay_when_the_picture_changes(self):
        _made, screen = self.open_mine()
        screen.draft = []
        self.pick(screen)
        self.assertEqual((list(screen.draft), bool(screen.full.picture)), ([], True))

    def test_a_refused_picture_and_a_file_that_is_none(self):
        made, screen = self.open_mine()
        self.server.picture_blocked.add(made.id)
        self.pick(screen)
        self.assertEqual(self.toasts[-1][:2], ("The picture wasn’t changed", mods_list.NO_PICTURE))
        self.file = str(self.folder / "no.png")
        self.pick(screen)
        self.assertEqual(self.toasts[-1][1], lp.CANNOT_READ)
        self.assertIsNone(screen.full.picture)

    def others(self, count):
        """Public lists of another player, each with a picture."""
        self.server.user, found = "friend", []
        for number in range(count):
            made = self.api.save(name=f"Pack {number}", mods=(page_tests.S_PLUS,))
            self.server.lists[made.id]["visibility"] = "public"
            self.server.picture_bytes[made.id] = lp.encode(lp.square(noisy(64, 64)))
            found.append(made.id)
        self.server.user = "me"
        return [self.api.get(list_id) for list_id in found]

    def test_community_reads_six_at_a_time_and_keeps_them_on_disk(self):
        lists = self.others(8)
        panel = mock.MagicMock()
        panel.model.api, panel.model.busy = self.api, set()
        asked = []
        real = self.api.list_pictures
        with mock.patch.object(type(self.api), "list_pictures",
                               lambda _api, ids, code=None: asked.append(len(ids)) or real(ids, code)):
            cards = [CommunityCard(item, panel) for item in lists]
            self.settle()
            self.settle()
            self.assertEqual(asked, [6, 2])
            self.assertTrue(all(card.picture.source is not None for card in cards))
            fresh = lp.ListPictures(self.folder / "cache")
            tile = mods_art.RedTile("Puzzle")
            fresh.want(tile, self.api, lists[0])
            fresh.ask()
            self.assertIsNotNone(tile.source)
            self.assertEqual(asked, [6, 2], "from the disk")

    def test_a_failed_read_leaves_the_red_picture_and_is_tried_again(self):
        item = self.others(1)[0]
        tile = mods_art.RedTile("Puzzle")
        with mock.patch.object(type(self.api), "list_pictures", side_effect=ModsError("network")):
            self.store.want(tile, self.api, item)
            self.settle()
        self.assertIsNone(tile.source)
        self.assertTrue(self.store.again.isActive())
        self.store.try_again()
        self.assertIsNotNone(tile.source)

    def test_a_picture_that_comes_late_never_lands_on_another_list(self):
        one, two = self.others(2)
        tile = mods_art.RedTile("Puzzle")
        self.store.want(tile, self.api, one)
        self.store.want(tile, self.api, two)
        self.settle()
        self.assertEqual(tile.wanted, two.picture)
        self.assertEqual(tile.source.cacheKey(), self.store.kept[two.picture].cacheKey())

    def test_new_world_shows_it_too(self):
        item = self.others(1)[0]
        row = ListChoiceRow(ListChoice(item.id, item.name, item.kind, 1, None, False, picture=item.picture), self.api)
        self.settle()
        self.assertIsNotNone(row.picture.source)

    def test_the_admin_sees_it_and_can_take_it_away(self):
        item = self.others(1)[0]
        self.server.admin = True
        self.server.lists[item.id]["hidden"] = {"reason": "rules", "at": "2026-12-25T10:00:00Z", "reviewAsked": False}
        case = self.api.admin_reported().cases[0]
        dialog = mock.MagicMock()
        dialog.api, dialog.busy = self.api, set()
        card = mods_admin.CaseCard(case, dialog)
        self.settle()
        self.assertIsNotNone(card.picture.source)
        card.buttons["Remove picture"].click()
        dialog.remove_picture.assert_called_once_with(case)
        self.api.admin_action(item.id, "remove_picture")
        self.assertNotIn(item.id, self.server.picture_bytes)

    def test_the_cache_folder_stays_small(self):
        with mock.patch.object(lp, "CACHE_BYTES", 250):
            self.store.folder.mkdir()
            for number in range(5):
                (self.store.folder / f"{number:064x}.jpg").write_bytes(b"x" * 100)
            (self.store.folder / "left.tmp").write_bytes(b"x")
            self.store.trim()
        self.assertEqual(len(list(self.store.folder.iterdir())), 2)

    def test_your_picture_says_what_a_press_does(self):
        _made, screen = self.open_mine()
        plain = screen.picture.grab().toImage()
        screen.picture.offer("")
        self.assertNotEqual(plain, screen.picture.grab().toImage(), "Add picture stands on it")
        screen.picture.set_picture(QPixmap(8, 8))


if __name__ == "__main__":
    unittest.main()
