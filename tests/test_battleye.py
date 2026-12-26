"""BattlEye as a switch on a world's Settings tab (battleye): kept as a start option, never as a setting."""

import unittest

from sharever_connect import battleye
from sharever_connect.battleye import FLAG, KEY, in_launch, launch_with
from sharever_connect.settings_search import find_settings
from tests import test_world_settings_tab as world_tab

WITH = {**world_tab.EDITABLE, "launch": {"branch": "public", "flags": ["-ForceAllowCaveFlyers"]}}
WITHOUT = {**world_tab.EDITABLE, "launch": {"branch": "public", "flags": ["-nobattleye"]}}


class LaunchTests(unittest.TestCase):
    def test_a_world_runs_with_it_unless_its_start_options_say_no(self):
        for launch in ({}, None, {"branch": "public"}, {"flags": None}, WITH["launch"]):
            self.assertTrue(in_launch(launch), launch)
        self.assertFalse(in_launch(WITHOUT["launch"]))

    def test_other_start_options_stay_as_they_were(self):
        off = launch_with(WITH["launch"], False)
        self.assertEqual(off, {"branch": "public", "flags": ["-ForceAllowCaveFlyers", FLAG]})
        self.assertEqual(launch_with(off, False), off)
        self.assertEqual(launch_with(off, True), WITH["launch"])

    def test_connect_takes_the_flag_it_writes(self):
        from sharever_connect.ark_studio_config import launch
        self.assertEqual(launch(launch_with({}, False)), ("public", (FLAG,)))


class SwitchTests(world_tab.WorldSettingsTabTests):
    def row(self, tab):
        return next(row for row in tab.simple_rows if row.row.id == KEY)

    def test_it_shows_what_the_world_runs_with(self):
        self.assertTrue(self.tab(WITH).base[KEY])
        self.assertFalse(self.tab(WITHOUT).base[KEY])

    def test_no_switch_where_the_site_does_not_say(self):
        tab = self.tab({key: value for key, value in world_tab.EDITABLE.items() if key != "launch"})
        self.assertNotIn(KEY, [row.row.id for row in tab.simple_rows])

    def test_off_goes_as_a_start_option_and_never_as_a_setting(self):
        tab = self.tab(WITH)
        self.row(tab)
        tab.write({KEY: False})
        tab.save_changes()
        path, body = self.social.calls[-1]
        self.assertEqual(path, "worlds/update")
        self.assertEqual(body["launch"], {"branch": "public", "flags": ["-ForceAllowCaveFlyers", FLAG]})
        self.assertNotIn("settings", body)
        self.assertEqual(tab.edits, {})
        self.assertFalse(tab.base[KEY])
        self.assertIn("1 setting changed", self.toasts[-1][1])

    def test_with_another_change_both_go_in_one_save(self):
        tab = self.tab(WITHOUT)
        tab.write({KEY: True, "XPMultiplier": 3.0})
        tab.save_changes()
        body = self.social.calls[-1][1]
        self.assertEqual(body["launch"]["flags"], [])
        self.assertEqual(body["settings"], {"XPMultiplier": 3.0})

    def test_other_settings_leave_the_start_options_alone(self):
        tab = self.tab(WITH)
        tab.write({"XPMultiplier": 3.0})
        tab.save_changes()
        self.assertNotIn("launch", self.social.calls[-1][1])

    def test_a_profile_never_holds_it(self):
        tab = self.tab(WITH)
        tab.write({KEY: False})
        self.assertNotIn(KEY, dict(tab.current_profile().settings))

    def test_a_change_from_another_page_shows(self):
        tab = self.tab(WITH)
        tab.world_updated({"worldId": world_tab.WORLD, "expectedRevision": tab.revision,
                           "launch": WITHOUT["launch"]}, {"revision": 9})
        self.assertFalse(tab.base[KEY])

    def test_the_words_of_the_kick_find_it(self):
        for words in ("battleye", "anti cheat", "client not responding", "kicked"):
            self.assertIn(battleye.SETTING, find_settings([battleye.SETTING], words), words)


if __name__ == "__main__":
    unittest.main()
