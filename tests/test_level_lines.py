"""The highest character level and the tames' extra levels: two numbers on the board, four Game.ini lines in ARK."""
import re
import unittest

from sharever_connect import level_lines
from sharever_connect.level_lines import CHARACTER, SECTION, TAME, in_other, in_text, other_with, ramp, text_with
from sharever_connect.simple_settings import ROWS
from sharever_connect.views.settings_editor import REMOVED
from tests import test_world_settings_tab as world_tab

OTHER = "[" + SECTION + "]\nOverrideNamedEngramEntries=(EngramClassName=\"A\")\n; mine\n\n[Mod]\nKey=1\n"


def named(text, key):
    return re.findall(rf"^{key}=(.*)$", text, re.MULTILINE)


class LineTests(unittest.TestCase):
    def test_the_lines_of_a_world_that_was_played_with_them(self):
        """Ragnarok, 24 December: characters to 150 and tames +150, as the owner's world has them."""
        text = text_with("", {CHARACTER: 150, TAME: 150})
        self.assertEqual(named(text, "OverrideMaxExperiencePointsPlayer"), ["79973541"])
        self.assertEqual(named(text, "OverrideMaxExperiencePointsDino"), ["22240001"])
        players, tames = named(text, "LevelExperienceRampOverrides")
        self.assertEqual((players.count("ExperiencePointsForLevel"), tames.count("ExperiencePointsForLevel")), (264, 150))
        self.assertTrue(players.startswith("(ExperiencePointsForLevel[0]=5,ExperiencePointsForLevel[1]=20,"))
        self.assertTrue(players.endswith("ExperiencePointsForLevel[263]=79973540)"))
        self.assertTrue(tames.endswith("ExperiencePointsForLevel[149]=22240000)"))

    def test_every_level_costs_more_than_the_one_before(self):
        for key in level_lines.KEYS:
            numbers = ramp(key, 1000)
            self.assertTrue(all(a < b for a, b in zip(numbers, numbers[1:])), key)

    def test_what_is_written_is_read_back_and_the_rest_stays(self):
        for wanted in ({CHARACTER: 200}, {TAME: 120}, {CHARACTER: 30, TAME: 20}):
            text = text_with(OTHER, wanted)
            self.assertEqual(in_text(text), wanted)
            for line in OTHER.splitlines():
                self.assertIn(line, text)
            self.assertEqual(text_with(text, dict.fromkeys(wanted)).split(), OTHER.split())

    def test_tames_alone_keep_their_place_as_the_second_line(self):
        text = text_with("", {TAME: 120})
        players, tames = named(text, "LevelExperienceRampOverrides")
        self.assertEqual(level_lines.level_of(CHARACTER, players), 105)
        self.assertEqual(level_lines.level_of(TAME, tames), 120)

    def test_a_pasted_ramp_stays_until_its_own_number_changes(self):
        mine = "(" + ",".join(f"ExperiencePointsForLevel[{n}]={n + 1}" for n in range(174)) + ")"
        text = f"[{SECTION}]\nLevelExperienceRampOverrides={mine}\nOverrideMaxExperiencePointsPlayer=999\n"
        self.assertEqual(in_text(text), {CHARACTER: 60})
        after = text_with(text, {TAME: 100})
        self.assertEqual(named(after, "LevelExperienceRampOverrides")[0], mine)
        self.assertEqual(named(after, "OverrideMaxExperiencePointsPlayer"), ["999"])
        self.assertNotIn(mine, text_with(text, {CHARACTER: 61}))

    def test_a_drafts_lines(self):
        kept = ("Game.ini", SECTION, "ConfigOverrideItemMaxQuantity", "(x)")
        other = other_with((kept,), {CHARACTER: 150})
        self.assertEqual(in_other(other), {CHARACTER: 150})
        self.assertIs(other_with(other, {CHARACTER: 150}), other)
        self.assertEqual(other_with(other, {}), (kept,))
        self.assertEqual(level_lines.without(other), (kept,))


