"""build26 (23 Dec, the owner: "when these are at 0, is there no cap, or a cap of 0?"): a number nobody set is an empty
field, never a 0; emptying a field takes the setting back to not set; a typed value that means something else in
the game says so in visible words; engram points per level are one Game.ini line per level, never one number."""
import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect.ark_catalog import (ENGRAM_KEY, catalog, engram_in_text, engram_lines, text_with_engram,
                                          typed_settings, typed_value)
from sharever_connect.ark_studio_config import overlay, render
from sharever_connect.preparation_io import PrepareError
from sharever_connect.setting_ranges import value_hint
from sharever_connect.social import SocialClient, SocialError
from sharever_connect.social_qt import PARITY_ERRORS, call_code, message
from sharever_connect.views import world_settings
from sharever_connect.views.settings_editor import (CANT_EMPTY, ENGRAM_CATEGORY, NEEDS_UPDATE, REMOVED, EngramRow,
                                                    NumberBox, SettingEditRow, SettingsEditor, grey_words_fit,
                                                    start_value)
from sharever_connect.views.world_settings import NO_LINES_YET, WorldSettingsTab
from tests.fake_parity_server import FakeParityServer

WORLD = "6f1c3f8e-0000-4000-8000-000000000001"
SECTION = "[/script/shootergame.shootergamemode]"
CAPS = ("OverrideMaxExperiencePointsDino", "OverrideMaxExperiencePointsPlayer")


def discard(widget):
    widget.hide()
    widget.deleteLater()


class Qt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def row(self, key, base=None, current=None):
        base = base or {}
        setting = catalog().setting(key)
        row = SettingEditRow(setting, start_value(setting, base), current, None, unset=key not in base)
        self.addCleanup(discard, row)
        seen = []
        row.edited.connect(lambda k, value: seen.append((k, value)))
        return row, seen

    def type(self, row, text):
        """What typing ``text`` and pressing Enter does."""
        row.box.setText(text)
        row.box.editingFinished.emit()


