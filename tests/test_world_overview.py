"""Round 2, step 3b: a world's Overview is four quick facts and three folding cards."""

import re
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton

from sharever_connect.components import FoldCard
from sharever_connect.views.common import HOSTING, WORLDS
from tests import test_brand_step6, test_ui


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

    def test_four_quick_facts_with_their_icons(self):
        _, page = self.overview()
        tiles = [w for w in page.overview.findChildren(QLabel) if w.property("quickFact")]
        self.assertEqual([w.property("quickFact") for w in tiles], ["Right now", "Latest save", "People", "Mods"])
        for value in tiles:
            self.assertTrue(value.text())
            self.assertNotIn(value.text(), ("Unknown", "—"))
        frames = [w.parentWidget() for w in tiles]
        widths = {f.width() for f in frames}
        self.assertLessEqual(max(widths) - min(widths), 2, "four equal tiles")

    def test_about_is_open_and_never_shows_the_password(self):
        _, page = self.overview()
        about, here = page.overview.findChildren(FoldCard)
        self.assertTrue(about.expanded)
        self.assertTrue(about.summary.text().startswith("Scorched Earth"))
        names = [w.text() for w in about.findChildren(QLabel) if w.property("role") == "fact-label"]
        self.assertLessEqual(set(names), {"Map", "Play style", "Password", "Created", "Most players", "Size on disk"})
        for password in [w for w in about.findChildren(QLabel) if w.accessibleName().startswith("Password: ")]:
            self.assertIn(password.text(), ("On", "Off"))
            self.assertIn(f"password {password.text().lower()}", about.summary.text())
        created = [w.text() for w in about.findChildren(QLabel) if w.accessibleName().startswith("Created: ")]
        for text in created:
            self.assertRegex(text, r"\(.+\)$", "the date and how long ago")

    def test_this_world_on_this_pc_holds_the_password_only(self):
        """build13 (Overview with relevant data only): backups are on the Saves tab, mods on the Mods tab."""
        _, page = self.overview()
        here = page.overview.findChildren(FoldCard)[1]
        self.assertFalse(here.expanded)
        self.assertEqual(here.summary.text(), "Server password and player limit")
        buttons = {b.accessibleName() for b in here.findChildren(QPushButton)}
        self.assertIn("Server password and players", buttons)
        self.assertNotIn("Backups", buttons)
        self.assertEqual([f.title.text() for f in page.overview.findChildren(FoldCard)],
                         ["About this world", "This world on this PC"], "no Mods card: the Mods tab has them")

    def test_check_mods_now_never_folds_the_card(self):
        window, _ = self.overview()
        view = window.views[WORLDS]
        panel = view.mods_fold("w-1", "Test world")
        with patch.object(panel.panel, "check_now") as checked:
            panel.check.click()
            checked.assert_called_once()
        self.assertFalse(panel.expanded)
        self.assertIs(panel.extra, panel.check)

    def test_no_right_now_card_and_no_loose_mod_list(self):
        _, page = self.overview()
        cards = page.overview.findChildren(FoldCard)
        # "Right now" is the first quick-fact tile since Worlds step 1 (plan rev35, board 17), never a card.
        for card in cards:
            self.assertNotIn("Right now", [w.text() for w in card.findChildren(QLabel)])
        for line in page.overview.findChildren(QLabel):
            if "Workshop" in line.text() or line.text().startswith("Mods, in load order"):
                self.assertTrue(any(c.isAncestorOf(line) for c in cards), "mods sit inside the Mods card")

    def test_the_world_running_here_says_so_with_its_players(self):
        # What the old Right now card guarded: the running state, where it runs and who plays.
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        page = window.views[HOSTING]
        running = page.running_key()
        self.assertIsNotNone(running)
        view.select(running)
        for _ in range(6):
            self.app.processEvents()
        tiles = {w.property("quickFact"): w for w in page.overview.findChildren(QLabel) if w.property("quickFact")}
        self.assertEqual(tiles["Right now"].text(), "Running on this PC")
        status_line = tiles["Right now"].parentWidget().findChildren(QLabel)[-1].text()
        self.assertTrue(status_line.startswith("On this PC"), status_line)
        players = window.ctx.view.evidence.players
        expected = ("Nobody playing" if players == 0 else f"{players} playing") if players is not None else "Running"
        self.assertEqual(tiles["People"].text(), expected)
        # Stopped worlds never claim a host or players.
        other = next(k for k in view.rows_by_key() if k != running)
        view.select(other)
        for _ in range(6):
            self.app.processEvents()
        tiles = {w.property("quickFact"): w.text() for w in page.overview.findChildren(QLabel)
                 if w.property("quickFact")}
        self.assertEqual((tiles["Right now"], tiles["People"]), ("Not running", "Nobody playing"))

    def test_quick_fact_tiles_have_a_44_px_icon_centred_on_their_lines(self):
        from sharever_connect.components import IconTile
        _, page = self.overview()
        value = next(w for w in page.overview.findChildren(QLabel) if w.property("quickFact") == "Right now")
        tile = value.parentWidget().findChild(IconTile)
        self.assertEqual(tile.size().width(), 44)

    def test_the_icons_sit_at_the_top_level_with_the_label(self):
        """build12 (the owner): the four icons stood at different heights when one tile's words took more lines."""
        from sharever_connect.components import IconTile
        window, page = self.overview()
        window.resize(1100, 800)
        for _ in range(6):
            self.app.processEvents()
        values = [w for w in page.overview.findChildren(QLabel) if w.property("quickFact")]
        tops = set()
        for value in values:
            tile = value.parentWidget()
            glyph = tile.findChild(IconTile)
            name = tile.findChildren(QLabel)[1] if tile.findChildren(QLabel)[0] is glyph else tile.findChildren(QLabel)[0]
            top = glyph.mapTo(tile, glyph.rect().topLeft()).y()
            tops.add(top)
            self.assertLessEqual(abs(top - name.mapTo(tile, name.rect().topLeft()).y()), 4, value.property("quickFact"))
        self.assertEqual(len(tops), 1, "every icon at the same height")

    def test_the_tiles_are_buttons_to_the_worlds_tabs(self):
        """build12 (the owner): "these up here could be working buttons": People and Mods open their tabs."""
        from sharever_connect.views.worlds import FactTile
        _, page = self.overview()
        tiles = {t.value.property("quickFact"): t for t in page.overview.findChildren(FactTile)}
        shown = page.tabs_shown()
        for name, tab in (("People", "people"), ("Mods", "mods")):
            if tab not in shown:
                continue
            self.assertIsNotNone(tiles[name].run, name)
            tiles[name].click()
            self.assertEqual(page.tab, tab)
            page.show_tab("overview")
            tiles = {t.value.property("quickFact"): t for t in page.overview.findChildren(FactTile)}
        self.assertIsNone(tiles["Right now"].run, "a world that isn't running here has no Live to open")

    def test_a_tile_without_a_place_to_go_is_only_words(self):
        from sharever_connect.views.worlds import FactTile, fact_tile
        tile = fact_tile("users", "People", "Nobody playing", "Up to 10 at once")
        self.assertIsInstance(tile, FactTile)
        self.assertIsNone(tile.run)
        self.assertEqual(tile.objectName(), "card")
        pressed = []
        tile = fact_tile("users", "People", "2 playing", "", pressed.append, "See who can play")
        self.assertEqual(tile.accessibleName(), "People: 2 playing")
        self.assertEqual(tile.toolTip(), "See who can play")
        tile.click()
        self.assertEqual(pressed, [tile])

    def test_latest_save_opens_the_save_actions_at_the_tile(self):
        """build12 (the owner): the Latest save tile gets the save, downloads it if it didn't come, or checks it."""
        from types import SimpleNamespace
        from sharever_connect.views import save_menu
        from sharever_connect.views.worlds import fact_tile, save_tile
        window, page = self.overview()
        view = window.views[WORLDS]
        added = []

        def actions(menu, worlds_view, world, name):
            added.append((worlds_view, world, name))
            menu.addSeparator()
            menu.addAction("Get newest save")
            menu.addAction("Check save")

        with patch.object(view, "ctx", SimpleNamespace(crew=object())):
            run, hint = save_tile(view, page, "w-1", "Ragnarok")
        self.assertEqual(hint, "Get the newest save, check it or send it")
        tile = fact_tile("save", "Latest save", "2 hours ago", "On Anna’s PC", run, hint)
        page.overview_layout.addWidget(tile)
        for _ in range(4):
            self.app.processEvents()
        with patch.object(save_menu, "add_save_actions", actions):
            tile.click()
        self.assertEqual(added, [(view, {"worldId": "w-1", "name": "Ragnarok"}, "Ragnarok")])
        menu = tile.save_menu
        texts = [a.text() for a in menu.actions() if not a.isSeparator()]
        self.assertEqual(texts, ["All saves", "Get newest save", "Check save"])
        self.assertTrue(menu.state in ("opening", "open"), menu.state)
        self.assertIs(menu.trigger, tile, "the menu opens at the tile, not in the middle of the window")

    def test_a_button_that_opens_something_never_shows_a_spinner(self):
        from sharever_connect.components import is_busy_text
        for text in ("Change…", "All backups…", "Stop starting…", "Locate…", "Remove Sharever Connect…"):
            self.assertFalse(is_busy_text(text), text)
        for text in ("Starting…", "Saving…", "Downloading ARK server files…", "Asking the server…", "Checking…"):
            self.assertTrue(is_busy_text(text), text)
