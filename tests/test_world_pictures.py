"""Round 2, step 9: the world picture picker. Each world can wear one of five emblems, chosen on this PC and
kept in its preferences; the default is the rex."""
import json

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from sharever_connect import local
from sharever_connect.components import Emblem
from sharever_connect.local import PreferencesStore, valid_preference
from sharever_connect.views.common import HOME, WORLDS
from sharever_connect.views.picture_picker import FOOTNOTE, PicturePicker, open_picker
from sharever_connect.world_pictures import DEFAULT, PICTURES, picture_key
from tests import test_ui

WEB_ID = "0b6c2d1e-8f3a-4c5b-9d7e-112233445566"


class PicturePreferenceTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_the_validator_takes_a_dict_of_known_emblems_only(self):
        self.assertTrue(valid_preference("world_pictures", {}))
        self.assertTrue(valid_preference("world_pictures", {"island": "mega", WEB_ID: "para"}))
        self.assertFalse(valid_preference("world_pictures", {"island": "dragon"}))
        self.assertFalse(valid_preference("world_pictures", {"": "rex"}))
        self.assertFalse(valid_preference("world_pictures", {"x" * 201: "rex"}))
        self.assertFalse(valid_preference("world_pictures", {str(i): "rex" for i in range(101)}))
        self.assertFalse(valid_preference("world_pictures", ["island", "mega"]))
        self.assertEqual(local.DEFAULTS["world_pictures"], {})

    def test_one_key_per_world_whatever_form_it_comes_in(self):
        self.assertEqual(picture_key(("web", WEB_ID.upper())), WEB_ID)
        self.assertEqual(picture_key(WEB_ID.replace("-", "")), WEB_ID)
        self.assertEqual(picture_key(("local", "Island")), "island")
        self.assertIsNone(picture_key(None))
        self.assertIsNone(picture_key("  "))


class PickerTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def window_on(self, view=WORLDS):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(view)
        window.page_enter.tween.finish()
        for _ in range(6):
            self.app.processEvents()
        return window

    def test_default_is_the_rex_when_unset(self):
        window = self.window_on()
        self.assertEqual(window.pictures.get("island"), DEFAULT)
        self.assertEqual(DEFAULT, "rex")
        for row in window.views[WORLDS].rows_by_key().values():
            band = row.line.findChild(Emblem)
            self.assertEqual(band.emblem, "rex")

    def test_a_cards_map_picture_is_whole_and_the_same_for_every_world_on_the_map(self):
        from sharever_connect import map_art
        window = self.window_on()
        bands = [row.line.findChild(Emblem) for row in window.views[WORLDS].rows_by_key().values()]
        bands = [band for band in bands if band is not None and band.band]
        self.assertTrue(bands)
        for band in bands:
            with self.subTest(map=band.map_name):
                self.assertGreater(band.width(), 0)
                self.assertEqual(band.height(), map_art.card_height(band.width()), "no crop: the source's shape")
                kind, key, width, height, _ratio = band.band_request()
                self.assertAlmostEqual(height / width, 2143 / 3840, delta=0.01)
                self.assertEqual(key, map_art.card_key(band.map_name))
        same = Emblem("The Island")
        other = Emblem("The Island")
        same.show_world(("local", "island"))
        other.show_world(("web", WEB_ID))
        for emblem in (same, other):
            emblem.band = True
            emblem.resize(316, 176)
        self.assertEqual(same.band_request(), other.band_request(), "only the emblem differs per world")

    def test_the_picker_shows_five_tiles_the_current_ringed_and_a_footnote(self):
        window = self.window_on()
        row = window.views[WORLDS].rows_by_key()[("local", "island")]
        picker = window.views[WORLDS].change_picture(("local", "island"), row.line.findChild(Emblem))
        self.addCleanup(picker.close)
        self.assertIsInstance(picker, PicturePicker)
        self.assertEqual([t.accessibleName() for t in picker.tiles.values()], [title for _, title in PICTURES])
        self.assertEqual([t.picture.size().toTuple() for t in picker.tiles.values()], [(76, 76)] * 5)
        self.assertEqual([t.chosen for t in picker.tiles.values()], [True, False, False, False, False])
        self.assertEqual(picker.footnote.text(), FOOTNOTE)
        self.assertEqual(FOOTNOTE, "For now this picture shows only on this PC.")
        self.assertTrue(picker.windowFlags() & Qt.WindowType.Popup, "Esc and a click outside close it")

    def test_choosing_applies_at_once_everywhere_and_closes(self):
        window = self.window_on()
        row = window.views[WORLDS].rows_by_key()[("local", "island")]
        band = row.line.findChild(Emblem)
        picker = window.views[WORLDS].change_picture(("local", "island"), band)
        picker.tiles["mega"].picked.emit("mega")
        from shiboken6 import isValid
        self.assertTrue(not isValid(picker) or not picker.isVisible(), "a pick closes it")
        self.assertEqual(window.pictures.get("island"), "mega")
        self.assertEqual(band.emblem, "mega", "the Worlds card follows without a rebuild")
        other = window.views[WORLDS].rows_by_key()[("local", "duo")].line.findChild(Emblem)
        self.assertEqual(other.emblem, "rex", "only that world changes")
        window.open_view(HOME)
        window.page_enter.tween.finish()
        window.views[HOME].refresh()
        self.assertEqual(window.views[HOME].hero_map.emblem, "mega", "the Home running bar too")

    def test_escape_closes_without_a_change(self):
        window = self.window_on()
        picker = open_picker(window, ("local", "island"), window.views[WORLDS])
        QApplication.sendEvent(picker, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.app.processEvents()
        from shiboken6 import isValid
        self.assertTrue(not isValid(picker) or not picker.isVisible(), "closed")
        self.assertEqual(window.pictures.get("island"), "rex")

    def test_the_choice_persists_after_a_restart(self):
        window = self.window_on()
        window.pictures.set(("local", "island"), "para")
        stored = json.loads(window.store.path.read_text(encoding="utf-8"))["preferences"]["world_pictures"]
        self.assertEqual(stored, {"island": "para"})
        self.assertEqual(PreferencesStore(window.store.path).load().world_pictures, {"island": "para"})
        reloaded = PreferencesStore(window.store.path).load()
        self.assertEqual(reloaded.world_pictures.get("island"), "para")
        window.pictures.set("island", "rex")
        self.assertEqual(PreferencesStore(window.store.path).load().world_pictures, {}, "the default needs no entry")

    def test_pictures_of_worlds_that_are_gone_are_pruned(self):
        window = self.window_on()
        window.pictures.set("island", "bronto")
        window.pictures.set("gone-world", "raptor")
        window.pictures.set(WEB_ID, "mega")
        self.assertTrue(window.pictures.prune(["island", ("web", WEB_ID)]))
        self.assertEqual(window.ui.world_pictures, {"island": "bronto", WEB_ID: "mega"})
        self.assertFalse(window.pictures.prune(["island", WEB_ID]))

    def test_no_pruning_before_the_sites_list_has_loaded(self):
        window = self.window_on()
        window.pictures.set("gone-world", "raptor")
        view = window.views[WORLDS]
        view.prune_pictures(tuple(window.ctx.hosting.worlds), False)
        self.assertIn("gone-world", window.ui.world_pictures)

    def test_change_picture_is_in_every_worlds_more_menu(self):
        from PySide6.QtWidgets import QPushButton
        window = self.window_on()
        for key, row in window.views[WORLDS].rows_by_key().items():
            more = next(b for b in row.line.findChildren(QPushButton) if b.toolTip() == "More" and getattr(b, "popup_menu", None))
            actions = [a.text() for a in more.popup_menu.actions()]
            self.assertEqual(actions[0], "Change picture…", key)
            opened = []
            view = window.views[WORLDS]
            original = view.change_picture
            view.change_picture = lambda k, b: opened.append((k, b))
            try:
                more.popup_menu.actions()[0].trigger()
            finally:
                view.change_picture = original
            self.assertEqual(len(opened), 1)
            self.assertIs(opened[0][1], row.line.findChild(Emblem), "it opens under that card's picture")

    def test_the_world_page_header_has_an_edit_badge(self):
        window = self.window_on()
        view = window.views[WORLDS]
        view.select(("local", "duo"))
        for _ in range(4):
            self.app.processEvents()
        page = next(v for v in window.views if type(v).__name__ == "WorldPage")
        self.assertTrue(page.edit_picture.isVisibleTo(page))
        self.assertEqual(page.edit_picture.accessibleName(), "Change picture")
        window.pictures.set("duo", "raptor")
        self.assertEqual(page.tile.emblem, "raptor")
        picker = page.change_picture()
        self.addCleanup(picker.close)
        self.assertTrue(picker.tiles["raptor"].chosen)

    def test_search_results_show_the_worlds_picture(self):
        from sharever_connect.overlays import Result as ResultRow, find
        window = self.window_on()
        window.pictures.set("island", "bronto")
        hits = [hit for hit in find(window, "island") if hit[3] == "World"]
        self.assertTrue(hits)
        self.assertEqual(hits[0][0], "world:island")
        row = ResultRow(*hits[0][:5])
        self.assertIsInstance(row.mark, Emblem)
        self.assertEqual(row.mark.emblem, "bronto")


class PickerPlacementTests(test_ui.ScreenTests):
    """The card opens with its left edge on the picture's, 8 px under it, and stays inside the window."""
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def window_at(self, width, height):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.resize(width, height)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(WORLDS)
        window.page_enter.tween.finish()
        for _ in range(6):
            self.app.processEvents()
        return window

    def check(self, window, picker, anchor, where):
        from PySide6.QtCore import QPoint
        self.addCleanup(lambda: picker.close() if __import__("shiboken6").isValid(picker) else None)
        self.app.processEvents()
        picture = anchor.mapTo(window, QPoint(0, 0))
        card = window.mapFromGlobal(picker.pos())
        self.assertEqual(card.x(), picture.x(), f"{where}: left edges line up")
        self.assertEqual(card.y(), picture.y() + anchor.height() + 8, f"{where}: 8 px under the picture")
        self.assertLessEqual(card.x() + picker.width(), window.width(), f"{where}: inside the window")
        self.assertLessEqual(card.y() + picker.height(), window.height(), f"{where}: inside the window")

    def test_from_the_world_page_header(self):
        for width, height in ((1360, 900), (2560, 1440)):
            window = self.window_at(width, height)
            view = window.views[WORLDS]
            view.select(("local", "duo"))
            for _ in range(4):
                self.app.processEvents()
            page = next(v for v in window.views if type(v).__name__ == "WorldPage")
            self.check(window, page.change_picture(), page.tile, f"header at {width}")

    def test_from_a_worlds_card(self):
        for width, height in ((1360, 900), (2560, 1440)):
            window = self.window_at(width, height)
            row = window.views[WORLDS].rows_by_key()[("local", "duo")]
            band = row.line.findChild(Emblem)
            self.assertEqual(band.art_size, 84)
            self.check(window, window.views[WORLDS].change_picture(("local", "duo"), band), band, f"card at {width}")

    def test_it_shifts_left_only_at_the_windows_right_edge(self):
        from PySide6.QtWidgets import QWidget
        window = self.window_at(1360, 900)
        anchor = QWidget(window)
        anchor.setGeometry(1300, 200, 40, 40)
        anchor.show()
        picker = open_picker(window, "island", anchor)
        self.addCleanup(picker.close)
        self.app.processEvents()
        card = window.mapFromGlobal(picker.pos())
        self.assertEqual(card.x() + picker.width(), window.width() - 8)
        self.assertEqual(card.y(), 248)
