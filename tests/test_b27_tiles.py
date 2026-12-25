"""The Steam pictures of a mod list, on every other row that names a mod (24 Dec, the owner: a world's Mods tab showed a
puzzle for each mod, his lists the real pictures): a world's Mods tab, New world, and What changed. All fakes."""

import gc
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMainWindow, QScrollArea, QWidget

from sharever_connect import mod_pictures as mp, overlays, workshop_search as ws
from sharever_connect.client_mods import ModInfo, parse_details
from sharever_connect.components import apply_theme
from sharever_connect.plain_buttons import QPushButton
from sharever_connect.views import mods_list_settings
from sharever_connect.views.common import MODS
from sharever_connect.views.mod_picker import ModPicker
from sharever_connect.views.mods_host import WhatChanged
from sharever_connect.views.world_mods import WorldModsTab
from tests.test_mod_pictures import Later, png
from tests.test_world_settings_tab import WORLD, FakeSocial

ADDRESS = "https://images.steamusercontent.com/ugc/{}/ABC/"


def mods(count):
    return [(str(731604991 + n * 1013), f"Primal Fear part {n}", True) for n in range(count)]


class Workshop(ws.WorkshopProvider):
    """Answers with a picture address for every mod but ``without``, and counts the lookups."""

    def __init__(self):
        self.asked, self.without, self.down = [], set(), False

    def search(self, text):
        raise ws.SearchUnavailable("no search here")

    def lookup(self, ids):
        return {}

    def previews(self, ids):
        self.asked.append(list(ids))
        if self.down:
            raise ws.SearchUnavailable("down")
        return {mod_id: ADDRESS.format(mod_id) for mod_id in ids if mod_id not in self.without}


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class Tiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.fetched, self.broken = [], set()
        self.later, self.workshop = Later(), Workshop()
        self.pictures = mp.Pictures(Path(folder.name), fetch=self.fetch, read_later=self.later)
        self.enterContext(mock.patch.object(mp, "_shared", self.pictures))
        self.enterContext(mock.patch.object(ws, "provider", lambda: self.workshop))

    def fetch(self, url):
        self.fetched.append(url)
        if url in self.broken:
            raise OSError("no answer")
        return png(64, 64)

    def shown(self, widget, width=1360, height=900):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(widget)
        area.resize(width, height)
        area.show()
        self.addCleanup(area.deleteLater)
        self.app.processEvents()
        picker = getattr(widget, "picker", widget)
        while isinstance(picker, ModPicker) and picker.maker.left:   # a long list's cards come between two frames
            picker.maker.next()
        return area

    def picker(self, count):
        picker = ModPicker(lambda ids: {}, search=False)
        picker.set_mods(mods(count))
        return picker

    def tab(self, count, details=None):
        social = FakeSocial({"worlds/get": ({"worldId": WORLD, "revision": 5, "role": "owner", "canEdit": True,
                                             "mods": [{"id": mod_id, "label": title, "enabled": on}
                                                      for mod_id, title, on in mods(count)]}, None, None)})
        social.ctx = SimpleNamespace(client_mods=SimpleNamespace(details=details or {}, states={}, sync=None))
        tab = WorldModsTab(("web", {"worldId": WORLD}), social.call, lambda *a: None, lookup=lambda ids: {})
        self.client_mods = social.ctx.client_mods
        return tab

    @staticmethod
    def tiles(picker):
        return [picker.row_of[mod[0]].tile for mod in picker.mods]

    @staticmethod
    def places(picker):
        return [(row.geometry(), row.picture.geometry(), row.title.geometry()) for row in
                (picker.row_of[mod[0]] for mod in picker.mods)]


