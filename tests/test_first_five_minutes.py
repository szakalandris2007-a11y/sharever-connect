"""What a player would find in the first five minutes on his own data (25 Dec): a default that isn't the game's, a
list that is open by itself, a switch that shows what doesn't happen, an empty list that says why wrongly, and a
search that doesn't know Connect's own parts. Each of these once failed."""

import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from sharever_connect import setting_ranges, workshop_search
from sharever_connect.ark_catalog import catalog
from sharever_connect.ark_profiles import setting_changed
from sharever_connect.mods_api import Settings
from sharever_connect.player_history import PlayerHistory
from sharever_connect.save_mods import Mod, ModSet
from sharever_connect.views import create_world, help as help_view, quick_world, world_tabs
from tests import test_b27_pick, test_mods_community, test_ui
from tests.test_go_back import fake

STATS = {"PerLevelStatsMultiplier_DinoTamed[0]": 0.2, "PerLevelStatsMultiplier_DinoTamed[8]": 0.17,
         "PerLevelStatsMultiplier_DinoTamed_Add[0]": 0.14, "PerLevelStatsMultiplier_DinoTamed_Add[8]": 0.14,
         "PerLevelStatsMultiplier_DinoTamed_Affinity[0]": 0.44, "PerLevelStatsMultiplier_DinoTamed_Affinity[8]": 0.44}
OUT = "Not in this profile. A new world gets it on."
RATES = "[ServerSettings]\nXPMultiplier=3.0\n"


class GameDefaults(unittest.TestCase):
    def test_a_tames_health_and_damage_have_arks_own_defaults_everywhere(self):
        for key, value in STATS.items():
            with self.subTest(key):
                setting = catalog().setting(key)
                self.assertEqual(setting_ranges.placeholder(setting), f"Game default: {value:g}")
                self.assertEqual(setting_ranges.shown_default(setting), f"{value:g}×")
                self.assertEqual(setting_ranges.spec_for(setting).mark, value, "the slider's mark")
                self.assertFalse(setting_changed(setting, str(value)))
                self.assertTrue(setting_changed(setting, "1.0"), "1 is not the game's own here")

    def test_every_other_stat_a_level_adds_is_one(self):
        for key, setting in catalog().settings.items():
            if key.startswith("PerLevelStatsMultiplier_") and key not in STATS:
                self.assertEqual(setting_ranges.default_number(setting), 1.0, key)

    def test_the_starting_stats_the_game_never_raises_say_so(self):
        for index in range(12):
            setting = catalog().setting(f"PlayerBaseStatMultipliers[{index}]")
            fixed = index in (6, 8, 9, 10, 11)
            self.assertEqual(setting_ranges.default_number(setting), 0.0 if fixed else 1.0, setting.key)
            self.assertEqual(setting_ranges.value_hint(setting, 2.0), "The game doesn’t change this one" if fixed else "")

    def test_no_default_names_another_game(self):
        for key, setting in catalog().settings.items():
            self.assertNotIn("ASA", setting.default or "", key)
            self.assertNotIn("(ASE)", setting_ranges.help_without_default(setting.help), key)

    def test_a_worlds_row_and_use_in_a_world_go_by_it(self):
        from sharever_connect.profile_in_world import plan
        key = "PerLevelStatsMultiplier_DinoTamed[0]"
        setting = catalog().setting(key)
        self.assertEqual(world_tabs.setting_value(setting, {setting.file: ""}), ("0.2×", False))
        game = f"[{setting.section}]\n{key}=0.4\n"
        self.assertEqual(plan("", game, {"mapId": "Ragnarok"}).changes, ((setting.label, 0.2, 0.4),))