class UnsetNumberTests(Qt):
    def test_an_untouched_whole_number_shows_grey_words_and_sends_nothing(self):
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        seen = []
        editor.changed.connect(seen.append)
        editor.open_category(ENGRAM_CATEGORY)
        for key in CAPS:
            row = editor.rows[key]
            self.assertIsInstance(row.box, NumberBox)
            self.assertEqual(row.box.text(), "", "never a 0")
            self.assertEqual(row.box.placeholderText(), "No cap · game default")
            self.assertEqual(row.note.text(), "Empty: no cap (game default)")
            self.assertTrue(row.mark.isHidden() and row.hint.isHidden() and row.problem.isHidden())
        self.assertEqual(seen, [])
        self.assertEqual(editor.edits, {})

    def test_every_unset_number_in_the_catalog_starts_empty_with_its_default_in_grey(self):
        for setting in catalog().form("Ragnarok"):
            if setting.type not in ("integer", "float"):
                continue
            row, seen = self.row(setting.key)
            self.assertEqual(row.box.text(), "", setting.key)
            self.assertTrue(row.box.placeholderText().startswith(("Game default", "No cap")), setting.key)
            self.assertTrue(grey_words_fit(row.box.placeholderText(), row.box.width()),
                            f"{setting.key}: the grey words fit the field")
            row.reset_value()
            self.assertEqual((row.box.text(), seen), ("", [(setting.key, None)]), setting.key)
        row, _seen = self.row("AutoSavePeriodMinutes")
        self.assertEqual(row.box.placeholderText(), "Game default: 15")
        row, _seen = self.row("TheMaxStructuresInRange")
        self.assertEqual(row.box.placeholderText(), "Game default: 10500")
        row, _seen = self.row("MaxHexagonsPerCharacter")
        self.assertEqual(row.box.placeholderText(), "Game default", "too long for the field: the line under it says")
        self.assertIn("2,000,000,000", row.default_line.text())   # 0.5.1: a readable number
        row, _seen = self.row("MaxAlliancesPerTribe")
        self.assertEqual((row.box.placeholderText(), row.note.text()),
                         ("Game default", "Empty: not set (game default)"))

    def test_a_value_the_world_holds_shows_as_it_is(self):
        row, _seen = self.row("MaxPersonalTamedDinos", {"MaxPersonalTamedDinos": 0})
        self.assertEqual(row.box.text(), "0")
        self.assertEqual(row.hint.text(), "No limit")
        self.assertFalse(row.hint.isHidden())

    def test_emptying_goes_back_to_not_set(self):
        row, seen = self.row("MaxAlliancesPerTribe")
        self.type(row, "5")
        self.assertEqual(seen[-1], ("MaxAlliancesPerTribe", 5))
        self.assertFalse(row.mark.isHidden())
        self.type(row, "")
        self.assertEqual(seen[-1], ("MaxAlliancesPerTribe", None), "nothing to send")
        self.assertTrue(row.mark.isHidden() and row.reset.isHidden())
        self.assertEqual(row.box.text(), "")

    def test_moving_a_value_and_putting_it_back_never_sends_a_zero(self):
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        seen = []
        editor.changed.connect(seen.append)
        editor.open_category("Taming")
        row = editor.rows["MaxPersonalTamedDinos"]   # a slider from 0, the game's default 0
        row.slider.setValue(row.spec.to_position(200))
        self.assertEqual(seen[-1], {"MaxPersonalTamedDinos": 200})
        row.slider.setValue(row.spec.to_position(0))
        self.assertEqual(seen[-1], {}, "back at the game's default: nothing is sent")
        row.reset_value()
        self.assertEqual(row.box.text(), "")

    def test_in_new_world_emptying_a_play_styles_value_sends_the_game_default(self):
        # worlds/create has nothing stored to take away (it ignores nulls): the default goes in its place.
        row, seen = self.row("MaxPlayers", {"MaxPlayers": 10})
        self.type(row, "")
        self.assertEqual(seen[-1], ("MaxPlayers", 70))
        self.assertIn("game default", row.hint.text())
        self.assertFalse(row.mark.isHidden())
        row, seen = self.row("MaxAlliancesPerTribe", {"MaxAlliancesPerTribe": 3})
        self.type(row, "")
        self.assertEqual(seen[-1], ("MaxAlliancesPerTribe", None))
        self.assertEqual((row.box.text(), row.hint.text()), ("3", CANT_EMPTY))

    def test_the_world_tab_sends_nothing_for_fields_nobody_touched(self):
        calls = []

        def call(path, body, then, _action):
            calls.append((path, dict(body)))
            then({"worldId": WORLD, "name": "Rex", "mapId": "TheIsland", "revision": 3, "role": "owner",
                  "canEdit": True, "settings": {"MaxPlayers": 10}} if path == "worlds/get" else {"revision": 4},
                 None, None)
            return True

        tab = WorldSettingsTab(("web", {"worldId": WORLD, "mapId": "TheIsland"}), call, lambda *a: None)
        self.addCleanup(tab.close)
        tab.fill_category(ENGRAM_CATEGORY)
        tab.fill_category("Players")
        for key in CAPS:
            self.assertEqual(tab.rows[key].box.text(), "")
        self.assertEqual(tab.rows["MaxPlayers"].box.text(), "10")
        cap = tab.rows[CAPS[0]]
        cap.box.setValue(5000)
        cap.box.setValue(None)
        self.assertEqual(tab.edits, {})
        self.assertFalse(tab.save.isEnabled())
        cap.box.setValue(0)
        self.assertEqual(cap.problem.text(), "Use at least 1, or leave empty for no cap.")
        self.assertEqual(tab.edits, {}, "a cap of 0 is never kept")
        self.assertFalse(tab.save.isEnabled())


