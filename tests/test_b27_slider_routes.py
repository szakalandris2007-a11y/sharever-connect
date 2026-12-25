"""Every way a value reaches a slider, on every screen that has one (23 Dec, the owner in build26b: after picking a
profile in New world, Quick settings read 1.5, 5, 2, 0.1 and 20 with every handle at the far left). Connect has one
slider, settings_editor.ValueSlider, in one row, SettingEditRow; New world, a world's Settings tab and a profile's
page all use that row. Here each route ends in the same check: the handle is where the value belongs on the
slider's own scale, the box holds the exact value, and placing a handle is never an edit."""

import re
import unittest
import zipfile
from pathlib import Path

import sharever_connect
from sharever_connect import ark_profiles as profiles
from sharever_connect.components import Dialog
from sharever_connect.mods_api import ModEntry, Settings
from sharever_connect.views.create_world import style_settings
from sharever_connect.views.settings_editor import ENGRAM_CATEGORY
from tests import test_build26_mods as round_one
from tests import test_world_settings_tab as world_tab
from tests.test_b27_sliders import expected_position
from tests.test_mods_page import S_PLUS, Base

# The five the owner saw, on Quick settings
FIVE = {"XPMultiplier": 1.5, "TamingSpeedMultiplier": 5.0, "HarvestAmountMultiplier": 2.0,
        "MatingIntervalMultiplier": 0.1, "EggHatchSpeedMultiplier": 20.0}
# Where they belong between 0.1 and 100 on a logarithmic scale of 1000 steps, written out by hand. 0.1 is that
# scale's low end, so that one handle is at the left by right.
PLACES = {"XPMultiplier": 392, "TamingSpeedMultiplier": 566, "HarvestAmountMultiplier": 434,
          "MatingIntervalMultiplier": 0, "EggHatchSpeedMultiplier": 767}
SERVER = ("XPMultiplier", "TamingSpeedMultiplier", "HarvestAmountMultiplier")   # GameUserSettings.ini
INI = "[ServerSettings]\n" + "".join(f"{key}={FIVE[key]}\n" for key in SERVER)
GAME_INI = "[/script/shootergame.shootergamemode]\n" + "".join(
    f"{key}={value}\n" for key, value in FIVE.items() if key not in SERVER)


def slider_rows(owner):
    """Every row with a slider of a SettingsEditor or a world's Settings tab, all categories."""
    return {item.key: owner.row(item) for item in owner.settings() if owner.row(item).slider is not None}


class Places:
    def check(self, owner, values, places=None):
        """Every slider of ``owner`` where its value belongs; ``values``: {key: the exact value in the box}."""
        rows = slider_rows(owner)
        self.assertGreater(len(rows), 90)
        for key, row in rows.items():
            with self.subTest(key=key):
                self.assertEqual(row.slider.value(), expected_position(row))
                self.assertEqual(row.slider.sliderPosition(), row.slider.value())
        for key, value in values.items():
            self.assertEqual(rows[key].box.value(), value, key)
        for key, place in (places or {}).items():
            self.assertEqual(rows[key].slider.value(), place, key)
        return rows

    def rest(self, rows, keys):
        """``keys`` that nobody set: an empty box and the handle at the game's default."""
        for key in keys:
            self.assertTrue(rows[key].box.is_empty(), key)
            self.assertEqual(rows[key].slider.value(), rows[key].slider.mark, key)


class OneSlider(unittest.TestCase):
    def test_connect_has_one_slider_in_one_row(self):
        """A slider made anywhere else would not be covered by the checks below. A mod's own settings have the same
        slider in a row of their own (0.6): tests/test_mod_form holds its handles to the same rule. So do the creatures'
        steps (0.5.5): tests/test_world_creatures."""
        root = Path(sharever_connect.__file__).parent
        made = {}
        for path in root.rglob("*.py"):
            count = len(re.findall(r"(?<!class )\b(?:QSlider|QScrollBar|QDial|ValueSlider)\(", path.read_text("utf-8")))
            if count:
                made[path.name] = count
        self.assertEqual(made, {"settings_board.py": 1, "settings_editor.py": 1, "mod_form.py": 1,
                                "world_creatures.py": 1})