class PickerTiles(Tiles):
    def test_a_worlds_mods_get_their_pictures_with_one_lookup_and_nothing_moves(self):
        tab = self.tab(21)
        self.shown(tab)
        before = self.places(tab.picker)
        self.assertFalse(any(tile.has_picture for tile in self.tiles(tab.picker)))
        self.later.drain()
        for tile in self.tiles(tab.picker):
            self.assertTrue(tile.has_picture)
        self.app.processEvents()
        self.assertEqual(self.places(tab.picker), before)
        self.assertEqual(self.workshop.asked, [[mod[0] for mod in mods(21)]], "one lookup for all the rows")

    def test_it_fades_in_like_in_the_lists(self):
        with mock.patch("sharever_connect.views.mods_art.motion_ms", return_value=180):
            picker = self.picker(2)
            self.shown(picker)
            self.later.drain()
            for tile in self.tiles(picker):
                self.assertLess(tile.picture.shown.value, 0.5, "its puzzle first, then the picture over it")

    def test_an_address_steams_details_brought_needs_no_lookup(self):
        details = {mod[0]: ModInfo(mod[0], mod[1], 1000, preview=ADDRESS.format(mod[0])) for mod in mods(60)}
        tab = self.tab(60, details)
        self.shown(tab)
        self.later.drain()
        self.assertTrue(all(tile.has_picture for tile in self.tiles(tab.picker)), "all 60, past one lookup's 50")
        self.assertEqual(self.workshop.asked, [])
        self.assertEqual(len(self.fetched), 60)

    def test_details_that_come_later_bring_the_pictures_a_lookup_had_none_for(self):
        self.workshop.down = True
        tab = self.tab(3)
        self.shown(tab)
        self.later.drain()
        self.assertFalse(any(tile.has_picture for tile in self.tiles(tab.picker)))
        self.client_mods.details = {mod[0]: ModInfo(mod[0], mod[1], preview=ADDRESS.format(mod[0]))
                                    for mod in mods(3)}
        tab.show_facts()
        self.later.drain()
        self.assertTrue(all(tile.has_picture for tile in self.tiles(tab.picker)))

    def test_a_hundred_and_twenty_unknown_mods_are_looked_up_fifty_at_a_time(self):
        tab = self.tab(120)
        self.shown(tab)
        tab.picker.fill_tiles()   # a look meanwhile starts no second round
        self.later.drain()
        self.assertEqual([mod_id for ids in self.workshop.asked for mod_id in ids], [mod[0] for mod in mods(120)])
        self.assertEqual([len(ids) for ids in self.workshop.asked], [50, 50, 20])
        self.assertTrue(all(tile.has_picture for tile in self.tiles(tab.picker)), "no puzzle left")

    def test_the_next_fifty_wait_for_the_last_answer(self):
        """On real threads: the second lookup isn't sent while the first is on its way."""
        answer, sent, threads = threading.Event(), threading.Event(), []
        given = self.workshop.previews

        def slow(ids):
            found = given(ids)
            sent.set()
            if len(self.workshop.asked) == 1:
                answer.wait(5)
            return found

        def later(_owner, _key, work, done):
            threads.append(threading.Thread(target=lambda: self.later.done.append((done, work()))))
            threads[-1].start()

        self.workshop.previews = slow
        self.pictures.read_later = later
        picker = self.picker(120)
        self.shown(picker)
        self.assertTrue(sent.wait(5))
        time.sleep(0.1)
        self.assertEqual(len(self.workshop.asked), 1)
        answer.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual([len(ids) for ids in self.workshop.asked], [50, 50, 20])
        self.later.drain()
        self.assertTrue(all(tile.has_picture for tile in self.tiles(picker)))

    def test_an_error_ends_the_round_and_the_rest_is_asked_at_the_next_look(self):
        self.workshop.down = True
        picker = self.picker(120)
        self.shown(picker)
        self.later.drain()
        self.assertEqual(len(self.workshop.asked), 1, "stopped at the first error")
        self.assertEqual(self.pictures.pending, set())
        self.assertFalse(any(tile.has_picture for tile in self.tiles(picker)))
        self.workshop.down = False
        picker.fill_tiles()
        self.later.drain()
        self.assertEqual([len(ids) for ids in self.workshop.asked], [50, 50, 20])
        self.assertEqual(sum(tile.has_picture for tile in self.tiles(picker)), 70)

    def test_at_most_a_worlds_two_hundred_are_looked_up(self):
        self.pictures.want_ids(object(), [mod[0] for mod in mods(230)], 36, 1.0, lambda *_: None)
        self.assertEqual([len(ids) for ids in self.workshop.asked], [50] * 4)

    def test_sixty_pictures_arriving_hold_no_frame_longer_than_8_ms(self):
        self.arriving(60, {mod[0]: ModInfo(mod[0], mod[1], preview=ADDRESS.format(mod[0])) for mod in mods(60)})

    def test_a_hundred_and_twenty_in_three_lookups_hold_none_either(self):
        self.arriving(120, {})

    def arriving(self, count, details):
        from sharever_connect.frame_watchdog import FrameWatchdog
        tab = self.tab(count, details)
        self.shown(tab)
        gc.collect()
        dog = FrameWatchdog(self.app, lambda: True, sample=True)
        self.addCleanup(dog.close)
        loop = QEventLoop()   # a real event loop, as in the app

        def one():   # each read is an event of its own, as background.read_later hands them over
            if self.later.done:
                done, result = self.later.done.pop(0)
                done(result)
                QTimer.singleShot(0, one)

        QTimer.singleShot(0, one)
        QTimer.singleShot(900, loop.quit)   # past the fade
        loop.exec()
        dog.close()
        self.assertTrue(all(tile.has_picture for tile in self.tiles(tab.picker)))
        self.assertEqual(dog.stalls, [], f"a frame was held: {[(s.ms, s.what, s.where) for s in dog.stalls]}")

    def test_no_picture_and_a_failed_load_keep_the_puzzle(self):
        none, failed, _fine = (mod[0] for mod in mods(3))
        self.workshop.without = {none}
        self.broken = {ADDRESS.format(failed)}
        picker = self.picker(3)
        self.shown(picker)
        before = self.places(picker)
        self.later.drain()
        self.app.processEvents()
        self.assertEqual([tile.has_picture for tile in self.tiles(picker)], [False, False, True])
        self.assertEqual(self.places(picker), before)
        self.broken = set()   # Steam answers again: the next look brings it, without another lookup
        picker.fill_tiles()
        self.later.drain()
        self.assertEqual([tile.has_picture for tile in self.tiles(picker)], [False, True, True])
        self.assertEqual(len(self.workshop.asked), 1)

    def test_rows_that_cant_be_seen_ask_for_nothing(self):
        picker = self.picker(5)
        self.assertEqual((self.workshop.asked, self.fetched, self.later.done), ([], [], []))
        self.shown(picker)
        self.assertEqual(len(self.workshop.asked), 1)

    def test_moving_a_row_keeps_its_picture_and_a_new_row_gets_one(self):
        picker = self.picker(3)
        self.shown(picker)
        self.later.drain()
        picker.shift(mods(3)[2][0], -1)
        self.assertEqual(len(self.workshop.asked), 1)
        picker.field.setText("880871931")
        picker.add_pasted()
        self.later.drain()
        self.assertEqual(self.workshop.asked[1:], [["880871931"]])
        self.assertTrue(all(tile.has_picture for tile in self.tiles(picker)))

    def test_a_picture_that_comes_after_its_row_is_gone_is_dropped(self):
        picker = self.picker(2)
        self.shown(picker)
        picker.set_mods(mods(1))
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the removed row is really gone
        self.later.drain()
        self.assertTrue(self.tiles(picker)[0].has_picture)


