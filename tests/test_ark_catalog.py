"""Worlds plan step 0 (offline part): the catalog's labels, Help lines and categories are in the app, matched by
key to the server's catalog v2."""
import json
import unittest

from sharever_connect import ark_catalog
from sharever_connect.ark_catalog import CATEGORIES, QUICK_PARTS, SECRETS, build, catalog, plain


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = catalog()

    def test_the_two_files_name_the_same_settings_and_switches(self):
        self.assertEqual(self.catalog.version, 2)
        self.assertEqual(len(self.catalog.settings), 363)
        self.assertEqual(self.catalog.missing_labels, ())
        self.assertEqual(self.catalog.extra_labels, ())
        self.assertEqual(len(self.catalog.switches), 17)
        labels = json.loads(ark_catalog.LABELS.read_text(encoding="utf-8"))
        self.assertEqual(set(labels["launchFlags"]), {switch.flag for switch in self.catalog.switches})
        self.assertEqual(len(self.catalog.maps), 12)

    def test_339_on_a_form_24_as_ini_lines(self):
        # build26: engram points per level is one line per level, so it left the form (sharever.app 8d59454).
        # 0.5.5: PreventDinoTameClassNames is one line per creature, so it left it too (Creatures has it).
        self.assertEqual(len(self.catalog.form()), 339)
        self.assertEqual(len(self.catalog.ini_only()), 24)
        self.assertIn("OverridePlayerLevelEngramPoints", {item.key for item in self.catalog.ini_only()})
        self.assertEqual([item.key for item in self.catalog.ini_only() if item.type != "structured"],
                         ["PreventDinoTameClassNames"])
        self.assertTrue(all(item.repeatable for item in self.catalog.ini_only()))

    def test_every_setting_reads_well(self):
        for item in self.catalog.settings.values():
            self.assertTrue(item.label and item.label != item.key or item.key.istitle(), item.key)
            self.assertIn(item.category, CATEGORIES, item.key)
            self.assertIn(item.tier, ("quick", "all", "advanced"), item.key)
            self.assertNotIn("`", item.help, item.key)
        for switch in self.catalog.switches:
            self.assertTrue(switch.label and switch.label != switch.flag, switch.flag)

    def test_twelve_categories_and_the_sixteen_quick_settings_in_the_plans_parts(self):
        groups = self.catalog.by_category()
        self.assertEqual(tuple(groups), CATEGORIES)
        self.assertEqual(sum(len(rows) for rows in groups.values()), 339)
        quick = {key for item in self.catalog.settings.values() if item.tier == "quick" for key in [item.key]}
        self.assertEqual(quick, {key for _, keys in QUICK_PARTS for key in keys})
        self.assertEqual(len(quick), 16)   # the plan's 14, and stack size with carry weight (the owner, 20 Dec)
        self.assertEqual([name for name, _ in self.catalog.quick_parts()],
                         ["Progress", "Breeding", "World", "Players and rules", "Items and carrying"])
        self.assertEqual(self.catalog.setting("XPMultiplier").suggested, (0.1, 20, 0.1))

    def test_ragnarok_only_settings_show_only_on_ragnarok(self):
        only = {item.key for item in self.catalog.settings.values() if item.maps}
        self.assertEqual(only, {"AllowMultipleTamedUnicorns", "EnableVolcano", "UnicornSpawnInterval",
                                "VolcanoIntensity", "VolcanoInterval"})
        self.assertEqual(len(self.catalog.form("TheIsland")), 334)
        self.assertEqual(len(self.catalog.form("Ragnarok")), 339)
        self.assertNotIn("EnableVolcano", {item.key for item in self.catalog.form("TheIsland")})

    def test_no_secret_is_in_the_catalog(self):
        for key in SECRETS:
            self.assertIsNone(self.catalog.setting(key))

    def test_help_lines_lose_the_wikis_code_marks(self):
        self.assertEqual(plain("If `True`, logs  all admin commands."), "If True, logs all admin commands.")

    def test_a_key_on_one_side_only_is_reported(self):
        studio = {"catalogVersion": 2, "launchFlags": [], "maps": [],
                  "settings": [{"key": "A", "type": "boolean", "file": "f", "section": "s", "repeatable": False}]}
        made = build(studio, {"settings": {"B": {"label": "B"}}})
        self.assertEqual((made.missing_labels, made.extra_labels), (("A",), ("B",)))
        self.assertEqual(made.setting("A").label, "A", "a missing label falls back to the key, never blank")