class NewWorld(Places, unittest.TestCase):
    """New world, How it plays: Adjust settings."""

    def setUp(self):
        round_one.NewWorldFromAList.setUp(self)
        self.view.show_part("play")

    def each(self, route, expected=FIVE, places=PLACES):
        """``route()`` with the editor not made yet, then with its category open: both end in the right place."""
        clean = self.view.draft
        self.assertIsNone(self.view.editor)
        route()
        editor = self.view.ensure_editor()
        self.assertEqual(dict(self.view.draft.edits), expected)
        self.check(editor, expected, places)
        self.view.undo_to(clean)
        self.rest(self.check(editor, {}), expected)
        editor.open_category(ENGRAM_CATEGORY)
        shown = editor.rows["XPMultiplier"]
        self.assertTrue(shown.box.is_empty())
        route()
        rows = self.check(editor, expected, places)
        self.assertFalse(rows["XPMultiplier"].isHidden(), "the open category shows it at once")
        self.assertEqual(dict(self.view.draft.edits), expected, "placing the handles is no edit")
        self.assertEqual(editor.edits, expected)
        return editor

    def pick(self, kind, mods=()):
        made = self.api.save(name=f"My {kind}", kind=kind, mods=list(mods),
                             settings=Settings(INI, GAME_INI, "Ragnarok" if kind == "world" else None))
        self.view.show_part("play")
        return lambda: self.use(kind, made.id)

    def use(self, kind, list_id):
        self.view.choose_list(kind)
        self.picker.choice_rows[list_id].use.click()

    def test_a_settings_profile(self):
        self.each(self.pick("settings"))

    def test_a_world_profile(self):
        self.each(self.pick("world", [S_PLUS]))
        self.assertEqual(self.view.draft.map_name, "Ragnarok")

    def test_a_profile_on_this_pc(self):
        for kind in ("settings", "world"):
            profile = profiles.Profile(kind=kind, name="Here", settings=tuple((k, str(v)) for k, v in FIVE.items()))
            self.view.pc_profile_picked(profile)
            self.check(self.view.ensure_editor(), FIVE, PLACES)
            self.view.start_over()
            self.rest(self.check(self.view.editor, {}), FIVE)

    def test_a_mod_list_leaves_the_sliders_as_they_are(self):
        self.pick("settings")()
        editor = self.view.ensure_editor()
        mods = self.api.save(name="Only mods", mods=[ModEntry(S_PLUS.id, "S+")])
        self.view.show_part("play")
        self.use("mods", mods.id)
        self.check(editor, FIVE, PLACES)

    def test_a_zip(self):
        path = Path(self.folder.name) / "server.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("GameUserSettings.ini", INI)
            archive.writestr("Game.ini", GAME_INI)

        def route():
            self.view.review(profiles.read(path.name, path.read_bytes()))
            self.view.leave_review(use=True)
        self.each(route)

    def test_pasted_settings(self):
        # Pasting moved to Mods > Import and the world's own Settings (build27): the same reader, the same review.
        def route():
            self.view.review(profiles.read("", INI + GAME_INI))
            self.assertIsNotNone(self.view.reviewing)
            self.view.leave_review(use=True)
        self.each(route)

    def test_play_styles_start_over_and_undo(self):
        editor = self.view.ensure_editor()
        editor.open_category(ENGRAM_CATEGORY)
        for style in ("pvp1000", "boosted", "defaults"):
            self.view.styles[style].setChecked(True)
            values = {key: value for key, value in style_settings(style).items() if key in FIVE}
            rows = self.check(editor, values)
            self.rest(rows, set(FIVE) - set(values))
        self.view.styles["pvp1000"].setChecked(True)
        self.check(editor, {"XPMultiplier": 1000.0})
        self.pick("settings")()
        filled = self.view.draft
        # Over 1000x PvP the experience scale reaches 1000 (its start is on it), so 1.5 sits lower than on 0.1 to 100
        wide = {"XPMultiplier": 294}
        self.check(editor, FIVE, wide)
        self.assertTrue(self.view.start_over())
        self.rest(self.check(editor, {}), FIVE)
        self.view.undo_to(filled)
        self.check(editor, FIVE, wide)

    def test_a_value_past_the_end_stays_exact(self):
        """Loaded past the usual range the scale widens; typed past it the handle stops at the end. The number is
        kept either way, and nothing is written back."""
        big = {"XPMultiplier": 500.0, "HarvestAmountMultiplier": 0.02, "MaxPlayers": 127, "DifficultyOffset": 4.0}
        self.view.change(edits=tuple(sorted(big.items())))
        editor = self.view.ensure_editor()
        rows = self.check(editor, big)
        self.assertEqual(dict(self.view.draft.edits), big)
        self.assertGreater(rows["XPMultiplier"].slider.value(), 700)
        self.view.start_over()
        rows = self.check(editor, {})
        for key, value in big.items():
            row = rows[key]
            row.box.setValue(value)
            self.assertEqual(row.box.value(), value)
            end = row.slider.minimum() if value < 0.1 else row.slider.maximum()
            self.assertEqual(row.slider.value(), end, key)
            self.assertEqual(expected_position(row), end, key)
            row.slider.setValue(end)   # a press on a handle that is there already
            self.assertEqual(row.box.value(), value, "not pulled back to the scale's end")
        self.assertEqual(dict(self.view.draft.edits), big)


