"""build26's test by the owner: after an import every slider in the settings editor sat at its left end whatever
its box showed, and a row nobody set sat there too instead of at the game's default. The slider was placed before
its box existed. It was display only: Save sends the edits, never a slider's place. A slider now follows its value
whenever it is set in code (an import, a profile, a reset, Discard, a world's load), on its own scale, and that is
never an edit."""

import math
import tempfile
import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect import ark_profiles as profiles
from sharever_connect.ark_catalog import typed_value
from sharever_connect.setting_ranges import LOG_STEPS, default_number
from sharever_connect.views.settings_board import SettingsEditor
from sharever_connect.views.settings_editor import start_value
from tests.test_profiles_view import sample_zip

APP = QApplication.instance() or QApplication([])

# What the owner imported (the boxes read 5, 2, 0.1, 20, 10, 1, 0.7), and two rows he left alone.
IMPORTED = {"XPMultiplier": 5.0, "TamingSpeedMultiplier": 2.0, "PlayerCharacterWaterDrainMultiplier": 0.1,
            "HarvestAmountMultiplier": 20.0, "DayCycleSpeedScale": 10.0, "NightTimeSpeedScale": 1.0,
            "DifficultyOffset": 0.7, "AutoSavePeriodMinutes": 20.0}
EMPTY = ("MatingIntervalMultiplier", "MaxPlayers")   # "Game default: 1" and "Game default: 70"


def expected_position(row):
    """Where a row's slider belongs, worked out here rather than asked of the row."""
    spec, box = row.spec, row.box
    value = default_number(row.setting) if box.is_empty() else float(box.value())
    low, high = row.slider.minimum(), row.slider.maximum()
    if value is None:
        return low
    if spec.kind == "log":
        if value <= spec.low:
            return low
        if value >= spec.high:
            return high
        return round(math.log(value / spec.low) / math.log(spec.high / spec.low) * LOG_STEPS)
    return min(high, max(low, round((value - spec.low) / spec.step)))


