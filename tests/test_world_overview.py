"""A world's Overview (0.5.6): tiles that open where each thing is changed, and nothing said twice; the header above it."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from sharever_connect.components import FoldCard
from sharever_connect.views.common import HOSTING, WORLDS
from tests import test_brand_step6, test_look_053, test_ui


class OverviewTests(test_brand_step6.BrandTests):
    locals().update({n: None for n in dir(test_brand_step6.BrandTests) if n.startswith("test_")})

    def overview(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        page = window.views[HOSTING]
        other = next(k for k in view.rows_by_key() if k != page.running_key())
        view.select(other)
        for _ in range(6):
            self.app.processEvents()
        return window, page

    def tiles(self, page):
        from sharever_connect.views.worlds import FactTile
        return {t.value.property("quickFact"): t for t in page.overview.findChildren(FactTile)}

    def test_nobody_playing_is_only_said_when_its_known(self):
        """25 Dec: Home said a friend plays there while the world's own page said "Nobody playing"."""
        from types import SimpleNamespace as NS
        from sharever_connect.views.world_overview import people
        web = {"worldId": "11111111-1111-4111-8111-111111111111", "status": "running", "hostName": "Anna"}

        def said(row, limit=None):
            return people(NS(friends=None, hosting=None), "web", row, row, limit)[1]
        self.assertEqual(said(web, 10), "People")
        self.assertEqual(said({**web, "players": 0}, 10), "Nobody playing")
        self.assertEqual(said({**web, "status": "stopped"}), "Nobody playing")
        self.assertEqual(said({**web, "status": "unknown"}), "People")
        self.assertEqual([said({**web, "players": 3}, limit) for limit in (10, None)], ["3 of 10 playing", "3 playing"])

    def test_tiles_of_one_height_that_each_say_something(self):
        from sharever_connect.world_access import Access
        window, page = self.overview()
        self.hosting.world_access = lambda _world: Access("hunter2", 10)
        page.fill()
        for size in ((1360, 900), (900, 640)):
            window.resize(*size)
            for _ in range(6):
                self.app.processEvents()
            tiles = self.tiles(page)
            self.assertEqual(list(tiles), ["People", "Saves", "Mods", "Settings"])
            for tile in tiles.values():
                self.assertNotIn(tile.value.text(), ("", "Unknown", "—"))
                self.assertFalse(tile.line.isVisibleTo(tile), "one fact is one line")
            facts = [tiles[name] for name in ("People", "Saves", "Mods")]
            self.assertLessEqual(max(t.height() for t in facts) - min(t.height() for t in facts), 2)
            left = {t.mapTo(page.overview, t.rect().topLeft()).x() for t in facts}
            self.assertEqual(len(left), 3 if size[0] == 1360 else 2)

    def test_nothing_is_said_twice(self):
        """The header above says whether it runs; Overview has no folds, no status and no mod list."""
        _, page = self.overview()
        texts = [w.text() for w in page.overview.findChildren(QLabel)
                 if w.text() and w.isVisibleTo(page.overview)]
        self.assertFalse([t for t in texts if t in ("Not running", "Right now", "About this world")])
        self.assertEqual([f for f in page.overview.findChildren(FoldCard) if f.isVisibleTo(page.overview)], [])
        self.assertEqual(len(texts), len(set(texts)))

    def test_the_password_is_named_only_while_it_is_missing_here(self):
        from sharever_connect.views.world_overview import NO_PASSWORD_HERE, missing_password
        from sharever_connect.world_access import Access
        window, page = self.overview()
        for needs, password, words in ((True, "hunter2", ""), (False, "", ""), (True, "", NO_PASSWORD_HERE)):
            self.hosting.world_access = lambda _world: replace(Access(password, 10), needs_password=needs)
            self.assertEqual(missing_password(self.hosting, object()), words)
            page.fill()
            self.assertEqual(self.tiles(page)["Settings"].line.text(), words)
            self.assertFalse([w.text() for w in page.overview.findChildren(QLabel) if "hunter2" in w.text()])

    def test_the_mods_tile_says_how_many_are_ready(self):
        from sharever_connect.views.world_overview import mods_words, ready_mods
        def panel(*states):
            return SimpleNamespace(mods=lambda: SimpleNamespace(states=[SimpleNamespace(state=s) for s in states]))
        self.assertEqual(ready_mods(panel("ready", "missing")), (1, 2))
        self.assertEqual(ready_mods(SimpleNamespace(mods=lambda: None)), (0, 0))
        self.assertEqual([mods_words(*of) for of in ((2, 2), (2, 1), (2,), (0,), (None,))],
                         ["2 mods ready", "1 of 2 mods ready", "2 mods", "No mods", "Mods"])

    def test_check_mods_now_never_folds_the_card(self):
        window, _ = self.overview()
        view = window.views[WORLDS]
        panel = view.mods_fold("w-1", "Test world")
        with patch.object(panel.panel, "check_now") as checked:
            panel.check.click()
            checked.assert_called_once()
        self.assertFalse(panel.expanded)
        self.assertIs(panel.extra, panel.check)

    def test_the_running_world_counts_its_players(self):
        window, page = self.overview()
        view = window.views[WORLDS]
        view.select(page.running_key())
        for _ in range(6):
            self.app.processEvents()
        players = window.ctx.view.evidence.players
        self.assertRegex(self.tiles(page)["People"].value.text(),
                         rf"^{players}( of \d+)? playing$" if players else "^Nobody playing$")

    def test_every_tile_opens_its_tab(self):
        """build12 (the owner): "these up here could be working buttons"."""
        _, page = self.overview()
        for name, tab in (("People", "people"), ("Mods", "mods"), ("Saves", "saves"), ("Settings", "settings")):
            page.show_tab("overview")
            self.tiles(page)[name].click()
            self.assertEqual(page.tab, tab)

    def test_what_the_mods_need_shows_only_while_they_need_something(self):
        from PySide6.QtCore import QObject, Signal
        from sharever_connect.client_mods import MISSING, READY, ModState
        from sharever_connect.client_mods_qt import WorldMods
        from sharever_connect.views.world_overview import ModsNeeds

        class Model(QObject):
            changed = Signal()

        model, state = Model(), [MISSING]
        model.sync = None
        model.server_files_ready = lambda: True
        model.should_offer = model.queued = lambda *_: False
        model.world = lambda _world: WorldMods((ModState("1404697612", "Awesome SpyGlass!", 7_000_000, state[0], None),))
        page = QWidget()
        self.addCleanup(page.deleteLater)
        needs = ModsNeeds(SimpleNamespace(client_mods=model), "w1", "Ragnarok", lambda: None, False)
        QVBoxLayout(page).addWidget(needs)
        page.show()
        self.assertFalse(needs.isHidden())
        state[0] = READY
        model.changed.emit()
        self.assertTrue(needs.isHidden(), "the tile says they are ready")

    def test_the_header_has_no_picture_behind_its_buttons(self):
        """The owner, 25 Dec: "inkább ne legyen ott kép csak szép desinged holder"."""
        window, page = self.overview()
        window.show()
        self.addCleanup(window.hide)
        for size in ((1360, 900), (900, 640), (760, 640)):
            window.resize(*size)
            for _ in range(8):
                self.app.processEvents()
            self.assertIs(page.main.parentWidget(), page.actions)
            self.assertTrue(page.actions.isVisible())
            picture = page.tile.geometry()
            holder = page.actions.geometry()
            self.assertFalse(picture.intersects(holder), size)
            self.assertLessEqual(holder.right(), page.banner.width() - 18)
            self.assertLessEqual(page.actions.sizeHint().width(), holder.width(), "every button whole")
        self.assertTrue(page.tile.band_alone)
        self.assertEqual(page.tile.map_name, "Scorched Earth", "the picture is the world’s own, at the left")

    def test_the_holder_goes_with_its_last_button(self):
        from sharever_connect.components import button
        from sharever_connect.views.world_page import HeaderActions
        holder, first, second = HeaderActions(), button("Start", print), button("Save", print)
        self.addCleanup(holder.deleteLater)
        for control in (first, second):
            holder.add(control)
        page = QWidget()
        self.addCleanup(page.deleteLater)
        holder.setParent(page)
        page.show()
        holder.show()
        first.hide()
        self.assertFalse(holder.isHidden())
        second.hide()
        self.assertTrue(holder.isHidden())
        second.show()
        self.assertFalse(holder.isHidden())

    def test_a_tile_without_a_place_to_go_is_only_words(self):
        from sharever_connect.views.world_overview import tile
        words = tile("People", "users", "Nobody playing", "Up to 10 at once")
        self.addCleanup(words.deleteLater)
        self.assertIsNone(words.run)
        self.assertEqual(words.objectName(), "card")
        pressed = []
        pressable = tile("People", "users", "2 playing", "", pressed.append, "See who can play")
        self.addCleanup(pressable.deleteLater)
        self.assertEqual((pressable.accessibleName(), pressable.toolTip()), ("People: 2 playing", "See who can play"))
        pressable.click()
        self.assertEqual(pressed, [pressable])

    def test_a_button_that_opens_something_never_shows_a_spinner(self):
        from sharever_connect.components import is_busy_text
        for text in ("Change…", "All backups…", "Stop starting…", "Locate…", "Remove…"):
            self.assertFalse(is_busy_text(text), text)
        for text in ("Starting…", "Saving…", "Downloading ARK server files…", "Asking the server…", "Checking…"):
            self.assertTrue(is_busy_text(text), text)