class WorldSettings(Places, unittest.TestCase):
    """A saved world's Settings tab."""

    def tab(self, settings):
        made = world_tab.WorldSettingsTabTests.tab(self, dict(world_tab.EDITABLE, settings=dict(settings)))
        self.addCleanup(made.deleteLater)
        return made

    def test_opening_a_saved_world(self):
        tab = self.tab(FIVE)
        self.check(tab, FIVE, PLACES)
        self.assertEqual(tab.edits, {})
        self.assertFalse(tab.save.isEnabled(), "opening a world changes nothing in it")

    def test_an_import_reset_and_discard(self):
        tab = self.tab({"XPMultiplier": 3.0})
        self.check(tab, {"XPMultiplier": 3.0}, {"XPMultiplier": 492})
        tab.review(profiles.read("", INI + GAME_INI))
        tab.leave_review(use=True)
        rows = self.check(tab, FIVE, PLACES)
        rows["XPMultiplier"].reset_value()
        rows["EggHatchSpeedMultiplier"].reset_value()
        self.assertEqual(rows["XPMultiplier"].slider.value(), 492, "back to the world's own 3")
        self.rest(rows, ["EggHatchSpeedMultiplier"])
        tab.discard_changes()
        self.rest(self.check(tab, {"XPMultiplier": 3.0}, {"XPMultiplier": 492}), set(FIVE) - {"XPMultiplier"})


class NamesFit(unittest.TestCase):
    def test_a_name_keeps_its_line_while_there_is_room_and_is_never_cut(self):
        """In a narrow editor (787 px, a 1640 px window) "Time between matings" and "Your position on the map" wrapped
        beside an empty half of their line, and were cut."""
        from PySide6.QtWidgets import QApplication
        from sharever_connect.components import apply_theme
        from sharever_connect.views.settings_board import SettingsEditor
        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        editor = SettingsEditor("TheIsland", {}, FIVE)
        self.addCleanup(editor.deleteLater)
        self.addCleanup(editor.close)
        editor.resize(787, 1400)
        editor.show()
        editor.show_view("changed")
        for width in (1130, 787, 700, 620):
            editor.resize(width, 1500)
            for _ in range(6):
                app.processEvents()
            for key, row in editor.rows.items():
                if not row.isVisible():
                    continue
                with self.subTest(width=width, key=key):
                    name = row.name
                    self.assertEqual(name.width(), name.maximumWidth(), "all the room its words can use")
                    self.assertGreaterEqual(name.height(), name.heightForWidth(name.width()))


class ProfilePage(Places, Base):
    """Mods: a settings profile's own page, by name and as INI."""

    def test_opening_a_profile_and_editing_its_ini(self):
        made = self.api.save(name="Rates", kind="settings", mods=[], settings=Settings(INI, GAME_INI))
        self.view.show_tab("mine")
        self.view.open_list(made)
        card = self.view.screen.settings_card
        self.check(card.editor, FIVE, PLACES)
        self.assertEqual(card.editor.edits, {})
        card.show_ini(True)
        card.texts["ini"].setPlainText(INI.replace("XPMultiplier=1.5", "XPMultiplier=10"))
        card.show_ini(False)
        self.check(card.editor, dict(FIVE, XPMultiplier=10.0), dict(PLACES, XPMultiplier=667))
        self.assertEqual(card.editor.edits, {"XPMultiplier": 10.0})


if __name__ == "__main__":
    unittest.main()