class HintTests(Qt):
    HINTS = {
        "MaxPersonalTamedDinos": (0, "No limit"),
        "MaxNumberOfPlayersInTribe": (0, "No limit"),
        "PlayerBaseStatMultipliers[0]": (0, "The game uses 1×. Use 0.01 to nearly turn off"),
        "PlayerBaseStatMultipliers[11]": (0, "The game uses 1×. Use 0.01 to nearly turn off"),
        "PerLevelStatsMultiplier_Player[7]": (0, "The game uses 1×. Use 0.01 to nearly turn off"),
        "PerLevelStatsMultiplier_DinoTamed[0]": (0, "The game uses 1×. Use 0.01 to nearly turn off"),
        "PerLevelStatsMultiplier_DinoWild[8]": (0, "The game uses 1×. Use 0.01 to nearly turn off"),
        "TributeDinoExpirationSeconds": (0, "Game default"),
        "TributeItemExpirationSeconds": (0, "Game default"),
        "OverrideOfficialDifficulty": (0, "Off"),
        "ServerAutoForceRespawnWildDinosInterval": (0, "Off"),
        "AutoDestroyOldStructuresMultiplier": (0, "Off"),
        "StructureDamageRepairCooldown": (0, "No cooldown"),
        "StructurePickupHoldDuration": (0, "Instant"),
        "BabyImprintingStatScaleMultiplier": (0, "Imprinting has no effect"),
        "MaxStructuresToProcess": (0, "All"),
        "VolcanoIntensity": (0.2, "0.25 or more; 0.5 or more in multiplayer"),
        "VolcanoInterval": (0, "Game default"),
        "ChatLogFileSplitIntervalSeconds": (30, "The game raises this to 45"),
        "ChatLogFlushIntervalSeconds": (10, "The game raises this to 15"),
    }

    def test_each_listed_value_shows_its_hint_as_visible_words(self):
        for key, (value, words) in self.HINTS.items():
            self.assertIsNotNone(catalog().setting(key), key)
            row, seen = self.row(key)
            self.assertTrue(row.hint.isHidden(), key)
            self.type(row, f"{value:g}")
            self.assertTrue(row.problem.isHidden(), f"{key}: {row.problem.text()}")
            self.assertEqual((row.hint.text(), row.hint.isHidden()), (words, False), key)
            self.assertEqual(row.hint.toolTip(), "", "words on the page, not a tooltip")
            self.type(row, "")
            self.assertTrue(row.hint.isHidden(), f"{key}: an empty field has nothing to explain")

    def test_one_player_per_tribe_means_no_tribes_and_other_values_say_nothing(self):
        row, _seen = self.row("MaxNumberOfPlayersInTribe")
        self.type(row, "1")
        self.assertEqual(row.hint.text(), "No tribes")
        self.type(row, "8")
        self.assertTrue(row.hint.isHidden())
        for key, value in (("XPMultiplier", 0), ("VolcanoIntensity", 0.5), ("ChatLogFileSplitIntervalSeconds", 45),
                           ("ChatLogFlushIntervalSeconds", 15), ("MaxPlayers", 0)):
            self.assertEqual(value_hint(catalog().setting(key), value), "", key)

    def test_the_ranges_refuse_what_the_game_would_misread(self):
        refused = {"OverrideMaxExperiencePointsPlayer": (0, "Use at least 1, or leave empty for no cap."),
                   "OverrideMaxExperiencePointsDino": (0, "Use at least 1, or leave empty for no cap."),
                   "AutoSavePeriodMinutes": (0, "Use at least 1 minute."),
                   "VolcanoInterval": (1001, "Keep it between 0 and 1000.")}
        for key, (value, words) in refused.items():
            setting = catalog().setting(key)
            with self.assertRaises(ValueError, msg=key) as caught:
                typed_value(setting, value)
            self.assertEqual(str(caught.exception), words, key)
            self.assertEqual(typed_settings({key: value}), ({}, {key: words}))
            with self.assertRaises(PrepareError, msg=key):
                render("", "", {key: value}, [])
            row, seen = self.row(key)
            self.type(row, f"{value:g}")
            self.assertEqual((row.problem.text(), row.problem.isHidden()), (words, False), key)
            self.assertEqual(seen, [], f"{key}: a refused value is never kept")
        self.assertEqual(catalog().setting("AutoSavePeriodMinutes").engine_range, (1, 1000000))
        self.assertEqual(typed_value(catalog().setting("AutoSavePeriodMinutes"), 0.5 + 0.5), 1.0)
        with self.assertRaises(ValueError):
            typed_value(catalog().setting("AutoSavePeriodMinutes"), 0.99)
        for key in CAPS:
            self.assertEqual(catalog().setting(key).engine_range, (1, 2147483647))
            self.assertEqual(typed_value(catalog().setting(key), 1), 1)
            row, _seen = self.row(key)
            self.assertIsNone(row.slider, "a cap keeps a plain field")
        # The volcano (web, 23 Dec): intensity is a float with no enforced range, a hint only; the interval is
        # a float from 0 to 1000, where 0 is the game's default.
        intensity, interval = catalog().setting("VolcanoIntensity"), catalog().setting("VolcanoInterval")
        self.assertEqual((intensity.type, intensity.engine_range), ("float", ()))
        self.assertEqual((interval.type, interval.engine_range), ("float", (0, 1000)))
        self.assertEqual(typed_value(intensity, 0.1), 0.1)
        self.assertEqual([typed_value(interval, value) for value in (0, 0.05, 1000)], [0, 0.05, 1000])
        gus, _game = render("", "", {"VolcanoIntensity": 0.1, "VolcanoInterval": 0, "AutoSavePeriodMinutes": 1}, [])
        self.assertIn("VolcanoIntensity=0.1", gus)
        self.assertIn("VolcanoInterval=0", gus)
        self.assertIn("AutoSavePeriodMinutes=1", gus)


