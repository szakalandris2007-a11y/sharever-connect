"""The Simple view of a world's settings (0.5.6): what a row shows and what it writes, the paces, the names that read
straight, and that a Simple row and the full row of a setting always say the same."""
import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect import battleye, level_lines
from sharever_connect.ark_catalog import PRESETS, catalog, plain, typed_value
from sharever_connect.simple_settings import (COMFORT, GROUPS, PACES, POSITIVE, ROWS, hours, name_of, pace_of, pace_values,
                                              why_of)
from sharever_connect.views.settings_board import NOTHING_CHANGED, SettingsEditor
from sharever_connect.views.settings_editor import REMOVED
from tests import test_world_settings_tab as world_tab

ALL_ROWS = [row for _title, rows in GROUPS for one in rows for row in (one, *one.more)]


class RowTests(unittest.TestCase):
    def test_every_key_is_a_setting_the_site_takes(self):
        form = {item.key: item for item in catalog().form(None)}
        own = {**form, battleye.KEY: battleye.SETTING}
        for row in ALL_ROWS:
            for key, value in row.write(True if row.switch else row.normal).items():
                if key not in (*level_lines.KEYS, battleye.KEY):   # lines and a start option, never settings
                    self.assertIn(key, form, row.label)
                typed_value(catalog().setting(key), value)   # never refused
        for key in POSITIVE:
            self.assertEqual(form[key].type, "boolean", key)
        for row in ALL_ROWS:
            for part in row.parts if row.switch else ():
                self.assertEqual(typed_value(own[part.key], own[part.key].default), part.game, part.key)
                self.assertIs(part.is_on(None), part.is_on(part.game), part.key)

    def test_every_row_has_its_picture(self):
        from sharever_connect.theme import filled_name
        for row in ALL_ROWS:
            self.assertTrue(filled_name(row.icon), row.label)

    def test_what_a_row_writes_it_reads_back(self):
        for row in ALL_ROWS:
            for value in ((True, False) if row.switch else (row.low, row.normal, row.high, 3)):
                shown, together = row.read(row.write(value))
                self.assertTrue(together, row.label)
                if row.switch:
                    self.assertIs(shown, value, row.label)
                else:
                    self.assertAlmostEqual(shown / value, 1, 2, f"{row.label} {value}")

    def test_breeding_moves_its_four_parts_together(self):
        self.assertEqual(ROWS["breeding"].write(10), {
            "BabyMatureSpeedMultiplier": 10, "EggHatchSpeedMultiplier": 10, "MatingIntervalMultiplier": 0.1,
            "BabyCuddleIntervalMultiplier": 0.1})
        self.assertEqual(ROWS["breeding"].read({"BabyMatureSpeedMultiplier": 10.0}), (10, False), "parts set apart")
        self.assertEqual(ROWS["breeding"].read({}), (None, True))

    def test_a_level_is_shown_and_difficulty_is_stored(self):
        row = ROWS["OverrideOfficialDifficulty"]
        self.assertEqual(row.write(300), {"OverrideOfficialDifficulty": 10})
        self.assertEqual(row.read({"OverrideOfficialDifficulty": 5.0}), (150, True))
        self.assertGreaterEqual(row.spec(600).high, 600, "the slider reaches a level past its usual range")

    def test_nothing_set_says_what_the_game_does(self):
        for row in ALL_ROWS:
            if row.says is not None:
                self.assertTrue(row.words(row.read({})[0]), row.label)
                self.assertNotIn("None", row.words(row.read({})[0]))

    def test_times_read_like_times(self):
        self.assertEqual([hours(value) for value in (0.001, 0.333, 1, 5, 92.6)],
                         ["under a minute", "20 min", "1 hour", "5 hours", "3.9 days"])

    def test_paces(self):
        self.assertEqual(pace_of({}), 0)
        for index in range(len(PACES)):
            self.assertEqual(pace_of(pace_values(index)), index)
        self.assertIsNone(pace_of({"XPMultiplier": 7.5}))
        for name, index in (("relaxed", 1), ("boosted", 2)):   # New world's play styles of the same name
            for key, value in PRESETS[name][1].items():
                self.assertEqual(pace_values(index)[key], float(value))

    def test_a_dont_switch_reads_straight(self):
        setting = catalog().setting("bDisableDinoTaming")
        self.assertEqual(name_of(setting), "Taming allowed")
        self.assertEqual(why_of(setting, plain), "On by default. When off, players can't tame wild creatures.")
        for key in POSITIVE:
            game = "On by default. When off," if catalog().setting(key).default == "False" else "Off by default. When on,"
            self.assertTrue(why_of(catalog().setting(key), plain).startswith(game), key)


class BoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def editor(self, *args, **more):
        editor = SettingsEditor("TheIsland", *args, **more)
        self.addCleanup(editor.deleteLater)
        self.seen = []
        editor.changed.connect(self.seen.append)
        return editor

    def simple(self, board, name):
        return next(row for row in board.simple_rows if row.row.id == name)

    def test_a_simple_row_and_the_full_row_say_the_same(self):
        editor = self.editor({})
        full = editor.row(catalog().setting("XPMultiplier"))
        simple = self.simple(editor, "XPMultiplier")
        simple.box.setValue(4.0)
        self.assertEqual((full.box.value(), self.seen[-1]), (4.0, {"XPMultiplier": 4.0}))
        full.box.setValue(2.0)
        self.assertEqual((simple.value, simple.box.value(), simple.row.id), (2.0, 2.0, "XPMultiplier"))
        simple.reset.click()
        self.assertEqual(self.seen[-1], {})
        self.assertTrue(full.box.is_empty() and simple.box.is_empty())

    def test_a_flipped_switch_stores_the_games_own_value(self):
        editor = self.editor({})
        simple = self.simple(editor, "bDisableFriendlyFire")
        self.assertTrue(simple.toggle.isChecked(), "friendly fire is on in ARK")
        simple.toggle.setChecked(False)
        self.assertEqual(self.seen[-1], {"bDisableFriendlyFire": True})
        full = editor.row(catalog().setting("bDisableDinoTaming"))
        self.assertTrue(full.toggle.isChecked())
        full.toggle.setChecked(False)
        self.assertEqual(self.seen[-1]["bDisableDinoTaming"], True)

    def test_smooth_play_turns_on_every_comfort_tile_and_off_again(self):
        """Waking up at once, no level-up animation, buildings picked up at one press and so on: one press for all."""
        editor = self.editor({})
        smooth = self.simple(editor, "comfort")
        tiles = [self.simple(editor, row.id) for row in COMFORT]
        self.assertFalse(smooth.value or any(tile.value for tile in tiles), "none of it is ARK's own")
        smooth.toggle.setChecked(True)
        self.assertEqual(self.seen[-1], {
            "PreventSpawnAnimations": True, "bUseDinoLevelUpAnimations": False, "AlwaysAllowStructurePickup": True,
            "StructurePickupHoldDuration": 0.0, "bAllowUnlimitedRespecs": True, "AllowAnyoneBabyImprintCuddle": True})
        self.assertTrue(all(tile.value for tile in tiles))
        tiles[0].toggle.setChecked(False)
        self.assertFalse(smooth.toggle.isChecked(), "not everything any more")
        smooth.toggle.setChecked(True)
        smooth.toggle.setChecked(False)
        self.assertFalse(any(tile.value for tile in tiles))

    def test_a_press_anywhere_on_a_tile_turns_it(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        editor = self.editor({})
        editor.resize(1000, 800)
        tile = self.simple(editor, "PreventSpawnAnimations")
        QTest.mouseClick(tile, Qt.MouseButton.LeftButton, pos=QPoint(8, 8))
        self.assertEqual(self.seen[-1], {"PreventSpawnAnimations": True})
        QTest.mouseClick(tile, Qt.MouseButton.LeftButton, pos=QPoint(8, 8))
        self.assertFalse(tile.value)
        tile.set_editable(False)
        QTest.mouseClick(tile, Qt.MouseButton.LeftButton, pos=QPoint(8, 8))
        self.assertFalse(tile.value, "somebody else's world stays as it is")

    def test_the_words_people_use_find_the_comfort_settings(self):
        from sharever_connect.views.settings_editor import search_settings
        form = catalog().form("TheIsland")
        for words, key in (("respawn animation", "PreventSpawnAnimations"), ("wake up", "PreventSpawnAnimations"),
                           ("level up animation", "bUseDinoLevelUpAnimations"), ("fog", "DisableWeatherFog"),
                           ("pick up", "AlwaysAllowStructurePickup"), ("spoil", "GlobalSpoilingTimeMultiplier")):
            self.assertIn(key, [item.key for item in search_settings(form, words)[:4]], words)

    def test_a_pace_sets_its_rows_and_shows_as_chosen(self):
        editor = self.editor({})
        self.assertEqual([card.chosen for card in editor.pace_cards], [True, False, False])
        editor.pace_cards[1].action()
        self.assertEqual(self.seen[-1], pace_values(1))
        self.assertEqual([card.chosen for card in editor.pace_cards], [False, True, False])
        self.assertEqual(self.simple(editor, "breeding").box.value(), 5)

    def test_changed_lists_what_isnt_the_games_own_and_puts_it_back(self):
        editor = self.editor({"XPMultiplier": 7.5, "TamingSpeedMultiplier": 1.0}, removal="send")
        self.assertEqual(editor.views.tabs["changed"].text(), "Changed · 1")
        editor.show_view("changed")
        self.assertEqual([item.key for item in editor.changed_settings()], ["XPMultiplier"])
        self.assertTrue(editor.rows["XPMultiplier"].isVisibleTo(editor))
        editor.all_back.click()
        self.assertEqual(self.seen[-1], {"XPMultiplier": REMOVED})
        self.assertEqual(editor.rows["XPMultiplier"].box.text(), "")
        fresh = self.editor({})
        fresh.show_view("changed")
        self.assertEqual(fresh.found_note.text(), NOTHING_CHANGED)
        self.assertTrue(fresh.all_back.isHidden())

    def test_a_refused_number_says_why_and_is_not_kept(self):
        editor = self.editor({})
        row = self.simple(editor, "breeding")
        row.box.setValue(0)
        self.assertFalse(row.problem.isHidden())
        self.assertEqual(editor.edits, {})


class WorldTabTests(world_tab.WorldSettingsTabTests):
    locals().update({name: None for name in dir(world_tab.WorldSettingsTabTests) if name.startswith("test_")})

    def test_a_save_and_discard_keep_what_is_open(self):
        tab = self.tab()
        fold = self.open(tab, "Players")
        row = tab.rows["MaxPlayers"]
        row.box.setValue(12)
        tab.save.click()
        self.assertIs(tab.rows["MaxPlayers"], row, "the same row, not a new one")
        self.assertTrue(fold.expanded and row.mark.isHidden())
        row.box.setValue(20)
        tab.discard.click()
        self.assertEqual((row.box.value(), tab.edits, tab.changes.text()), (12, {}, ""))

    def test_a_refused_simple_number_holds_save_back(self):
        tab = self.tab()
        row = next(row for row in tab.simple_rows if row.row.id == "breeding")
        row.box.setValue(0)
        self.assertFalse(tab.save.isEnabled())

    def test_a_player_sees_the_simple_view_but_cannot_change_it(self):
        tab = self.tab(editable=dict(world_tab.EDITABLE, role="player", canEdit=False))
        self.assertTrue(tab.simple.isVisibleTo(tab))
        self.assertFalse(any(row.column.isEnabled() for row in tab.simple_rows))
        tab.pace_cards[2].action()
        self.assertEqual(tab.edits, {})


if __name__ == "__main__":
    unittest.main()