class OverrideTests(unittest.TestCase):
    """Planning, 15 Dec: catalog-overrides-v1.json replaces labels and Help lines by key; Sharever's new-world and
    play-style values are shown where they differ from ARK's documented default, and never written."""

    STUDIO = {"catalogVersion": 2, "launchFlags": ["-A", "-B"], "maps": [],
              "settings": [{"key": "A", "type": "boolean", "file": "f", "section": "s", "repeatable": False},
                           {"key": "B", "type": "float", "file": "f", "section": "s", "repeatable": False}]}
    LABELS = {"settings": {"A": {"label": "Old A", "help": "Old help A", "category": "World", "tier": "all"},
                           "B": {"label": "Old B", "help": "Old help B", "category": "World", "tier": "all"}},
              "launchFlags": {"-A": {"label": "Old -A", "help": "h"}, "-B": {"label": "Old -B", "help": "h"}}}

    def test_overrides_win_by_key_and_an_unnamed_key_keeps_the_catalogs_words(self):
        made = build(self.STUDIO, self.LABELS, {"settings": {"A": {"label": "New A", "help": "New help A"},
                                                             "Z": {"label": "Unknown", "help": "x"}},
                                                "launchFlags": {"-A": {"label": "New -A", "help": "New h"}}})
        self.assertEqual((made.setting("A").label, made.setting("A").help), ("New A", "New help A"))
        self.assertEqual((made.setting("B").label, made.setting("B").help), ("Old B", "Old help B"))
        self.assertEqual(made.setting("A").category, "World", "only words are overridden")
        self.assertEqual([s.label for s in made.switches], ["New -A", "Old -B"])
        self.assertIsNone(made.setting("Z"), "a key the server doesn't know is not added")
        self.assertEqual(self.LABELS["settings"]["A"]["label"], "Old A", "the labels file is not changed")

    def test_no_help_line_from_the_wiki_is_in_the_source(self):
        """ark.wiki.gg's text is under a non-commercial licence, which GPL source can't include: the labels file has
        no Help lines, and every one shown is Connect's own."""
        labels = json.loads(ark_catalog.LABELS.read_text(encoding="utf-8"))
        for part in ("settings", "launchFlags"):
            self.assertEqual([key for key, row in labels[part].items() if "help" in row], [])
        self.assertIn("No text is taken", labels["source"]["use"])
        shipped = catalog()
        self.assertEqual([item.key for item in shipped.settings.values() if not item.help], [])
        self.assertEqual([item.flag for item in shipped.switches if not item.help], [])

    def test_the_shipped_overrides_name_every_setting_and_switch(self):
        overrides = json.loads(ark_catalog.OVERRIDES.read_text(encoding="utf-8"))
        shipped = catalog()
        self.assertEqual(set(overrides["settings"]), set(shipped.settings))
        self.assertEqual(set(overrides["launchFlags"]), {switch.flag for switch in shipped.switches})
        for key, words in overrides["settings"].items():
            self.assertEqual((shipped.setting(key).label, shipped.setting(key).help),
                             (words["label"], ark_catalog.plain(words["help"])), key)
        self.assertEqual(shipped.setting("serverPVE").label, "PvE")

    def test_new_worlds_and_play_styles_show_where_they_differ_from_the_game(self):
        shipped = catalog()
        self.assertEqual(shipped.setting("serverPVE").sharever_line(), "New worlds: On")
        self.assertEqual(shipped.setting("AllowSharedConnections").sharever_line(), "New worlds: On")
        self.assertEqual(shipped.setting("XPMultiplier").sharever_line(),
                         "Relaxed with friends: 2× · Boosted: 3×")
        self.assertEqual(shipped.setting("TamingSpeedMultiplier").sharever_line(),
                         "Relaxed with friends: 3× · Boosted: 6×")
        self.assertEqual(shipped.setting("HarvestAmountMultiplier").sharever_line(),
                         "Relaxed with friends: 2× · Boosted: 4×")
        self.assertEqual(shipped.setting("DayCycleSpeedScale").sharever_line(), "", "the game's default: no line")

    def test_a_sharever_value_equal_to_the_games_default_shows_nothing(self):
        self.assertTrue(ark_catalog.same_value("True", "true", "boolean"))
        self.assertTrue(ark_catalog.same_value("2", "2.0", "float"))
        self.assertFalse(ark_catalog.same_value("True", None, "boolean"), "no documented default: always shown")

    def test_the_sharever_values_are_never_written(self):
        import inspect
        from sharever_connect import ark_studio_config
        source = inspect.getsource(ark_studio_config)
        for name in ("NEW_WORLD", "PRESETS", "sharever_values", "sharever_line"):
            self.assertNotIn(name, source)


if __name__ == "__main__":
    unittest.main()