class EngramTests(Qt):
    def editor(self, start=(), current=None):
        row = EngramRow(start, current)
        self.addCleanup(discard, row)
        seen = []
        row.edited.connect(seen.append)
        return row, seen

    def test_the_catalog_entry_is_a_list_and_one_value_never_reaches_settings(self):
        setting = catalog().setting(ENGRAM_KEY)
        self.assertEqual((setting.type, setting.repeatable, setting.on_form, setting.tier),
                         ("structured", True, False, "advanced"))
        self.assertNotIn(ENGRAM_KEY, {item.key for item in catalog().form()})
        for value in (0, 8, "8"):
            with self.assertRaises(ValueError):
                typed_value(setting, value)
            typed, problems = typed_settings({ENGRAM_KEY: value, "MaxPlayers": 10})
            self.assertEqual(typed, {"MaxPlayers": 10})
            self.assertIn(ENGRAM_KEY, problems)
        from sharever_connect.views.create_world import Draft, request_body
        body = request_body(Draft(name="Rex", edits=((ENGRAM_KEY, 0),)))
        self.assertNotIn(ENGRAM_KEY, body["settings"])
        self.assertNotIn("gameIniOverrides", body)

    def test_one_value_among_the_settings_never_reaches_the_ini(self):
        # A world made by an earlier build still holds the single number: Start drops it, whatever it is.
        for value in (0, 8):
            gus, game = render("", "", {ENGRAM_KEY: value, "MaxPlayers": 10}, [])
            self.assertNotIn(ENGRAM_KEY, gus + game)
            self.assertIn("MaxPlayers=10", gus)

    def test_a_saved_profile_with_the_single_value_leaves_it_out(self):
        import json
        from sharever_connect.ark_profiles import overrides, read_world_file, shared_parts, typed
        profile = read_world_file(json.dumps({"format": "sharever.world", "version": 3, "game": "ark_se",
                                              "kind": "settings", "settings": {ENGRAM_KEY: 0, "MaxPlayers": 10}}))
        self.assertEqual(dict(profile.settings), {"MaxPlayers": "10"})
        self.assertIn(ENGRAM_KEY, dict(profile.left_out))
        self.assertEqual(typed(profile)[0], {"MaxPlayers": 10})
        self.assertNotIn(ENGRAM_KEY, "".join(overrides(profile)) + "".join(filter(None, shared_parts(profile, "settings")[1:3])))

    def test_a_game_ini_with_per_level_lines_is_read_as_lines_in_order(self):
        from sharever_connect.ark_catalog import engram_in_other
        from sharever_connect.ark_profiles import overrides, read_ini
        text = SECTION + "\n" + "".join(f"{ENGRAM_KEY}={n}\n" for n in (8, 8, 12, 0, 50))
        profile = read_ini(text, file_name="Game.ini")
        self.assertNotIn(ENGRAM_KEY, dict(profile.settings))
        self.assertEqual(engram_in_other(profile.other), [8, 8, 12, 0, 50])
        self.assertEqual(engram_in_text(overrides(profile)[1]), [8, 8, 12, 0, 50])

    def test_use_game_default_writes_nothing(self):
        row, seen = self.editor()
        self.assertTrue(row.choices[EngramRow.DEFAULT].isChecked())
        self.assertEqual(row.points(), [])
        self.assertEqual(engram_lines(row.points()), [])
        self.assertEqual(text_with_engram("", []), "")
        self.assertIn("No lines are written", row.summary.text())
        self.assertTrue(row.mark.isHidden())
        gus, game = render("", text_with_engram("", row.points()), {}, [])
        self.assertNotIn(ENGRAM_KEY, gus + game)

    def test_same_for_every_level_writes_n_ordered_lines(self):
        row, seen = self.editor()
        row.choices[EngramRow.SAME].click()
        self.assertEqual(seen, [], "nothing until both numbers are there")
        self.assertEqual(row.problem.text(), EngramRow.INCOMPLETE)
        row.points_box.setValue(20)
        row.levels_box.setValue(65)
        self.assertEqual(seen[-1], [20] * 65)
        self.assertTrue(row.problem.isHidden())
        self.assertFalse(row.mark.isHidden())
        self.assertIn("65 lines in Game.ini, for levels 1 to 65", row.summary.text())
        text = text_with_engram("", seen[-1])
        self.assertEqual(text.splitlines(), [SECTION] + [f"{ENGRAM_KEY}=20"] * 65)
        row.reset_value()
        self.assertEqual(seen[-1], [])
        self.assertTrue(row.choices[EngramRow.DEFAULT].isChecked())

    def test_the_table_writes_each_level_in_order(self):
        row, seen = self.editor()
        row.choices[EngramRow.SAME].click()
        row.points_box.setValue(8)
        row.levels_box.setValue(2)
        row.choices[EngramRow.RANGES].click()
        self.assertEqual(len(row.lines), 1, "the table starts from what Same for every level held")
        self.assertEqual(seen[-1], [8, 8])
        row.add_line(3, 12)
        row.add_line(5, 0)
        self.assertEqual(seen[-1], [8, 8, 12, 0, 0])
        self.assertEqual([words.text() for _row, words, _last, _points in row.lines],
                         ["Levels 1 to", "Levels 3 to", "Levels 4 to"])
        text = text_with_engram("[ServerSettings]\nA=1\n" + SECTION + "\nKeep=2\n" + ENGRAM_KEY + "=99\n",
                                seen[-1])
        _gus, game = render("", text, {}, [])
        self.assertEqual([line for line in game.splitlines() if line.startswith(ENGRAM_KEY)],
                         [f"{ENGRAM_KEY}={n}" for n in (8, 8, 12, 0, 0)], "the old lines replaced, in level order")
        self.assertIn("Keep=2", game)
        self.assertIn("A=1", game)
        self.assertEqual(engram_in_text(game), [8, 8, 12, 0, 0])
        # What a second look shows: the same table.
        again, _seen = self.editor(seen[-1])
        self.assertTrue(again.choices[EngramRow.RANGES].isChecked())
        self.assertEqual([(last.value(), points.value()) for _r, _w, last, points in again.lines],
                         [(2, 8), (3, 12), (5, 0)])
        self.assertTrue(again.mark.isHidden())

    def test_a_table_that_cannot_be_written_says_why_and_sends_nothing(self):
        row, seen = self.editor()
        row.choices[EngramRow.SAME].click()
        for points, levels, words in ((1000, 10, "Keep the points between 0 and 999."),
                                      (5, 201, "Engram points can be set for up to 200 levels."),
                                      (5, 0, "The last level is 1 or more.")):
            row.points_box.set_silently(points)
            row.levels_box.set_silently(levels)
            row.changed_now()
            self.assertEqual((row.problem.text(), row.problem.isHidden()), (words, False))
        self.assertEqual(seen, [])
        row.points_box.setValue(5)
        row.levels_box.setValue(200)
        self.assertEqual(len(seen[-1]), 200)
        with self.assertRaises(ValueError):
            engram_lines([5] * 201)
        with self.assertRaises(ValueError):
            engram_lines([1000])

    def test_the_host_refuses_engram_lines_it_could_not_write_safely(self):
        for game in (SECTION + "\n" + f"{ENGRAM_KEY}=5\n" * 201, SECTION + f"\n{ENGRAM_KEY}=1000\n",
                     SECTION + f"\n{ENGRAM_KEY}=-1\n", SECTION + f"\n{ENGRAM_KEY}=(A=1)\n"):
            with self.assertRaises(PrepareError):
                render("", game, {}, [])
        with self.assertRaises(PrepareError):
            render(f"[ServerSettings]\n{ENGRAM_KEY}=5\n", "", {}, [])

    def test_the_hosts_game_ini_takes_the_lines_whole_and_in_order(self):
        _gus, game = render("", text_with_engram("", [5, 5, 5, 2]), {}, [])
        disk = (SECTION + "\r\nbKeep=True\r\n" + "".join(f"{ENGRAM_KEY}={n}\r\n" for n in (1, 2, 3))).encode()
        written, changes = overlay(disk, game, [], settings_file=False)
        lines = written.decode().splitlines()
        self.assertEqual([line for line in lines if line.startswith(ENGRAM_KEY)],
                         [f"{ENGRAM_KEY}={n}" for n in (5, 5, 5, 2)], "never merged line by line")
        self.assertIn("bKeep=True", lines)
        # Back on the game's default: the lines this world wrote go, the PC's own come back.
        _gus, plain_game = render("", "", {}, [])
        prior = [tuple(change) for change in changes]
        restored, _changes = overlay(written, plain_game, prior, settings_file=False)
        self.assertEqual([line for line in restored.decode().splitlines() if line.startswith(ENGRAM_KEY)],
                         [f"{ENGRAM_KEY}={n}" for n in (1, 2, 3)])
        # A fresh install with the default: no line at all.
        fresh, _changes = overlay(b"", plain_game, [], settings_file=False)
        self.assertNotIn(ENGRAM_KEY.encode(), fresh)

    def test_new_world_sends_the_lines_as_game_ini_text_not_as_a_setting(self):
        from sharever_connect.ark_catalog import other_with_engram
        from sharever_connect.views.create_world import Draft, request_body
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        lines = []
        editor.engram_changed.connect(lines.append)
        editor.open_category(ENGRAM_CATEGORY)
        self.assertIs(editor.list_layout.itemAt(editor.list_layout.count() - 1).widget(), editor.engram_row)
        self.assertNotIn(ENGRAM_KEY, editor.rows)
        row = editor.engram_row
        row.choices[EngramRow.SAME].click()
        row.points_box.setValue(30)
        row.levels_box.setValue(3)
        self.assertEqual(lines[-1], [30, 30, 30])
        self.assertEqual(editor.edits, {})
        draft = Draft(name="Rex", other=other_with_engram((), lines[-1]))
        body = request_body(draft)
        self.assertNotIn(ENGRAM_KEY, body["settings"])
        self.assertEqual(body["gameIniOverrides"].splitlines(), [SECTION] + [f"{ENGRAM_KEY}=30"] * 3)
        self.assertNotIn("iniOverrides", body)
        self.assertNotIn("gameIniOverrides", request_body(Draft(name="Rex", other=other_with_engram(draft.other, []))))
        editor.search.setText("engram points per level")
        editor.show_list()
        self.assertTrue(editor.engram_row.isVisibleTo(editor) or not editor.isVisible())
        self.assertIs(editor.list_layout.itemAt(editor.list_layout.count() - 1).widget(), editor.engram_row)