class OtherTiles(Tiles):
    def test_what_changed_shows_the_pictures(self):
        found = tuple(SimpleNamespace(id=mod[0], title=mod[1], old_at=None, new_at=None, size=None)
                      for mod in mods(2))
        facts = SimpleNamespace(found=found, waiting=True, room=None)
        details = {found[0].id: ModInfo(found[0].id, preview=ADDRESS.format(found[0].id))}
        dialog = WhatChanged(None, facts, "Ragnarok Trio", pictures=self.pictures,
                             client_mods=SimpleNamespace(details=details))
        self.addCleanup(dialog.deleteLater)
        height = dialog.sizeHint().height()
        self.later.drain()
        from sharever_connect.views.mods_parts import ModTile
        tiles = dialog.findChildren(ModTile)
        self.assertEqual([tile.has_picture for tile in tiles], [True, True])
        self.assertEqual([(tile.width(), tile.height()) for tile in tiles], [(36, 36)] * 2)
        self.assertEqual(dialog.sizeHint().height(), height)
        self.assertEqual(self.workshop.asked, [[found[1].id]], "only the one Steam's details had no address for")

    # The top search -------------------------------------------------------------------------------------------
    def drop(self):
        window = QMainWindow()
        window.setCentralWidget(QWidget())
        window.ctx = SimpleNamespace(client_mods=None)
        window.report_problem = lambda: None
        window.resize(1000, 800)
        field = QLineEdit(window.centralWidget())
        field.setGeometry(560, 10, 400, 32)
        window.show()
        self.addCleanup(window.deleteLater)
        self.window = window
        self.found = {}

        def find(_window, query):
            return [(f"mod:{mod_id}", title, "Mod · On this PC", "Mod", lambda: None)
                    for mod_id, title, _on in mods(self.found.get(query, 0))] + [
                        ("Help", f"Search Help for “{query}”", "Articles", "Help", lambda: None)]
        self.enterContext(mock.patch.object(overlays, "find", find))
        self.addCleanup(field.clear)   # before the real search is back
        return field, overlays.SearchDrop(window, field)

    def test_the_search_shows_the_mods_pictures_after_one_lookup_and_no_row_moves(self):
        field, drop = self.drop()
        self.found = {"p": 4, "pr": 3, "pri": 3}
        for text in ("p", "pr", "pri"):
            field.setText(text)
        self.assertEqual(self.workshop.asked, [], "not at each key")
        self.assertTrue(drop.pictures_soon.isActive())
        drop.pictures_soon.stop()
        drop.ask_pictures()
        rows = [result for result in drop.results if result.kind == "Mod"]
        before = [(row.geometry(), row.mark.geometry()) for row in rows], drop.geometry()
        self.assertTrue(all(row.mark.placeholder.isVisible() for row in rows))
        self.later.drain()
        self.app.processEvents()
        self.assertEqual([row.mark.has_picture for row in rows], [True] * 3)
        self.assertEqual(([(row.geometry(), row.mark.geometry()) for row in rows], drop.geometry()), before)
        self.assertEqual((rows[0].mark.width(), rows[0].mark.height()), (32, 32))
        self.assertEqual(self.workshop.asked, [[mod[0] for mod in mods(3)]])
        drop.close_panel(clear=True)
        field.setText("pr")   # again: from memory, there as the rows show
        self.assertTrue(all(row.mark.has_picture for row in drop.results if row.kind == "Mod"))
        self.assertFalse(drop.pictures_soon.isActive())

    def test_a_closed_search_asks_for_nothing(self):
        field, drop = self.drop()
        self.found = {"p": 2}
        field.setText("p")
        drop.close_panel()
        drop.ask_pictures()
        self.assertEqual(self.workshop.asked, [])

    def test_the_search_names_each_mod_it_finds_by_its_id(self):
        here = SimpleNamespace(details={}, inventory=(("731604991",), ("839162288",)), names={}, lists={})
        window = SimpleNamespace(views={MODS: SimpleNamespace(model=None)}, ctx=SimpleNamespace(client_mods=here))
        ws.remember_titles({"731604991": "Structures Plus", "839162288": "Primal Fear"})
        self.assertEqual([result[0] for _place, result in overlays.find_mods(window, "primal fear")], ["mod:839162288"])

    # Which mod? and Add a mod's settings --------------------------------------------------------------------------
    def screen(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        text = SimpleNamespace(toPlainText=lambda: "")
        return SimpleNamespace(window=lambda: host, kind="settings",
                               settings_card=SimpleNamespace(texts={"ini": text, "gameIni": text}),
                               view=SimpleNamespace(pictures=self.pictures, model=None))

    def choices(self, opened):
        """The buttons of the dialog ``opened`` shows, looked at while it is open, then its first one pressed."""
        seen = {}

        def run(dialog):
            dialog.show()
            self.app.processEvents()
            controls = [control for control in dialog.findChildren(QPushButton)
                        if hasattr(control, "tile")]
            seen["places"] = [(control.geometry(), control.tile.geometry()) for control in controls], dialog.size()
            self.later.drain()
            self.app.processEvents()
            seen["after"] = [(control.geometry(), control.tile.geometry()) for control in controls], dialog.size()
            seen["pictures"] = [control.tile.has_picture for control in controls]
            seen["words"] = [control.text() for control in controls]
            seen["inside"] = all(control.rect().contains(control.tile.geometry()) for control in controls)
            seen["room"] = all(control.sizeHint().width() <= control.width() for control in controls)
            controls[0].click()
            return QDialog.DialogCode.Accepted
        with mock.patch.object(mods_list_settings.Dialog, "exec", run):
            opened()
        return seen

    def test_the_mods_to_choose_show_their_pictures(self):
        screen, infos, edited = self.screen(), mods_list_settings.forms(), []
        self.workshop.without = {infos[1].workshop_id}
        with mock.patch.object(mods_list_settings, "edit_section", lambda _screen, info: edited.append(info) or True):
            section = mods_list_settings.ModSettingsSection(screen)
            self.addCleanup(section.deleteLater)
            seen, again = self.choices(section.add_mod), self.choices(section.add_mod)
        for shown in (seen, again):
            self.assertEqual(shown["words"], [info.name for info in infos])
            self.assertEqual(shown["pictures"], [info is not infos[1] for info in infos])
            self.assertEqual(shown["after"], shown["places"])
            self.assertEqual((shown["inside"], shown["room"]), (True, True), shown["places"])
        self.assertEqual(len(self.workshop.asked), 1, "the second time from memory")
        self.assertEqual(edited, [infos[0], infos[0]])

    def test_steams_details_carry_the_address_and_only_steams_hosts_are_taken(self):
        def answer(url):
            return parse_details({"response": {"publishedfiledetails": [
                {"result": 1, "publishedfileid": "731604991", "consumer_app_id": 346110, "preview_url": url}]}})
        self.assertEqual(answer(ADDRESS.format(1))["731604991"].preview, ADDRESS.format(1))
        self.assertEqual(answer(None)["731604991"].preview, "")
        self.pictures.learn({"731604991": "https://example.com/a.png", "839162288": "", "1404697612": None})
        self.assertEqual(self.pictures.urls, {})


if __name__ == "__main__":
    unittest.main()
