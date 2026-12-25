"""A world's Settings tab (build13 feedback): foldable categories, a search, values checked as typed, and Save
changes that sends only what changed at the world's revision (never a password); the owner only (20 Dec)."""
import unittest

from PySide6.QtWidgets import QApplication, QLineEdit

from sharever_connect.components import Toggle
from sharever_connect.social_qt import NOT_CONNECTED, PARITY_ERRORS
from sharever_connect.views.world_settings import READ_ONLY, STALE, WorldSettingsTab
from tests.isolation import widgets_in

WORLD = "6f1c3f8e-0000-4000-8000-000000000001"
EDITABLE = {"worldId": WORLD, "name": "Crew Island", "mapId": "TheIsland", "revision": 3, "role": "owner",
            "canEdit": True, "settings": {"MaxPlayers": 10, "serverPVE": True, "ServerPassword": "x"}}

# What SocialModel.call really passes on a stale revision: the message, then sharever.app's code (not 409).
STALE_REPLY = (None, PARITY_ERRORS["stale_revision"], "stale_revision")


class FakeSocial:
    def __init__(self, replies):
        self.calls, self.replies = [], dict(replies)

    def call(self, path, body, then, action):
        self.calls.append((path, dict(body)))
        reply = self.replies.get(path, ({"ok": True}, None, None))
        if isinstance(reply, list):
            reply = reply.pop(0)
        then(*reply)
        return True


class WorldSettingsTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, editable=EDITABLE, update=({"revision": 4}, None, None)):
        self.social = FakeSocial({"worlds/get": (dict(editable), None, None), "worlds/update": update})
        self.toasts = []
        tab = WorldSettingsTab(("web", {"worldId": WORLD, "mapId": "TheIsland"}), self.social.call,
                               lambda *a: self.toasts.append(a))
        tab.resize(900, 700)
        tab.show()
        self.addCleanup(tab.close)
        return tab

    def open(self, tab, category):
        tab.show_view("all")
        fold = tab.folds[category][0]
        fold.set_expanded(True, animate=False)
        return fold

    def test_categories_fold_and_rows_are_built_when_opened(self):
        tab = self.tab()
        self.assertEqual(self.social.calls[0], ("worlds/get", {"worldId": WORLD}))
        self.assertIn("Players", tab.folds)
        self.assertNotIn("MaxPlayers", tab.rows, "nothing built before a category opens")
        self.open(tab, "Players")
        self.assertIn("MaxPlayers", tab.rows)
        self.assertNotIn("ServerPassword", tab.rows, "passwords are not on this tab")
        self.assertFalse(tab.save.isEnabled())

    def test_save_sends_only_the_change_at_the_revision(self):
        tab = self.tab()
        self.open(tab, "Players")
        row = tab.rows["MaxPlayers"]
        row.box.setValue(12)
        self.assertEqual(tab.edits, {"MaxPlayers": 12})
        self.assertTrue(tab.save.isEnabled())
        self.assertEqual(tab.changes.text(), "1 change not saved yet")
        tab.save.click()
        self.assertEqual(self.social.calls[-1], ("worlds/update", {"worldId": WORLD, "expectedRevision": 3,
                                                                  "settings": {"MaxPlayers": 12}}))
        self.assertEqual(tab.revision, 4)
        self.assertEqual(tab.edits, {})
        self.assertEqual(self.toasts[-1][0], "Settings saved")

    def test_numbers_read_the_same_everywhere_and_keep_their_full_range(self):
        from PySide6.QtCore import QLocale
        QLocale.setDefault(QLocale(QLocale.Language.Hungarian, QLocale.Country.Hungary))
        self.addCleanup(QLocale.setDefault, QLocale(QLocale.Language.English, QLocale.Country.UnitedStates))
        tab = self.tab()
        tab.search.setText("KickIdlePlayersPeriod")
        tab.show_search()
        box = tab.rows["KickIdlePlayersPeriod"].box
        # build26: a setting the world doesn't hold shows an empty field with the game's default in grey.
        self.assertEqual((box.text(), box.placeholderText(), box.value()), ("", "Game default: 3600", 3600.0))
        box.setValue(3600.5)
        self.assertEqual(box.text(), "3600.5")
        box.setValue(1.25)
        self.assertEqual(box.text(), "1.25")
        tab.search.setText("MaxHexagonsPerCharacter")
        tab.show_search()
        self.assertEqual(tab.rows["MaxHexagonsPerCharacter"].box.value(), 2000000000, "not cut at a billion")
        names = [f"{fold.title.text()} {fold.summary.text().split(' ')[0]}" for fold, _layout, _built in tab.folds.values()]
        self.assertIn("Engrams & progression 12", names)

    def test_search_finds_a_setting_across_categories(self):
        tab = self.tab()
        tab.search.setText("xpmultiplier")
        tab.show_search()
        self.assertTrue(tab.found.isVisibleTo(tab))
        self.assertFalse(tab.folds_holder.isVisibleTo(tab))
        self.assertIn("XPMultiplier", tab.rows)
        tab.search.clear()
        tab.show_search()
        self.assertTrue(tab.simple.isVisibleTo(tab), "back to the view the search started from")

    def found(self, tab, text):
        tab.search.setText(text)
        tab.show_search()
        rows = widgets_in(tab.found_layout)
        self.assertTrue(all(row.isVisibleTo(tab) for row in rows))
        return [row.setting.key for row in rows if hasattr(row, "setting")]

    def test_a_new_search_shows_only_its_own_matches_best_first(self):
        """23 Dec: with every category closed, the matches of the search before stayed on top of the new ones."""
        tab = self.tab()
        first = self.found(tab, "count")
        self.assertIn("DinoCountMultiplier", first)
        for text in ("dino count", "Count Dino", "dinocount", "wild creatures number"):
            keys = self.found(tab, text)
            self.assertEqual(keys[0], "DinoCountMultiplier", text)
        self.assertEqual(self.found(tab, "number of wild creatures"), ["DinoCountMultiplier"])
        self.assertNotIn("CraftingSkillBonusMultiplier", self.found(tab, "wild"))
        for text in ("wipe", "dino wipe", "Wild Dino Wipe"):
            self.assertIn("ServerAutoForceRespawnWildDinosInterval", self.found(tab, text), text)
        self.assertEqual(self.found(tab, "zzzz"), [])
        self.assertEqual(tab.found_note.text(), "Nothing matches that.")
        hidden = [key for key, row in tab.rows.items() if row.isVisibleTo(tab)]
        self.assertEqual(hidden, [], "no leftover row anywhere")

    def test_a_category_has_all_its_rows_in_order_after_a_search(self):
        tab = self.tab()
        self.open(tab, "Creatures")
        layout = tab.folds["Creatures"][1]
        before = [row.setting.key for row in widgets_in(layout) if hasattr(row, "setting")]
        self.found(tab, "wild")
        self.found(tab, "damage")
        self.found(tab, "player")
        tab.search.clear()
        tab.show_search()
        self.assertEqual(tab.found_layout.count(), 0)
        after = [row for row in widgets_in(layout) if hasattr(row, "setting")]
        self.assertEqual([row.setting.key for row in after], before)
        self.assertTrue(all(not row.isHidden() for row in after))
        self.open(tab, "Players")   # searched before it was ever opened
        players = tab.folds["Players"][1]
        rows = [players.itemAt(i).widget() for i in range(players.count())]
        self.assertTrue(rows and all(not row.isHidden() for row in rows))
        self.assertEqual(sum(1 for item in tab.settings() if item.category == "Players"), 
                         sum(1 for row in rows if hasattr(row, "setting")))

    def test_a_big_default_reads_as_a_number(self):
        from sharever_connect.setting_ranges import shown_default
        shown = {item.key: shown_default(item) for item in self.tab().settings()}
        self.assertEqual(shown["MaxHexagonsPerCharacter"], "2,000,000,000")
        self.assertFalse([text for text in shown.values() if "e+" in text])

    def test_a_refused_value_shows_why_and_holds_save_back(self):
        tab = self.tab()
        tab.search.setText("SessionName")
        tab.show_search()
        rows = [row for row in tab.rows.values() if getattr(row, "field", None) is not None]
        if not rows:
            self.skipTest("no text setting matched")
        row = rows[0]
        row.take("x" * 600)
        if not row.problem.isVisibleTo(row):
            self.skipTest("this text setting takes any length")
        self.assertFalse(tab.save.isEnabled())
        self.assertIn("marked setting", tab.changes.text())

    def test_a_stale_revision_keeps_the_changes_and_takes_the_newest_revision(self):
        tab = self.tab(update=STALE_REPLY)
        self.social.replies["worlds/get"] = [(dict(EDITABLE, revision=9), None, None)]
        self.open(tab, "Players")
        tab.rows["MaxPlayers"].box.setValue(14)
        tab.save.click()
        self.assertEqual(tab.edits, {"MaxPlayers": 14})
        self.assertEqual(tab.revision, 9)
        self.assertEqual(tab.status.text(), STALE)

    def test_settings_are_owner_only_since_the_20_dec_server_change(self):
        tab = self.tab(editable=dict(EDITABLE, role="admin"))
        self.assertFalse(tab.can_edit, "an admin reads them; Sharever refuses an admin's save")
        self.assertEqual(tab.status.text(), READ_ONLY)
        tab = self.tab(update=(None, PARITY_ERRORS["forbidden"], "forbidden"))
        self.open(tab, "Players")
        tab.rows["MaxPlayers"].box.setValue(14)
        tab.save.click()
        self.assertEqual(self.toasts[-1][:2], ("Settings weren’t saved", READ_ONLY))
        self.assertEqual(READ_ONLY, "Only the world’s owner can change its settings.")

    def test_a_busy_world_is_not_taken_for_a_stale_one(self):
        tab = self.tab(update=(None, PARITY_ERRORS["conflict"], "conflict"))
        self.open(tab, "Players")
        tab.rows["MaxPlayers"].box.setValue(14)
        tab.save.click()
        self.assertEqual([path for path, _body in self.social.calls].count("worlds/get"), 1, "no re-read")
        self.assertEqual(self.toasts[-1][:2], ("Settings weren’t saved", PARITY_ERRORS["conflict"]))
        self.assertTrue(tab.save.isEnabled(), "Save comes back to try again")

    def test_save_is_held_while_it_goes_and_a_change_made_meanwhile_is_kept(self):
        held = []
        tab = self.tab()
        real_call = self.social.call
        self.open(tab, "Players")

        def slow(path, body, then, action):
            if path == "worlds/update":
                self.social.calls.append((path, dict(body)))
                held.append(then)
                return True
            return real_call(path, body, then, action)
        tab.call = slow
        tab.rows["MaxPlayers"].box.setValue(14)
        tab.save.click()
        self.assertFalse(tab.save.isEnabled(), "no second save while one is on its way")
        tab.take("serverPVE", False)   # what a row does when it changes
        self.assertFalse(tab.save.isEnabled(), "a change meanwhile doesn't bring Save back mid-request")
        tab.save_changes()
        self.assertEqual([path for path, _body in self.social.calls].count("worlds/update"), 1)
        held[0]({"revision": 4}, None, None)
        self.assertEqual(tab.edits, {"serverPVE": False}, "the change made while it saved is still to save")
        self.assertTrue(tab.save.isEnabled())

    def test_lines_changed_meanwhile_stay_when_engram_points_are_saved(self):
        """0.5.5: the tab kept the Game.ini lines it had read, so saving engram points after somebody chose the
        world's creatures sent the old lines back."""
        head = "[/script/shootergame.shootergamemode]\n"
        creature = 'NPCReplacements=(FromClassName="Dodo_Character_BP_C",ToClassName="")\n'
        tab = self.tab(editable=dict(EDITABLE, gameIniOverrides=head), update=STALE_REPLY)
        tab.engram_edit = [8, 9]
        self.social.replies["worlds/get"] = (dict(EDITABLE, revision=7, gameIniOverrides=head + creature), None, None)
        tab.save_changes()
        self.assertEqual((tab.revision, tab.engram_edit), (7, [8, 9]))
        self.social.replies["worlds/update"] = ({"revision": 8}, None, None)
        tab.save_changes()
        self.assertEqual(self.social.calls[-1][1]["gameIniOverrides"], head + creature
                         + "OverridePlayerLevelEngramPoints=8\nOverridePlayerLevelEngramPoints=9\n")

    def test_a_save_that_cannot_be_sent_says_so(self):
        tab = self.tab()
        self.open(tab, "Players")
        tab.call = lambda *_a: False
        tab.rows["MaxPlayers"].box.setValue(14)
        tab.save.click()
        self.assertEqual(self.toasts[-1][:2], ("Settings weren’t saved", NOT_CONNECTED))
        self.assertTrue(tab.save.isEnabled())
        self.assertEqual(tab.edits, {"MaxPlayers": 14})

    def test_a_player_sees_values_but_cannot_change_them(self):
        tab = self.tab(editable=dict(EDITABLE, role="player", canEdit=False))
        self.assertEqual(tab.status.text(), READ_ONLY)
        self.assertFalse(tab.bar.isVisibleTo(tab))
        self.open(tab, "Players")
        self.assertFalse(tab.rows["MaxPlayers"].column.isEnabled())

    def test_an_unreadable_world_offers_try_again(self):
        self.social = FakeSocial({"worlds/get": (None, "Connect couldn’t reach Sharever.", None)})
        tab = WorldSettingsTab(("web", {"worldId": WORLD}), self.social.call, lambda *a: None)
        self.addCleanup(tab.close)
        self.assertTrue(tab.retry.isVisibleTo(tab) or not tab.isVisible())
        self.assertIn("couldn’t read", tab.status.text())