class RemoveSavedSettingTests(Qt):
    """Emptying a field that holds a saved value sends {Key: null} on worlds/update: sharever.app takes the key
    away. A site whose database can't yet answers 400 {field "config", reason "database_check"}."""

    def setUp(self):
        world_settings.NULLS["refused"] = False
        self.addCleanup(world_settings.NULLS.update, refused=False)

    def site(self, **options):
        self.server = FakeParityServer(**options)
        self.client = SocialClient("https://sharever.app", lambda: "device-token", self.server)
        self.world_id = self.client.parity("worlds/create", {
            "name": "Rex", "mapId": "TheIsland", "privacy": "invite",
            "settings": {"MaxPlayers": 10, "OverrideMaxExperiencePointsPlayer": 5000, "XPMultiplier": 2.0}})["worldId"]
        self.server.requests.clear()

        def call(path, body, then, action):
            try:
                then(self.client.parity(path, body), None, None)
            except SocialError as error:
                then(None, message(error, action, PARITY_ERRORS), call_code(error))
            return True

        self.toasts = []
        tab = WorldSettingsTab(("web", {"worldId": self.world_id, "mapId": "TheIsland"}), call,
                               lambda *a: self.toasts.append(a))
        self.addCleanup(tab.close)
        return tab

    def open(self, tab):
        for name in (ENGRAM_CATEGORY, "Players"):
            tab.fill_category(name)

    def updates(self):
        return [body for path, body in self.server.requests if path == "worlds/update"]

    def stored(self):
        return self.server.worlds[self.world_id]["settings"]

    def test_emptying_a_saved_value_sends_null_and_the_site_takes_the_key_away(self):
        tab = self.site()
        self.open(tab)
        cap, players = tab.rows["OverrideMaxExperiencePointsPlayer"], tab.rows["MaxPlayers"]
        self.assertEqual(cap.box.text(), "5000")
        self.type(cap, "")
        self.assertIs(tab.edits["OverrideMaxExperiencePointsPlayer"], REMOVED)
        self.assertEqual((cap.box.text(), cap.box.placeholderText()), ("", "No cap · game default"))
        self.assertFalse(cap.mark.isHidden())
        self.assertEqual(tab.changes.text(), "1 change not saved yet")
        players.box.setValue(12)
        self.type(players, "")   # a value with a documented default is taken away too, not sent as 70
        self.assertIs(tab.edits["MaxPlayers"], REMOVED)
        tab.save.click()
        self.assertEqual(self.updates()[-1]["settings"], {"OverrideMaxExperiencePointsPlayer": None,
                                                           "MaxPlayers": None})
        self.assertEqual(set(self.stored()), {"XPMultiplier"})
        self.assertEqual(tab.edits, {})
        self.assertNotIn("MaxPlayers", tab.base)
        self.assertEqual(self.toasts[-1][0], "Settings saved")
        self.open(tab)
        self.assertEqual(tab.rows["OverrideMaxExperiencePointsPlayer"].box.text(), "")
        self.assertTrue(tab.rows["OverrideMaxExperiencePointsPlayer"].mark.isHidden())
        self.assertFalse(tab.save.isEnabled())

    def test_an_emptied_field_can_be_filled_again_or_reset_before_saving(self):
        tab = self.site()
        self.open(tab)
        cap = tab.rows["OverrideMaxExperiencePointsPlayer"]
        self.type(cap, "")
        self.type(cap, "5000")
        self.assertEqual(tab.edits, {}, "back at the saved value")
        self.type(cap, "")
        cap.reset_value()
        self.assertEqual((tab.edits, cap.box.text()), ({}, "5000"))
        self.assertEqual(self.updates(), [])

    def test_a_site_whose_schema_refuses_null_is_treated_the_same(self):
        tab = self.site(nulls="schema")
        self.open(tab)
        self.type(tab.rows["OverrideMaxExperiencePointsPlayer"], "")
        tab.save.click()
        self.assertEqual(self.stored()["OverrideMaxExperiencePointsPlayer"], 5000)
        self.assertEqual(self.toasts[-1][:2], ("Settings weren’t saved", NEEDS_UPDATE))
        self.assertTrue(world_settings.NULLS["refused"])

    def test_a_setting_refused_for_its_value_keeps_its_own_words(self):
        from sharever_connect.social import SocialError
        error = SocialError("invalid_request", 400)
        error.field, error.why = "settings", "unknown_or_out_of_range"
        self.assertEqual(call_code(error), "invalid_request")

    def test_a_site_that_cannot_yet_keeps_the_value_says_so_and_gets_no_more_nulls(self):
        tab = self.site(nulls=False)
        self.open(tab)
        self.type(tab.rows["OverrideMaxExperiencePointsPlayer"], "")
        tab.rows["MaxPlayers"].box.setValue(12)
        tab.save.click()
        self.assertEqual(self.updates()[-1]["settings"], {"OverrideMaxExperiencePointsPlayer": None,
                                                           "MaxPlayers": 12})
        self.assertEqual(self.stored()["OverrideMaxExperiencePointsPlayer"], 5000, "nothing was saved")
        self.assertEqual(self.stored()["MaxPlayers"], 10)
        self.assertEqual(self.toasts[-1][:2], ("Settings weren’t saved", NEEDS_UPDATE))
        self.assertEqual(tab.edits, {"MaxPlayers": 12}, "the other change still waits")
        self.assertTrue(world_settings.NULLS["refused"])
        self.open(tab)
        cap = tab.rows["OverrideMaxExperiencePointsPlayer"]
        self.assertEqual((cap.box.text(), cap.hint.text(), cap.hint.isHidden()), ("5000", NEEDS_UPDATE, False))
        self.assertTrue(cap.mark.isHidden())
        # For the rest of the run: emptying keeps the value with the same line, and no null is sent.
        self.type(cap, "")
        self.assertEqual((cap.box.text(), cap.hint.text()), ("5000", NEEDS_UPDATE))
        self.assertEqual(tab.edits, {"MaxPlayers": 12})
        tab.save.click()
        self.assertEqual(self.updates()[-1]["settings"], {"MaxPlayers": 12})
        self.assertEqual(self.stored()["MaxPlayers"], 12)
        self.assertEqual(sum(None in body["settings"].values() for body in self.updates()), 1)

    def test_null_is_for_worlds_update_only(self):
        from sharever_connect import social
        self.site()
        update = {"worldId": self.world_id, "expectedRevision": 1}
        self.assertTrue(social._REQUESTS["worlds/update"].is_valid({**update, "settings": {"MaxPlayers": None}}))
        self.assertFalse(social._REQUESTS["worlds/create"].is_valid(
            {"name": "Rex", "mapId": "TheIsland", "privacy": "invite", "settings": {"MaxPlayers": None}}))
        self.client.parity("worlds/create", {"name": "Rex", "mapId": "TheIsland", "privacy": "invite",
                                             "settings": {"MaxPlayers": None, "XPMultiplier": 2.0}})
        self.assertEqual(self.server.requests[-1][1]["settings"], {"XPMultiplier": 2.0}, "a null is left out")
        self.client.parity("worlds/update", {**update, "settings": {"maxplayers": None}})
        self.assertEqual(self.server.requests[-1][1]["settings"], {"MaxPlayers": None}, "the catalog's spelling")
        self.assertNotIn("MaxPlayers", self.stored())
        with self.assertRaises(SocialError) as caught:
            self.client.parity("worlds/update", {**update, "expectedRevision": 2, "settings": {"NoSuchKey": None}})
        self.assertTrue(caught.exception.local, "an unknown key is refused before anything is sent")