class CreaturesTile(test_look_053.Window):
    locals().update({n: None for n in dir(test_look_053.Window) if n.startswith("test_")})

    def test_the_creatures_are_one_press_away(self):
        """The owner, 25 Dec: "a choose creatures nagyon el van dugva". The files of the world's mods are read once
        the world's own list of them is here: the Mods tab need not be open."""
        from sharever_connect.views import world_creatures
        from sharever_connect.views.worlds import FactTile
        row = test_look_053.listed(1, "Tiny")
        window = self.open(listed=(row,), kept=False)
        self.hosting.worlds = ()
        view, page = window.views[WORLDS], window.views[HOSTING]
        view.signature = None
        view.refresh()
        view.select(("web", row["worldId"]))
        page.show_tab("overview")
        tiles = {t.value.property("quickFact"): t for t in page.overview.findChildren(FactTile)}
        self.assertEqual(list(tiles)[2:4], ["Mods", "Creatures"])
        opened, asked = [], []
        with patch.object(world_creatures, "ask", opened.append), \
                patch.object(world_creatures, "reader", lambda _page, _world, mods: lambda then: asked.append(mods())), \
                patch.object(page.world_menu, "call", lambda *a: asked.append(a) or True):
            tiles["Creatures"].click()
        sheet, = opened
        self.addCleanup(sheet.deleteLater)
        self.assertEqual((sheet.world_id, page.tab), (row["worldId"], "overview"))
        (path, _body, then, _what), = asked
        self.assertEqual(path, "worlds/get")
        then({"revision": 3, "role": "owner", "canEdit": True, "settings": {}, "gameIniOverrides": "",
              "mods": [{"id": "839162288", "label": "Primal Fear", "enabled": True}]}, None)
        self.assertEqual(asked[1:], [[("839162288", "Primal Fear", True)]])
        then({"revision": 4, "settings": {}, "mods": []}, None)
        self.assertEqual(len(asked), 2, "read once")

    def test_a_world_that_cant_be_read_still_shows_what_lives_here(self):
        from sharever_connect.views.world_creatures import CreaturesSheet
        read = []
        sheet = CreaturesSheet(None, "w", "Ragnarok", lambda *_a: False, print, read.append, mods=[])
        self.addCleanup(sheet.deleteLater)
        self.assertEqual(len(read), 1, "never left waiting")

    def test_a_join_opens_the_page_of_that_world_with_its_steps(self):
        """Home and Worlds say a visit in a few words, so what to pick in ARK has to be in sight at once."""
        from dataclasses import replace
        from sharever_connect.ark_join import JoinStage
        from sharever_connect.views import network
        row = test_look_053.listed(1, "Tiny", status="running", hostName="Bence")
        window = self.open(listed=(row,), kept=False)
        self.hosting.worlds = ()
        view, page = window.views[WORLDS], window.views[HOSTING]
        view.signature = None
        view.refresh()
        target = replace(test_ui.FRIEND, world=row["worldId"], session="Tiny")

        def join(wanted):
            self.hosting.join_target, self.hosting.joining, self.hosting.join_stage = wanted, True, JoinStage.IN_GAME
            return True

        self.hosting.request_join_friend = join
        # The network's own list may not say the map (25 Dec): the world's entry on Worlds does, so the check knows it.
        world = SimpleNamespace(world_id=row["worldId"].upper(), name="Tiny", map="", target=lambda: target)
        with patch("sharever_connect.views.mods.check_before_join", return_value=True), \
                patch("sharever_connect.map_access.check_map", return_value=("", "")) as checked:
            self.assertTrue(network.join_friend(window.ctx, world))
        checked.assert_called_once_with(row["mapId"], "Tiny")
        self.assertEqual((window.stack.currentIndex(), page.key), (HOSTING, ("web", row["worldId"])))
        self.assertFalse(page.way_in_box.isHidden())
        self.assertEqual(page.way_in.steps.presses.text(), "Join ARK › Tiny [Sharever]")