class BackupMods(unittest.TestCase):
    def setUp(self):
        self.addCleanup(workshop_search._titles.clear)
        workshop_search._titles.clear()

    def dialog(self):
        from sharever_connect.views.worlds import BackupsDialog
        mods = ModSet("Ragnarok", (Mod("1681125667", "Primal_Fear_EXTS", None, True), Mod("731604991", "SP", None, True)))
        now = datetime.now(UTC)
        items = [replace(fake(seq, "automatic", now - timedelta(minutes=9 - seq)), mods=mods) for seq in (9, 8, 7)]
        hosting = SimpleNamespace(snapshots=lambda key: items, busy=False, active=lambda: False)
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        reads = []   # the saves are read off the UI thread: they arrive once the window shows
        with mock.patch("sharever_connect.background.read_later",
                        lambda o, k, work, done, failed=None: reads.append(lambda: done(work()))), \
                mock.patch("sharever_connect.views.worlds.world_owner", return_value=True), \
                mock.patch("sharever_connect.views.worlds.backup_blocked_reason", return_value=""):
            dialog = BackupsDialog(parent, SimpleNamespace(hosting=hosting), test_ui.WORLD_LIST[0])
            self.addCleanup(dialog.deleteLater)
            QWidget.show(dialog)
            while reads:
                reads.pop(0)()
        return dialog

    def test_each_saves_mods_are_closed_until_pressed(self):
        dialog = self.dialog()
        lists = dialog.findChildren(QWidget, "saveMods")
        self.assertEqual([listing.isVisibleTo(dialog) for listing in lists], [False] * 3)
        from sharever_connect.views.worlds import LOADING_BACKUPS
        still = [words for words in dialog.findChildren(QLabel) if words.text() == LOADING_BACKUPS and words.isVisible()]
        self.assertEqual(still, [], "the loading line is gone as soon as the saves are there, not over the first row")
        chip = next(b for b in dialog.findChildren(QPushButton) if b.text() == "2 mods")
        chip.click()
        self.assertEqual([listing.isVisibleTo(dialog) for listing in lists], [True, False, False])

    def test_they_have_their_workshop_names(self):
        workshop_search.label_titles([{"id": "1681125667", "label": "Primal Fear Extinction Expansion"},
                                      {"id": "731604991", "label": "Workshop mod 731604991"}])
        words = [w.text() for w in self.dialog().findChildren(QLabel)]
        self.assertIn("Primal Fear Extinction Expansion", words)
        self.assertNotIn("Primal_Fear_EXTS", words)
        self.assertIn("SP", words, "no better name is known: the folder's own")
        workshop_search.remember_titles({"1681125667": "From Steam"})
        workshop_search.label_titles([{"id": "1681125667", "label": "An older label"}])
        self.assertEqual(workshop_search.known_title("1681125667"), "From Steam")

    def test_a_worlds_tooltip_and_a_new_note_take_them_too(self):
        import uuid
        from sharever_connect import save_mods
        from sharever_connect.hosting_panel import HostingJobs
        workshop_search.remember_titles({"1681125667": "Primal Fear Extinction Expansion"})
        world = SimpleNamespace(studio=True, install="x", key=uuid.uuid4().hex, map="Ragnarok")
        with mock.patch("sharever_connect.ark_studio.mod_name", return_value="Primal_Fear_EXTS"), \
                mock.patch("sharever_connect.ark_studio.world_mods", return_value=["1681125667"]):
            self.assertEqual(HostingJobs.world_mods(None, world), [("1681125667", "Primal Fear Extinction Expansion")])
        self.assertEqual(save_mods.name_of(Mod("1681125667", "Primal_Fear_EXTS", None, True)),
                         "Primal Fear Extinction Expansion")


class ProfileSwitches(unittest.TestCase):
    def card(self, ini=RATES):
        from sharever_connect.views.mods_kinds import SettingsCard
        card = SettingsCard("world", Settings(ini=ini, map_id="Ragnarok"), editable=True)
        self.addCleanup(card.deleteLater)
        return card

    def words(self, card, key="serverPVE"):
        return card.switches.rows[key.casefold()].detail.text()

    def test_what_the_profile_doesnt_name_says_what_a_new_world_gets(self):
        card = self.card()
        for key in ("serverPVE", "AllowSharedConnections"):
            self.assertTrue(card.switches.toggles[key].isChecked())
            self.assertEqual(self.words(card, key), OUT)
        self.assertNotIn("serverPVE", card.value().ini)

    def test_pvp_can_be_chosen_with_one_press(self):
        card = self.card()
        card.switches.toggles["serverPVE"].click()
        self.assertIn("serverPVE=False", card.value().ini)
        self.assertEqual(self.words(card), create_world.PVE_TEXT)
        self.assertTrue(card.switches.set_it["serverPVE"].isHidden())
        card.switches.toggles["serverPVE"].click()
        self.assertNotIn("serverPVE", card.value().ini)
        self.assertEqual(self.words(card), OUT)

    def test_set_it_puts_the_value_in(self):
        card = self.card()
        card.switches.set_it["serverPVE"].click()
        self.assertIn("serverPVE=True", card.value().ini)
        self.assertEqual(self.words(card), create_world.PVE_TEXT)
        self.assertTrue(card.switches.toggles["serverPVE"].isChecked())

    def test_a_named_one_says_what_it_does(self):
        card = self.card(RATES + "serverPVE=False\n")
        self.assertFalse(card.switches.toggles["serverPVE"].isChecked())
        self.assertEqual(self.words(card), create_world.PVE_TEXT)
        self.assertEqual(self.words(card, "AllowSharedConnections"), OUT)