class WorldEngramTests(Qt):
    def tab(self, **extra):
        self.calls = []
        world = {"worldId": WORLD, "name": "Rex", "mapId": "TheIsland", "revision": 3, "role": "owner",
                 "canEdit": True, "settings": {"MaxPlayers": 10, ENGRAM_KEY: 0}, **extra}

        def call(path, body, then, _action):
            self.calls.append((path, dict(body)))
            then(dict(world) if path == "worlds/get" else {"revision": 4}, None, None)
            return True

        self.toasts = []
        tab = WorldSettingsTab(("web", {"worldId": WORLD, "mapId": "TheIsland"}), call,
                               lambda *a: self.toasts.append(a))
        self.addCleanup(tab.close)
        tab.fill_category(ENGRAM_CATEGORY)
        tab.fill_category("Players")
        return tab

    def test_save_sends_the_lines_in_the_worlds_game_ini_text_and_never_a_setting(self):
        old = "[Mod]\nA=1\n" + SECTION + "\n" + f"{ENGRAM_KEY}=1\n{ENGRAM_KEY}=2\n"
        tab = self.tab(gameIniOverrides=old)
        self.assertNotIn(ENGRAM_KEY, tab.rows, "the old single value has no field")
        row = tab.engram_row
        self.assertTrue(row.isEnabled())
        self.assertEqual(row.points(), [1, 2])
        self.assertFalse(tab.save.isEnabled())
        row.choices[EngramRow.SAME].click()
        row.points_box.setValue(15)
        row.levels_box.setValue(4)
        self.assertEqual(tab.changes.text(), "1 change not saved yet")
        tab.save.click()
        path, body = self.calls[-1]
        self.assertEqual(path, "worlds/update")
        self.assertEqual(set(body), {"worldId", "expectedRevision", "gameIniOverrides"})
        self.assertEqual(body["gameIniOverrides"].splitlines(),
                         ["[Mod]", "A=1", SECTION] + [f"{ENGRAM_KEY}=15"] * 4)
        self.assertEqual((tab.engram_start, tab.engram_edit), ([15] * 4, None))
        self.assertFalse(tab.save.isEnabled())
        # Back to the game's default: the lines go, the rest stays.
        tab.fill_category(ENGRAM_CATEGORY)   # the tab was built again after the save
        self.assertTrue(tab.engram_row.choices[EngramRow.SAME].isChecked())
        tab.engram_row.choices[EngramRow.DEFAULT].click()
        tab.save.click()
        self.assertEqual(self.calls[-1][1]["gameIniOverrides"].splitlines(), ["[Mod]", "A=1", SECTION])

    def test_an_unfinished_table_holds_save_back(self):
        tab = self.tab(gameIniOverrides=None)
        tab.rows["MaxPlayers"].box.setValue(12)
        self.assertTrue(tab.save.isEnabled())
        tab.engram_row.choices[EngramRow.SAME].click()
        self.assertFalse(tab.save.isEnabled())
        self.assertIn("marked setting", tab.changes.text())
        tab.engram_row.choices[EngramRow.DEFAULT].click()
        self.assertTrue(tab.save.isEnabled())
        tab.save.click()
        self.assertEqual(self.calls[-1][1], {"worldId": WORLD, "expectedRevision": 3, "settings": {"MaxPlayers": 12}})

    def test_without_the_servers_ini_lines_the_editor_is_off_and_says_so(self):
        tab = self.tab()
        self.assertFalse(tab.engram_row.isEnabled())
        self.assertEqual(tab.engram_row.summary.text(), NO_LINES_YET)
        self.assertFalse(tab.save.isEnabled())


if __name__ == "__main__":
    unittest.main()