class SlidersFollowTheirValue(unittest.TestCase):
    def editor(self, base=None, edits=None):
        editor = SettingsEditor("TheIsland", base or {}, edits or {})
        self.addCleanup(editor.deleteLater)
        editor.resize(1000, 800)
        self.emitted = []
        editor.changed.connect(self.emitted.append)
        return editor

    def all_rows(self, editor):
        return [editor.row(item) for item in editor.settings()]

    def check(self, editor):
        rows = [row for row in self.all_rows(editor) if row.slider is not None]
        self.assertGreater(len(rows), 100)
        for row in rows:
            with self.subTest(key=row.setting.key):
                self.assertEqual(row.slider.value(), expected_position(row))
                self.assertEqual(row.slider.sliderPosition(), row.slider.value())
                self.assertTrue(row.mark.isHidden() or row.setting.key in editor.edits,
                                "placing a slider marks nothing Changed")
        return {row.setting.key: row for row in rows}

    def test_after_an_import_every_slider_is_where_its_box_says(self):
        for route in ("built with them", "loaded as edits", "loaded as the start"):
            with self.subTest(route=route):
                if route == "built with them":
                    editor = self.editor({}, IMPORTED)
                else:
                    editor = self.editor()
                    self.all_rows(editor)
                    editor.load(*(({}, IMPORTED) if route == "loaded as edits" else (IMPORTED, {})), "TheIsland")
                self.emitted.clear()
                rows = self.check(editor)
                for key, value in IMPORTED.items():
                    row = rows[key]
                    self.assertEqual(row.box.value(), value)
                    if value > row.spec.low:
                        self.assertGreater(row.slider.value(), row.slider.minimum(), f"{key}: not the left end")
                # On the logarithmic scale: 0.1 to 100 over 1000 steps puts 1 at a third, 10 at two thirds.
                self.assertEqual(rows["NightTimeSpeedScale"].slider.value(), 333)
                self.assertEqual(rows["DayCycleSpeedScale"].slider.value(), 667)
                self.assertEqual(rows["XPMultiplier"].slider.value(), 566)
                self.assertEqual(rows["PlayerCharacterWaterDrainMultiplier"].slider.value(), 0, "0.1 is the low end")
                self.assertEqual(rows["DifficultyOffset"].slider.value(), 70)
                for key in EMPTY:   # nobody set it: at the game's default, where the mark is drawn
                    row = rows[key]
                    self.assertTrue(row.box.is_empty())
                    self.assertEqual(row.slider.value(), row.slider.mark)
                    self.assertGreater(row.slider.value(), row.slider.minimum())
                self.assertEqual(rows["MaxPlayers"].slider.value(), 69, "70 on a slider from 1 to 100")
                self.assertEqual(self.emitted, [], "building and placing the rows is no edit")
                self.assertEqual(editor.edits, IMPORTED if route != "loaded as the start" else {})

    def test_an_open_category_shows_the_import_at_once(self):
        editor = self.editor()
        editor.show()
        self.addCleanup(editor.close)
        editor.open_category("Engrams & progression")
        self.assertTrue(editor.rows["XPMultiplier"].box.is_empty())
        editor.load({}, IMPORTED, "TheIsland")
        row = editor.rows["XPMultiplier"]
        self.assertFalse(row.isHidden())
        self.assertEqual(row.box.value(), 5.0, "the rows on screen are built with the import, not before it")
        self.assertEqual(row.slider.value(), 566)
        self.assertFalse(row.mark.isHidden(), "and it reads Changed")

    def test_a_value_set_in_code_moves_the_slider_and_is_no_edit(self):
        editor = self.editor({"XPMultiplier": 5.0})
        row = editor.row(editor.catalog.settings["XPMultiplier"])
        heard = []
        row.edited.connect(lambda key, value: heard.append((key, value)))
        for value, position in ((2.0, 434), (1.37, 379), (None, 333), (5.0, 566)):
            row.box.set_silently(value)
            row.sync_slider()
            self.assertEqual(row.slider.value(), position)
            self.assertEqual(row.slider.value(), expected_position(row))
        self.assertEqual((heard, self.emitted, editor.edits), ([], [], {}))
        self.assertTrue(row.mark.isHidden())
        row.keep_saved("")   # a value the site kept: back in the field, the slider with it
        self.assertEqual((row.slider.value(), heard), (566, []))
        # Typed: the slider follows, the exact number stays (a slider only stops at round ones), one edit.
        row.box.setValue(1.37)
        self.assertEqual((row.slider.value(), row.box.value()), (379, 1.37))
        self.assertEqual(heard, [("XPMultiplier", 1.37)])
        # Reset puts both back and says so once; Discard and a world's load build the rows again (above).
        row.reset_value()
        self.assertEqual((row.slider.value(), row.box.value()), (566, 5.0))
        self.assertEqual(heard[1:], [("XPMultiplier", None)])
        self.assertEqual(editor.edits, {})
        # Dragged: that is the player's edit.
        row.slider.setValue(667)
        self.assertEqual((row.box.value(), editor.edits), (10.0, {"XPMultiplier": 10.0}))

    def test_an_unset_row_reset_goes_back_to_the_default_mark(self):
        editor = self.editor()
        row = editor.row(editor.catalog.settings["MaxPlayers"])
        self.assertEqual(row.slider.value(), row.slider.mark)
        row.box.setValue(12)
        self.assertEqual((row.slider.value(), editor.edits), (11, {"MaxPlayers": 12}))
        row.reset_value()
        self.assertTrue(row.box.is_empty())
        self.assertEqual((row.slider.value(), editor.edits), (row.slider.mark, {}))