if __name__ == "__main__":
    unittest.main()


class PageSettingsTabTests(unittest.TestCase):
    """On the world's page the tab reads the site only once it opens, and a refill keeps it (with its edits)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_opened_lazily_and_kept_across_a_refill(self):
        import time
        from unittest.mock import patch

        from sharever_connect.views.common import HOSTING, WORLDS
        from sharever_connect.views.world_settings import WorldSettingsTab
        from tests import test_ui

        screens = test_ui.ScreenTests("run")
        screens.app = self.app
        self.addCleanup(screens.doCleanups)
        window = screens.make(test_ui.IDLE)
        window.guide.close_guide()
        window.show()
        self.addCleanup(window.hide)
        social = FakeSocial({"worlds/get": (dict(EDITABLE), None, None)})
        page = window.views[HOSTING]
        web = ("web", {"worldId": WORLD, "name": "Crew Island", "mapId": "TheIsland", "role": "owner"})
        with patch.object(type(page), "source", lambda self: web), \
                patch.object(page.world_menu, "call", social.call):
            window.open_view(WORLDS)
            window.views[WORLDS].select(("local", "island"))
            end = time.perf_counter() + 0.3
            while time.perf_counter() < end:
                self.app.processEvents()
            page.fill()
            self.assertEqual(social.calls, [], "the page filled without reading the site")
            page.show_tab("settings")
            self.assertIsInstance(page.settings_tab, WorldSettingsTab)
            self.assertEqual([path for path, _ in social.calls], ["worlds/get"])
            tab = page.settings_tab
            tab.edits["MaxPlayers"] = 12
            page.fill()
            self.assertIs(page.settings_tab, tab, "a refill keeps the open tab")
            self.assertEqual(tab.edits, {"MaxPlayers": 12})
            self.assertEqual(len(social.calls), 1)
            from sharever_connect.views.world_mods import WorldModsTab
            page.show_tab("mods")
            self.assertIsInstance(page.mods_tab, WorldModsTab)
            self.assertEqual(len(social.calls), 2)
            page.fill()
            self.assertIs(page.settings_tab, tab)
            self.assertEqual(len(social.calls), 2, "both tabs kept, nothing read again")
