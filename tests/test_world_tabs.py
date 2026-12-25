"""Worlds step 1 (plan rev35): the world page's five tabs, read only, and its header from the state model."""
import unittest

from sharever_connect import world_state
from sharever_connect.ark_catalog import catalog
from sharever_connect.views import world_tabs
from sharever_connect.world_truth import WorldTruth

GUS = """[ServerSettings]
XPMultiplier=2.0
serverPVE=True
ShowMapPlayerLocation=False
[/Script/Engine.GameSession]
MaxPlayers=10
"""
GAME = """[/script/shootergame.shootergamemode]
MatingIntervalMultiplier=0.5
"""


class PureTests(unittest.TestCase):
    def test_ini_values_fold_case_and_keep_the_first_line(self):
        found = world_tabs.ini_values("[ServerSettings]\nXPMultiplier=2\nxpmultiplier=9\n; x=1\n")
        self.assertEqual(found, {("serversettings", "xpmultiplier"): "2"})

    def test_quick_settings_show_this_pcs_values_and_the_games_default(self):
        parts = dict(world_tabs.quick_rows({"GameUserSettings.ini": GUS, "Game.ini": GAME}))
        self.assertEqual(list(parts), ["Progress", "Breeding", "World", "Players and rules", "Items and carrying"])
        rows = {name: (value, changed, default) for name, value, changed, default in
                [row for part in parts.values() for row in part]}
        self.assertEqual(rows["Experience"], ("2×", True, "Game default: 1×"))
        self.assertEqual(rows["Taming speed"], ("1×", False, "Game default: 1×"), "a missing line is the default")
        self.assertEqual(rows["Time between matings"][:2], ("0.5×", True))
        self.assertEqual(rows["PvE"][:2], ("On", True))
        self.assertEqual(rows["Your position on the map"][:2], ("Off", True))
        self.assertEqual(rows["Max players"][:2], ("10", True))
        self.assertEqual(rows["Stack size"], ("1×", False, "Game default: 1×"))
        self.assertEqual(rows["Player level-up: Weight"], ("1×", False, "Game default: 1×"),
                         "a blank per-stat multiplier is the game's 1x, not 'Not on this PC'")

    def test_a_file_not_on_this_pc_is_never_shown_as_defaults(self):
        parts = world_tabs.quick_rows({"GameUserSettings.ini": GUS, "Game.ini": None})
        breeding = dict(parts)["Breeding"]
        self.assertTrue(all(value == "Not on this PC" for _name, value, _changed, _default in breeding))

    def test_every_quick_setting_is_in_the_catalog(self):
        shipped = catalog()
        self.assertEqual(sum(len(rows) for _part, rows in shipped.quick_parts()), 16)

    def test_mods_in_load_order_with_their_names(self):
        rows = world_tabs.mod_rows(("local", None), [("731604991", "Structures Plus"), ("1404697612", None)])
        self.assertEqual(rows, [(1, "Structures Plus", "Workshop item 731604991"),
                                (2, "Mod 1404697612", "Workshop item 1404697612")])
        web = ("web", {"modIds": ["5", 6, "x"], "modsCount": 3})
        self.assertEqual([row[1] for row in world_tabs.mod_rows(web, [])], ["Mod 5", "Mod 6"])
        self.assertEqual(WorldTruth(None, {"modsCount": 4}).mods, 4)

    def test_people_shows_only_what_connect_knows(self):
        web = ("web", {"role": "admin", "ownerName": "Bence", "crewName": "Island Crew", "status": "running",
                       "hostName": "Bence", "players": 2, "maxPlayers": 10})
        self.assertEqual(world_tabs.people_rows(web),
                         [("Owner", "Bence"), ("Your role", "Can kick and ban"), ("Crew", "Island Crew"),
                          ("Host", "Bence’s PC"), ("Playing now", "2 of 10")])
        self.assertEqual(world_tabs.people_rows(("web", {"role": "owner"})),
                         [("Owner", "You"), ("Your role", "Owner")])
        self.assertEqual(world_tabs.people_rows(("local", None)), [])

    def test_a_local_cards_word_becomes_a_state(self):
        for word, state in (("", world_state.READY), ("Running", world_state.RUNNING_HERE),
                            ("Starting", world_state.STARTING), ("Saving and stopping", world_state.STOPPING),
                            ("Needs attention", world_state.ATTENTION)):
            self.assertEqual(world_state.state_of(world_tabs.facts_for(("local", None), word)), state, word)

    def test_every_tone_is_one_the_pill_draws(self):
        from sharever_connect.components import TONES
        self.assertEqual(set(world_state.TONES.values()) - set(TONES), set())

    def test_the_read_only_notes_say_so_plainly(self):
        for text in (world_tabs.SETTINGS_READ_ONLY, world_tabs.MODS_READ_ONLY, world_tabs.PEOPLE_READ_ONLY):
            self.assertIn("from Connect yet", text)


if __name__ == "__main__":
    unittest.main()
