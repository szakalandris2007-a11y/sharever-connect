"""The ARK settings search (0.5.6): other words, typing mistakes and the likeliest setting first."""
import unittest

from sharever_connect import battleye, level_lines
from sharever_connect.ark_catalog import catalog
from sharever_connect.settings_search import SAME, find_settings
from sharever_connect.views.settings_editor import engram_matches

FORM = [item for item in catalog().settings.values() if item.on_form] if isinstance(catalog().settings, dict) \
    else [item for item in catalog().settings if item.on_form]


def first(typed):
    found = find_settings(FORM, typed)
    return found[0].key if found else None


class SettingsSearch(unittest.TestCase):
    def test_other_words_find_the_setting_they_mean(self):
        for typed, key in {
                "gather": "HarvestAmountMultiplier", "farm": "HarvestAmountMultiplier",
                "xp": "XPMultiplier", "xp rate": "XPMultiplier", "incubation": "EggHatchSpeedMultiplier",
                "3rd person": "AllowThirdPersonPlayer", "gps": "ShowMapPlayerLocation",
                "day length": "NightTimeSpeedScale", "carry weight": "PerLevelStatsMultiplier_Player[7]",
                "drops": "SupplyCrateLootQualityMultiplier", "water": "PlayerCharacterWaterDrainMultiplier",
                "turret": "LimitTurretsNum", "boss": "OverrideOfficialDifficulty",
                "wyvern": "DinoCountMultiplier"}.items():
            self.assertEqual(first(typed), key, typed)

    def test_typing_mistakes_are_forgiven_in_longer_words(self):
        for typed, key in {"taiming": "TamingSpeedMultiplier", "harvst": "HarvestAmountMultiplier",
                           "crosshiar": "ServerCrosshair", "experiance": "XPMultiplier"}.items():
            self.assertEqual(first(typed), key, typed)
        self.assertEqual(find_settings(FORM, "zzzz-nothing"), [])
        self.assertEqual(find_settings(FORM, "  "), [])

    def test_names_keys_and_letters_in_any_case_still_find_it(self):
        for item in FORM:
            self.assertIn(item, find_settings(FORM, item.label), item.label)
            self.assertIn(item, find_settings(FORM, item.key), item.key)
        self.assertEqual(first("xpmultiplier"), "XPMultiplier")
        self.assertEqual(first("dino count"), "DinoCountMultiplier")

    def test_xp_does_not_bring_things_that_expire(self):
        self.assertFalse([item.label for item in find_settings(FORM, "xp") if "expire" in item.label])

    def test_every_key_it_names_exists(self):
        known = set(catalog().settings) if isinstance(catalog().settings, dict) \
            else {item.key for item in catalog().settings}
        self.assertFalse({key for _words, keys in SAME for key in keys} - known - {*level_lines.KEYS, battleye.KEY})

    def test_engram_points_per_level_is_found_by_its_words(self):
        self.assertTrue(engram_matches("engram points"))
        self.assertTrue(engram_matches("OverridePlayerLevelEngramPoints"))
        self.assertFalse(engram_matches("weight"))


if __name__ == "__main__":
    unittest.main()