class NewWorldSwitches(test_b27_pick.PickCase):
    def words(self, key="serverPVE"):
        return self.view.switch_rows[key.casefold()].detail.text()

    def test_new_world_says_the_same_as_the_profiles_page(self):
        self.assertEqual(self.words(), create_world.PVE_TEXT)
        self.use(self.rates())
        self.assertTrue(self.view.pve.isChecked(), "what is created stays as it was")
        self.assertEqual((self.words(), self.words("AllowSharedConnections")), (OUT, OUT))
        self.view.pve.click()
        self.assertEqual(self.words(), create_world.PVE_TEXT, "the player's own choice now")
        self.view.pve.click()
        self.view.remove_pick()
        self.assertEqual(self.words(), create_world.PVE_TEXT)
        self.undo()
        self.assertEqual(self.words(), OUT)

    def test_a_profile_that_names_pve_and_a_reset(self):
        self.use(self.world())
        self.assertFalse(self.view.pve.isChecked())
        self.assertEqual((self.words(), self.words("AllowSharedConnections")), (create_world.PVE_TEXT, OUT))
        self.view.reset()
        self.assertEqual(self.words("AllowSharedConnections"), create_world.FAMILY_TEXT)

    def test_the_short_sheet_says_it_too(self):
        rates, world = self.rates(), self.world()
        for made, words in ((rates, "PvE and Steam Family Sharing aren’t in it: a new world gets them on."),
                            (world, "Steam Family Sharing isn’t in it: a new world gets it on.")):
            sheet = quick_world.QuickWorld(None, self.view, self.api.get(made.id))
            self.addCleanup(sheet.deleteLater)
            self.assertIn(words, sheet.detail.text())
        sheet = quick_world.QuickWorld(None, self.view, self.api.get(self.mod_list().id))
        self.addCleanup(sheet.deleteLater)
        self.assertNotIn("PvE", sheet.detail.text())


class PlayedBefore(unittest.TestCase):
    ANNA = {"steamId": "76561190000000001", "name": "Anna"}

    def players(self, saves, history=None, playing=()):
        from sharever_connect.views.world_players import WorldPlayers
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        kept = PlayerHistory(Path(folder.name) / "players-seen.json")
        for when, player in history or ():
            kept.seen("island", [player], now=when)
        host = SimpleNamespace(admin=lambda command, done: done(list(playing), "") or True) if playing else None
        with mock.patch("sharever_connect.background.read_later", lambda o, k, work, done, failed=None: done(work())):
            widget = WorldPlayers(host, kept, "island", bool(playing), lambda *a: None,
                                  saves=None if saves is None else lambda: saves)
        self.addCleanup(widget.close)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the rows shown before the saves were read
        return widget

    def saves(self):
        now = datetime.now(UTC)
        return [fake(3, "automatic", now - timedelta(hours=2), players=("Béla", "Anna")),
                fake(2, "automatic", now - timedelta(hours=3), players=("Béla", "Cili")), fake(1, "stop", now)]

    def test_who_a_save_notes_has_played_before(self):
        widget = self.players(self.saves())
        self.assertEqual([name for _sid, name, _when in widget.before()], ["Béla", "Anna", "Cili"])
        words = [w.text() for w in widget.findChildren(QLabel)]
        self.assertIn("2 h ago", words)
        self.assertNotIn("Nobody yet. Players show up here after a save made while they play on this PC.", words)
        self.assertEqual([b.text() for b in widget.findChildren(QPushButton)], [], "no Ban without a Steam ID")

    def test_one_person_is_one_row_and_never_both_here_and_playing(self):
        widget = self.players(self.saves(), history=[(100, self.ANNA)])
        rows = {name: (sid, when) for sid, name, when in widget.before()}
        self.assertEqual(len(widget.before()), 3)
        self.assertEqual(rows["Anna"][0], self.ANNA["steamId"])
        self.assertGreater(rows["Anna"][1], 100, "the newer of the two")
        widget = self.players(self.saves(), playing=(self.ANNA,))
        self.assertEqual([name for _sid, name, _when in widget.before()], ["Béla", "Cili"])

    def test_an_empty_one_is_left_out(self):
        self.assertTrue(self.players([]).before_frame.isHidden(), "nobody yet: no card that says so")