class TabTests(world_tab.WorldSettingsTabTests):
    locals().update({name: None for name in dir(world_tab.WorldSettingsTabTests) if name.startswith("test_")})

    def world(self, lines="", **settings):
        reply = dict(world_tab.EDITABLE, gameIniOverrides=lines)
        reply["settings"] = {**reply["settings"], **settings}
        return self.tab(reply)

    def row(self, tab, key):
        return next(row for row in tab.simple_rows if row.row.id == key)

    def sent(self):
        return next(body for path, body in reversed(self.social.calls) if path == "worlds/update")

    def test_a_level_is_saved_as_lines_and_never_as_a_setting(self):
        tab = self.world(OTHER)
        row = self.row(tab, CHARACTER)
        self.assertEqual(row.row.words(row.value), "Like official servers")
        row.box.setValue(150)
        self.assertEqual(row.row.words(row.value), "You can reach level 150")
        self.assertEqual(tab.change_count(), 1)
        tab.save.click()
        body = self.sent()
        self.assertNotIn("settings", body)
        self.assertEqual(body["gameIniOverrides"], text_with(OTHER, {CHARACTER: 150}))
        self.assertEqual((tab.edits, tab.base[CHARACTER], tab.game_ini), ({}, 150, body["gameIniOverrides"]))
        self.assertIn("1 setting changed", self.toasts[-1][1])
        self.assertEqual(self.row(tab, CHARACTER).value, 150)

    def test_back_to_arks_own_takes_the_lines_away(self):
        tab = self.world(text_with(OTHER, {CHARACTER: 150, TAME: 150}))
        self.assertEqual((self.row(tab, CHARACTER).value, self.row(tab, TAME).value), (150, 150))
        self.row(tab, TAME).put_back()
        self.assertIs(tab.edits[TAME], REMOVED)
        self.row(tab, CHARACTER).put_back()
        tab.save.click()
        self.assertEqual(self.sent()["gameIniOverrides"].split(), OTHER.split())
        self.assertNotIn(TAME, tab.base)

    def test_a_typed_limit_does_not_hold_the_level_back(self):
        tab = self.world(OverrideMaxExperiencePointsPlayer=1000)
        self.row(tab, CHARACTER).box.setValue(150)
        tab.save.click()
        self.assertEqual(self.sent()["settings"], {"OverrideMaxExperiencePointsPlayer": 79973541})

    def test_with_other_changes_and_engram_points_in_one_save(self):
        tab = self.world()
        self.row(tab, TAME).box.setValue(120)
        self.row(tab, "XPMultiplier").box.setValue(3)
        tab.engram_edit = [8, 9]
        tab.save_changes()
        body = self.sent()
        self.assertEqual(body["settings"], {"XPMultiplier": 3})
        self.assertEqual(in_text(body["gameIniOverrides"]), {TAME: 120})
        self.assertEqual(named(body["gameIniOverrides"], "OverridePlayerLevelEngramPoints"), ["8", "9"])

    def test_a_world_whose_lines_cannot_be_stored_shows_no_levels(self):
        tab = self.tab()   # the reply names no gameIniOverrides
        self.assertNotIn(CHARACTER, [row.row.id for row in tab.simple_rows])

    def test_the_search_finds_them(self):
        tab = self.world()
        for words in ("max level", "level cap", "character level"):
            tab.search_for(words)
            self.assertIn(CHARACTER, tab.rows, words)
        tab.search_for("extra levels")
        self.assertIn(TAME, tab.rows)
        tab.rows[TAME].box.setValue(1001)
        self.assertFalse(tab.save.isEnabled())

    def test_an_export_or_import_never_holds_the_made_up_keys(self):
        tab = self.world(text_with("", {CHARACTER: 150}))
        self.assertFalse([key for key, _value in tab.current_profile().settings if key.startswith("@")])

    def test_the_sliders_reach_what_is_set(self):
        for key in level_lines.KEYS:
            low, high = level_lines.LIMITS[key]
            self.assertGreaterEqual(ROWS[key].low, low)
            self.assertLessEqual(ROWS[key].high, high)


if __name__ == "__main__":
    unittest.main()
