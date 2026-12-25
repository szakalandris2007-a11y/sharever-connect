"""Plan M1 (20 Dec): ARK settings and mod profiles. The Ragnarok + Primal Fear sample: 11 mods, 33 general
settings, 10 resource rows and 5 mod sections (21 fields), read from a ZIP, the two INI files, a paste, an
ActiveMods line, Workshop IDs and sharever.world v1 to v3, and written back without changing a line."""

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from sharever_connect import ark_profiles as profiles
from sharever_connect.ark_profiles import ImportProblem, Library, Profile

HERE = Path(__file__).resolve().parent
GUS = (HERE / "fixtures_ragnarok_profile_gus.ini").read_text(encoding="utf-8")
GAME = (HERE / "fixtures_ragnarok_profile_game.ini").read_text(encoding="utf-8")
SECTIONS = json.loads((HERE / "fixtures_ragnarok_mod_sections.json").read_text(encoding="utf-8"))


def sample_zip():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("WindowsServer/GameUserSettings.ini", GUS)
        archive.writestr("WindowsServer/Game.ini", GAME)
        archive.writestr("WindowsServer/readme.txt", "not read")
    return data.getvalue()


class ReadTests(unittest.TestCase):
    def check_sample(self, profile):
        counts = profile.counts()
        self.assertEqual(counts["mods"], 11)
        self.assertEqual(counts["settings"], 33)
        self.assertEqual(counts["resources"], 10)
        self.assertEqual(counts["sections"], 5)
        self.assertEqual(counts["fields"], 21)
        self.assertEqual(profile.mods[0][0], "839162288", "load order kept: Primal Fear first")
        self.assertEqual(profile.mods[0][1], "Primal Fear" if profiles.mod_name("839162288") else "")
        left = dict(profile.left_out)
        self.assertIn("ServerAdminPassword", left, "passwords are never read in")
        self.assertIn("SessionName", left)
        self.assertNotIn("ServerAdminPassword", json.dumps(profiles.export(profile)))

    def test_a_zip_of_a_server_folder(self):
        self.check_sample(profiles.read("server.zip", sample_zip()))

    def test_the_two_files_pasted_together(self):
        self.check_sample(profiles.read("", GUS + "\n" + GAME))

    def test_one_file_at_a_time(self):
        gus = profiles.read("GameUserSettings.ini", GUS.encode("utf-8"))
        self.assertEqual(gus.counts()["sections"], 5)
        self.assertEqual(gus.counts()["resources"], 0)
        game = profiles.read("Game.ini", GAME.encode("utf-8-sig"))
        self.assertEqual(game.counts()["resources"], 10)
        self.assertEqual(game.counts()["settings"], 9)

    def test_an_activemods_line_and_workshop_ids(self):
        line = profiles.read("", "ActiveMods=839162288,1681125667,839162288")
        self.assertEqual([m[0] for m in line.mods], ["839162288", "1681125667"])
        self.assertEqual(line.kind, "mods")
        ids = profiles.read("", "https://steamcommunity.com/sharedfiles/filedetails/?id=889745138\n1404697612")
        self.assertEqual([m[0] for m in ids.mods], ["889745138", "1404697612"])

    def test_sharever_world_v1_v2_and_v3(self):
        v1 = {"format": "sharever.world", "version": 1, "game": "ark_se", "catalogVersion": 1, "name": "Old",
              "mapId": "Ragnarok", "settings": {"XPMultiplier": 2, "serverPVE": True}, "iniOverrides": "",
              "mods": [{"id": "839162288", "label": "Primal Fear", "enabled": True}]}
        one = profiles.read("old.json", json.dumps(v1))
        self.assertEqual((one.map_id, one.values["XPMultiplier"], one.values["serverPVE"]), ("Ragnarok", "2", "True"))
        v2 = dict(v1, version=2, gameIniOverrides=GAME.split("\n", 1)[0] + "\n" +
                  'HarvestResourceItemAmountClassMultipliers=(ClassName="PrimalItemResource_Metal_C",Multiplier=2.0)\n',
                  launch={"branch": "public", "flags": []})
        self.assertEqual(profiles.read("x", json.dumps(v2)).counts()["resources"], 1)
        sample = profiles.read("server.zip", sample_zip())
        v3 = profiles.export(replace_map(sample, "Ragnarok"), "world", "Ragnarok PF")
        self.assertEqual((v3["format"], v3["version"], v3["kind"]), ("sharever.world", 3, "world"))
        again = profiles.read("x.sharever.world", json.dumps(v3))
        self.check_sample_lines(sample, again)
        with self.assertRaises(ImportProblem):
            profiles.read("x", json.dumps(dict(v1, version=9)))

    def test_untameable_creatures_from_before_0_5_5_become_lines(self):
        """Up to 0.5.4 it was one value among the settings; a saved profile or shared file may still hold it."""
        old = {"format": "sharever.world", "version": 3, "game": "ark_se", "kind": "world", "name": "Old",
               "settings": {"XPMultiplier": 2,
                            "PreventDinoTameClassNames": '"Rex_Character_BP_C", Dodo_Character_BP_C'}}
        profile = profiles.read("old.sharever.world", json.dumps(old))
        self.assertEqual((dict(profile.settings), profile.left_out), ({"XPMultiplier": "2"}, ()))
        lines = ("[/script/shootergame.shootergamemode]\nPreventDinoTameClassNames=\"Rex_Character_BP_C\"\n"
                 "PreventDinoTameClassNames=\"Dodo_Character_BP_C\"\n")
        self.assertEqual(profiles.overrides(profile), ("", lines))
        again = profiles.read("x.sharever.world", json.dumps(profiles.export(profile)))
        self.assertEqual(profiles.overrides(again), ("", lines))

    def test_a_lists_line_pasted_without_its_header_goes_where_ark_reads_it(self):
        for line in ('PreventDinoTameClassNames="Rex_Character_BP_C"',
                     'NPCReplacements=(FromClassName="Rex_Character_BP_C",ToClassName="")'):
            self.assertEqual(profiles.overrides(profiles.read("", line)),
                             ("", f"[/script/shootergame.shootergamemode]\n{line}\n"))

    def check_sample_lines(self, first, second):
        self.assertEqual(first.mods, second.mods)
        self.assertEqual(dict(first.settings), dict(second.settings))
        self.assertEqual(first.resources, second.resources)
        self.assertEqual(first.sections, second.sections)

    def test_nothing_useful_is_said_plainly(self):
        for text in ("", "hello there", "{not json"):
            with self.assertRaises(ImportProblem):
                profiles.read("", text)
        with self.assertRaises(ImportProblem):
            profiles.read("x.zip", b"PK\x03\x04broken")

    def test_a_zip_without_ini_files_is_refused(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("notes.txt", "x")
        with self.assertRaises(ImportProblem):
            profiles.read("x.zip", data.getvalue())


def replace_map(profile, map_id):
    from dataclasses import replace
    return replace(profile, map_id=map_id)


class ModSectionTests(unittest.TestCase):
    def test_version_1_alone_still_has_its_21_fields_in_5_sections(self):
        from sharever_connect import mod_descriptor
        doc = json.loads((mod_descriptor.ASSETS / "ark-mod-settings-v1.json").read_text(encoding="utf-8"))
        read = [mod_descriptor.read_mod(mod_id, mod, 1) for mod_id, mod in doc["mods"].items()]
        self.assertEqual([wrong for _info, wrong in read], [[]] * 5)
        self.assertEqual(len({info.section for info, _wrong in read}), 5)
        self.assertEqual(sum(len(info.fields) for info, _wrong in read), 21)
        for info, _wrong in read:
            self.assertIn(info.section.casefold(), profiles.mod_infos(), "found by its section as before")

    def test_inverted_switches_show_what_the_fixture_expects(self):
        info = profiles.mod_infos()["primalfearextinctionexpansion"]
        shown = {f.label: profiles.switch_shows(f, dict(SECTIONS["sections"][info.section])[f.key]) for f in info.fields}
        self.assertEqual(shown, SECTIONS["expected"]["switchesShown"])

    def test_round_trip_keeps_every_line_and_its_form(self):
        sample = profiles.read("", GUS)
        written = profiles.ini_text(sample, profiles.GUS)
        for section, pairs in SECTIONS["sections"].items():
            block = [f"{key}={value}" for key, value in pairs]
            text = "\n".join([f"[{section}]"] + block)
            self.assertIn(text, written, section)

    def test_an_existing_line_keeps_its_form_and_a_new_one_uses_write(self):
        info = profiles.mod_infos()["awesometeleporters"]
        field = next(f for f in info.fields if f.key == "AllowCorpseFinder")
        self.assertEqual(profiles.written(field, True, "0"), "1")
        self.assertEqual(profiles.written(field, True), "1")
        pf = profiles.mod_infos()["primalfearextinctionexpansion"]
        titans = next(f for f in pf.fields if f.key == "DisableVanillaTitans")
        # Inverted: the switch "Allow vanilla Titans" on writes DisableVanillaTitans=false, in the line's form.
        self.assertEqual(profiles.written(titans, True, "True"), "False")
        self.assertEqual(profiles.written(titans, True, "true"), "false")
        self.assertEqual(profiles.written(titans, False, "FALSE"), "TRUE")
        self.assertEqual(profiles.written(titans, False), "True")
        sample = profiles.read("", GUS)
        changed = profiles.set_field(sample, "PrimalFearExtinctionExpansion", titans, True)
        self.assertEqual(changed.section("PrimalFearExtinctionExpansion")["DisableVanillaTitans"], "False")
        keys = [k for k, _v in dict(changed.sections)["PrimalFearExtinctionExpansion"]]
        self.assertEqual(keys, [k for k, _v in SECTIONS["sections"]["PrimalFearExtinctionExpansion"]], "same place")

    def test_numbers_are_whole_and_not_below_their_minimum(self):
        field = next(f for f in profiles.mod_infos()["awesometeleporters"].fields if f.key == "TeleportCooldown")
        self.assertEqual(profiles.written(field, 45.0), "45")
        with self.assertRaises(ValueError):
            profiles.written(field, -1)

    def test_no_mod_field_counts_as_changed_without_a_baseline(self):
        sample = profiles.read("", GUS)
        for group in profiles.review(sample):
            if group.key.startswith("section:"):
                self.assertFalse(any(row.changed for row in group.rows), group.title)
                self.assertTrue(group.gated)


class ReviewTests(unittest.TestCase):
    def test_groups_of_the_sample(self):
        sample = replace_map(profiles.read("server.zip", sample_zip()), "Ragnarok")
        groups = profiles.review(sample)
        keys = [group.key for group in groups]
        self.assertEqual(keys[:2], ["map", "mods"])
        general = [g for g in groups if g.key.startswith("general:")]
        self.assertEqual(sum(len(g.rows) for g in general), 33)
        self.assertEqual({g.title for g in general} <= {"Progress", "Farming", "Breeding", "Players", "World"}, True)
        farming = next(g for g in general if g.title == "Farming")
        self.assertIn("CropGrowthSpeedMultiplier", [row.key for row in farming.rows], "the one per-key exception")
        resources = next(g for g in groups if g.key == "resources")
        self.assertEqual(resources.summary, "Harvest amounts · 10 resources")
        self.assertEqual(resources.rows[0].label, "Metal")
        spyglass = next(g for g in groups if g.key == "section:AwesomeSpyGlass")
        self.assertIn("SpyGlass admin settings", spyglass.note)

    def test_a_value_set_to_the_default_gets_no_dot(self):
        imported = profiles.read("", "[ServerSettings]\nDayCycleSpeedScale=1.0\nXPMultiplier=2\n")
        rows = {row.key: row for group in profiles.review(imported) for row in group.rows}
        self.assertFalse(rows["DayCycleSpeedScale"].changed)
        self.assertTrue(rows["XPMultiplier"].changed)

    def test_review_shows_the_difference_from_the_draft(self):
        imported = profiles.read("", "[ServerSettings]\nXPMultiplier=2\nTamingSpeedMultiplier=3\n")
        current = Profile(settings=(("XPMultiplier", "2.0"),))
        rows = {row.key: row for group in profiles.review(imported, current) for row in group.rows}
        self.assertFalse(rows["XPMultiplier"].differs, "2 and 2.0 are the same")
        self.assertTrue(rows["TamingSpeedMultiplier"].differs)

    def test_apply_takes_only_the_kept_groups(self):
        sample = replace_map(profiles.read("server.zip", sample_zip()), "Ragnarok")
        current = Profile(map_id="TheIsland", settings=(("XPMultiplier", "1.0"),))
        kept = profiles.apply(current, sample, {"mods", "general:Progress"})
        self.assertEqual(kept.map_id, "TheIsland")
        self.assertEqual(len(kept.mods), 11)
        self.assertEqual(kept.values["XPMultiplier"], "3.0")
        self.assertNotIn("MatingIntervalMultiplier", kept.values)
        self.assertEqual(kept.resources, ())
        everything = profiles.apply(current, sample, {g.key for g in profiles.review(sample)})
        self.assertEqual(everything.counts(), dict(sample.counts()))


class GateTests(unittest.TestCase):
    def test_without_the_server_capability_no_ini_line_goes_out(self):
        sample = profiles.read("server.zip", sample_zip())
        settings, mods, gus, game, held = profiles.outgoing(sample, False)
        self.assertIsNone(gus)
        self.assertIsNone(game)
        self.assertTrue(held)
        self.assertEqual(len(settings), 33)
        self.assertEqual(len(mods), 11)
        settings, mods, gus, game, held = profiles.outgoing(sample, True)
        self.assertFalse(held)
        self.assertIn("[AwesomeTeleporters]", gus)
        self.assertNotIn("ActiveMods", gus, "mods travel as mods")
        self.assertIn("HarvestResourceItemAmountClassMultipliers", game)
        self.assertNotIn("XPMultiplier", gus, "catalog settings travel as settings")


class LibraryTests(unittest.TestCase):
    def test_save_list_and_delete(self):
        with tempfile.TemporaryDirectory() as folder:
            library = Library(Path(folder) / "profiles")
            sample = replace_map(profiles.read("server.zip", sample_zip()), "Ragnarok")
            first = library.save(sample, "world", "Ragnarok PF")
            library.save(sample, "mods", "Ragnarok PF")
            entries = library.entries()
            self.assertEqual(len(entries), 2)
            mods_only = next(p for path, p in entries if p.kind == "mods")
            self.assertEqual((len(mods_only.mods), mods_only.settings), (11, ()))
            world = next(p for path, p in entries if p.kind == "world")
            self.assertEqual(world.counts()["fields"], 21)
            library.delete(first)
            self.assertEqual(len(library.entries()), 1)
            library.delete(Path(folder) / "elsewhere.sharever.world")   # only its own folder


class DamagedFileTests(unittest.TestCase):
    """A file from anywhere: whatever it holds, reading it ends in ImportProblem's plain words, never a crash."""

    def test_damaged_zips_and_odd_files_only_say_they_cant_be_read(self):
        import io
        import random
        import zipfile
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("Game.ini", "[/script/shootergame.shootergamemode]\nbUseSingleplayerSettings=True\n" * 50)
        good = packed.getvalue()
        rng = random.Random(3)
        samples = [b"[" * 5000 + b"]" * 5000, bytes(range(256)) * 100, b'{"version": 3, "settings": [1,2']
        for _ in range(400):
            damaged = bytearray(good)
            for _ in range(rng.randint(1, 20)):
                damaged[rng.randrange(len(damaged))] = rng.randrange(256)
            samples.append(bytes(damaged))
        for data in samples:
            for name in ("x.zip", "Game.ini", "w.sharever-world.json"):
                try:
                    profiles.read(name, data)
                except profiles.ImportProblem:
                    pass


if __name__ == "__main__":
    unittest.main()