class Lists(QObject):
    changed = Signal()

    def __init__(self, numbers, looked=True, game=None):
        super().__init__()
        self.lists = {} if numbers is None else {"w": (tuple(numbers), 0.0)}
        self.looked, self.game, self.checked_wall, self.through_steam = looked, game, {"w": 1.0}, False

    def server(self, _world_id):
        return None

    world = server


class ModsWithoutArk(unittest.TestCase):
    def line(self, *args, **kwargs):
        from sharever_connect.views.mods import ModsPanel
        self.model = Lists(*args, **kwargs)
        panel = ModsPanel(SimpleNamespace(client_mods=self.model), "w", "Ragnarok")
        self.addCleanup(panel.deleteLater)
        return panel.header.text()

    def test_a_pc_without_ark_never_says_the_world_has_no_mods(self):
        self.assertEqual(self.line("123456"), "6 mods · ARK wasn’t found on this PC")
        self.assertEqual(self.line("1"), "1 mod · ARK wasn’t found on this PC")

    def test_a_row_has_the_name_from_the_worlds_list_until_steam_answers(self):
        from sharever_connect.views.mods import ModsPanel
        self.addCleanup(workshop_search._titles.clear)
        workshop_search.label_titles([{"id": "839162288", "label": "Primal Fear"}])
        self.line("1")
        panel = ModsPanel(SimpleNamespace(client_mods=self.model), "w", "Ragnarok")
        self.addCleanup(panel.deleteLater)
        for number in ("839162288", "1"):
            panel._row(number, "")
        self.assertEqual([panel.rows[number][0].text() for number in ("839162288", "1")],
                         ["Primal Fear · 839162288", "Workshop item · 1"])

    def test_before_the_first_look_and_with_no_mods(self):
        self.assertEqual(self.line("12", looked=False), "2 mods · not checked yet")
        self.assertRegex(self.line(""), "^This world uses no mods")
        self.assertIn("reading the list", self.line(None))


class Search(unittest.TestCase):
    def test_connects_newer_parts_are_found(self):
        for typed, title in (("creatures", "Choose a world’s creatures"), ("dino", "Choose a world’s creatures"),
                             ("respawn", "Respawn wild creatures"), ("memory", "Free up memory"),
                             ("admin", "Admins of a world"), ("how do I become admin", "Admins of a world")):
            self.assertEqual((help_view.in_app(typed) or [("",)])[0][0], title, typed)

    def test_your_own_lists_are_read_by_the_first_search(self):
        from sharever_connect.overlays import SearchDrop
        from sharever_connect.views.common import MODS, WORLDS
        asked = []
        model = SimpleNamespace(lists={"mine": None}, load=asked.append)
        drop = SimpleNamespace(followed=[], look_again=None, window_=SimpleNamespace(
            ctx=SimpleNamespace(hosting=None), views={WORLDS: None, MODS: SimpleNamespace(model=model)}))
        SearchDrop.follow(drop)
        self.assertEqual(asked, ["mine"])
        model.lists["mine"] = ()
        SearchDrop.follow(drop)
        self.assertEqual(asked, ["mine"], "once they are here nothing is asked")


class CommunityOrder(unittest.TestCase):
    def test_the_longest_order_is_shown_whole(self):
        from sharever_connect.components import apply_theme
        from sharever_connect.views.mods_community import SORTS, SortSelect
        apply_theme(test_mods_community.APP)
        page = QWidget()
        self.addCleanup(page.deleteLater)
        sort = SortSelect(page)
        for key, words in SORTS:
            sort.addItem(words, key)
        page.show()
        sort.adjustSize()
        for index in range(sort.count()):
            sort.setCurrentIndex(index)
            self.assertEqual(sort.shown_text(), sort.currentText())


if __name__ == "__main__":
    unittest.main()