class ImportThenSave(unittest.TestCase):
    """A world's Settings tab: an import, then Save changes, writes the import and nothing a slider made up."""

    def tab(self, settings):
        from sharever_connect.views.world_settings import WorldSettingsTab
        from tests.test_world_settings_tab import EDITABLE, WORLD
        from tests.test_world_settings_tab import FakeSocial as WorldSocial
        self.social = WorldSocial({"worlds/get": (dict(EDITABLE, settings=dict(settings)), None, None),
                                   "worlds/update": ({"revision": 4}, None, None)})
        self.toasts = []
        tab = WorldSettingsTab(("web", {"worldId": WORLD, "mapId": "TheIsland"}), self.social.call,
                               lambda *a: self.toasts.append(a))
        tab.resize(900, 700)
        tab.show()
        self.addCleanup(tab.deleteLater)
        self.addCleanup(tab.close)
        return tab

    def sliders(self, tab):
        return {item.key: tab.row(item) for item in tab.settings() if tab.row(item).slider is not None}

    def test_an_import_then_save_writes_exactly_the_imported_keys(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        start = {"MaxPlayers": 10, "serverPVE": True}
        tab = self.tab(start)
        before = self.sliders(tab)   # every row built before the import, each slider somewhere
        self.assertEqual(before["MaxPlayers"].slider.value(), 9)
        self.assertEqual(before["XPMultiplier"].slider.value(), before["XPMultiplier"].slider.mark)
        path = sample_zip(folder.name)
        tab.import_path(path)
        tab.leave_review(use=True)
        # What the file says, read here: the catalog's settings on this tab that differ from the world's.
        from sharever_connect.views.settings_editor import switch_settings
        known = {item.key: item for item in tab.settings()}
        known.update(switch_settings())
        expected = {}
        for key, text in dict(profiles.read(path.name, path.read_bytes()).settings).items():
            if key in known and key not in ("ServerPassword", "ServerAdminPassword", "SpectatorPassword"):
                value = typed_value(known[key], text)
                if start_value(known[key], start) != value:
                    expected[key] = value
        self.assertGreater(len(expected), 10)
        self.assertEqual(expected["XPMultiplier"], 3.0)
        self.assertEqual(tab.edits, expected)
        rows = self.sliders(tab)   # every row with a slider, built again after the import
        untouched = [key for key in rows if key not in expected and key not in start]
        self.assertGreater(len(untouched), 50)
        for key, row in rows.items():
            with self.subTest(key=key):
                self.assertEqual(row.slider.value(), expected_position(row))
                if key in untouched:
                    self.assertTrue(row.box.is_empty())
                    self.assertTrue(row.mark.isHidden())
        self.assertEqual(rows["XPMultiplier"].slider.value(), 492)   # 3 on the logarithmic scale
        self.assertEqual(rows["MaxPlayers"].slider.value(), 19)      # the file's 20
        for _ in range(4):
            APP.processEvents()
        self.assertEqual(tab.edits, expected, "showing the rows changed nothing")
        self.assertEqual(tab.changes.text(), f"{len(expected)} changes not saved yet")
        tab.save.click()
        path_called, body = self.social.calls[-1]
        self.assertEqual(path_called, "worlds/update")
        self.assertEqual(body["settings"], expected, "the imported keys, no more: no slider's left-end value")
        self.assertEqual(set(body), {"worldId", "expectedRevision", "settings"})
        for key in untouched:
            self.assertNotIn(key, body["settings"])

    def test_discard_puts_every_slider_back(self):
        tab = self.tab({"MaxPlayers": 10, "XPMultiplier": 5.0})
        rows = self.sliders(tab)
        self.assertEqual((rows["MaxPlayers"].slider.value(), rows["XPMultiplier"].slider.value()), (9, 566))
        rows["XPMultiplier"].box.setValue(2.0)
        rows["TamingSpeedMultiplier"].box.setValue(4.0)
        self.assertEqual(tab.edits, {"XPMultiplier": 2.0, "TamingSpeedMultiplier": 4.0})
        tab.discard_changes()
        rows = self.sliders(tab)
        self.assertEqual(tab.edits, {})
        self.assertEqual(rows["XPMultiplier"].slider.value(), 566)
        self.assertEqual(rows["TamingSpeedMultiplier"].slider.value(), rows["TamingSpeedMultiplier"].slider.mark)
        self.assertFalse(tab.save.isEnabled())


if __name__ == "__main__":
    unittest.main()
