"""Mods acceptance fixture (M1/M3): the owner's Ragnarok + Primal Fear "Ascendant" pack, 16 mods, 3-player PvE on a
dedicated server, exactly as he gave it on 21 Dec. Imported as a World profile (mod order, GameUserSettings.ini,
Game.ini, every mod section), written back unchanged, checked by Mod Doctor's free rules and handed to the
Modpack Builder as the current pack. Only the local fake of sharever.app is called: nothing is downloaded."""

import io
import json
import unittest
import zipfile
from pathlib import Path

from sharever_connect import ark_profiles as profiles
from sharever_connect import mods_api
from sharever_connect.mods_api import ModEntry
from tests.fake_mods_server import FakeModsServer

HERE = Path(__file__).resolve().parent
GUS = (HERE / "fixtures_ascendant_gus.ini").read_text(encoding="utf-8")
GAME = (HERE / "fixtures_ascendant_game.ini").read_text(encoding="utf-8")
# Load order as given: Primal Fear first, its expansions, then the quality-of-life and building mods.
ORDER = ("839162288", "1315573129", "1681125667", "2200048898", "899987403", "2845758764", "3530809979",
         "2228125546", "1999447172", "1404697612", "889745138", "1609138312", "1428596566", "2863707757",
         "1814953878", "821530042")
TELEPORTERS = 15   # AwesomeTeleporters' own lines


def server_zip():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini", GUS)
        archive.writestr("ShooterGame/Saved/Config/WindowsServer/Game.ini", GAME)
    return data.getvalue()


class AscendantImportTests(unittest.TestCase):
    def check(self, profile):
        self.assertEqual(profile.counts(), {"mods": 16, "settings": 33, "resources": 10, "sections": 5,
                                            "fields": 21, "other": 0})
        self.assertEqual(tuple(mod[0] for mod in profile.mods), ORDER, "the load order is kept exactly")
        self.assertEqual(profile.kind, "world")
        self.assertEqual(profile.left_out, ())
        settings = dict(profile.settings)
        for key, value in (("serverPVE", "True"), ("OverrideOfficialDifficulty", "5.0"), ("TamingSpeedMultiplier",
                           "5.0"), ("ItemStackSizeMultiplier", "10.0"), ("EggHatchSpeedMultiplier", "20.0"),
                           ("BabyMatureSpeedMultiplier", "10.0"), ("BabyCuddleIntervalMultiplier", "0.04"),
                           ("BabyImprintAmountMultiplier", "2.0"), ("PerLevelStatsMultiplier_Player[7]", "3.0")):
            self.assertEqual(settings.get(key), value, key)
        sections = dict((name, dict(fields)) for name, fields in profile.sections)
        self.assertEqual(set(sections), {"PrimalFearExtinctionExpansion", "AwesomeSpyGlass", "DinoStorage2",
                                         "AutoEngrams", "AwesomeTeleporters"})
        self.assertEqual(len(sections["AwesomeTeleporters"]), TELEPORTERS)
        self.assertEqual(sections["AwesomeTeleporters"]["MaxTeleportersPerTribe"], "10")
        self.assertEqual(sections["DinoStorage2"]["EnableEggGeneration"], "True")
        berries = [row for row in profile.resources if "Berry" in str(row)]
        self.assertEqual(len(berries), 6)

    def test_a_server_folder_zip(self):
        self.check(profiles.read("ascendant.zip", server_zip()))

    def test_the_two_files_pasted(self):
        self.check(profiles.read("", GUS + "\n" + GAME))

    def test_written_back_and_read_again_unchanged(self):
        first = profiles.read("", GUS + "\n" + GAME)
        doc = profiles.export(first, "world", "Ascendant")
        self.assertEqual((doc["format"], doc["version"], doc["kind"]), ("sharever.world", 3, "world"))
        again = profiles.read("ascendant.sharever.world", json.dumps(doc))
        self.assertEqual(first.mods, again.mods)
        self.assertEqual(dict(first.settings), dict(again.settings))
        self.assertEqual(first.resources, again.resources)
        self.assertEqual(first.sections, again.sections)

    def test_view_as_ini_has_every_line_on_its_own(self):
        profile = profiles.read("", GUS + "\n" + GAME)
        gus = profiles.ini_text(profile, "GameUserSettings.ini")
        game = profiles.ini_text(profile, "Game.ini")
        for line in ("AutoSavePeriodMinutes=15.0", "[AwesomeTeleporters]", "TeleportersAreTransmitters=0"):
            self.assertIn(line + "\n", gus)
        for line in ("BabyImprintAmountMultiplier=2.0", "SupplyCrateLootQualityMultiplier=1.0"):
            self.assertIn(line + "\n", game)
        self.assertEqual(game.count("HarvestResourceItemAmountClassMultipliers="), 10)


class AscendantModsRoutesTests(unittest.TestCase):
    def setUp(self):
        self.server = FakeModsServer()
        self.api = mods_api.ModsApi(self.server.post)
        profile = profiles.read("", GUS + "\n" + GAME)
        self.entries = [ModEntry(mod_id, title or "", True) for mod_id, title, *_ in profile.mods]

    def test_doctor_rules_run_on_all_16_free(self):
        answer = self.api.doctor(self.entries, ai=False, map_id="Ragnarok")
        sent = self.server.calls[-1][1]
        self.assertEqual([m["id"] for m in sent["mods"]], list(ORDER))
        self.assertIs(sent["ai"], False)
        self.assertEqual(self.server.used["doctor"], 0, "the free rules spend nothing of today's allowance")
        self.assertIn(answer.label, mods_api.LABELS)

    def test_the_pack_goes_to_the_builder_as_it_is(self):
        conversation = mods_api.Conversation()
        reply = self.api.build(conversation, "Something close to this pack, for 3 players on PvE",
                               brief={"mapId": "Ragnarok", "players": 3, "style": "relaxed"},
                               current_pack=self.entries)
        sent = self.server.calls[-1][1]
        self.assertEqual([m["id"] for m in sent["currentPack"]], list(ORDER))
        self.assertEqual(sent["brief"]["players"], 3)
        self.assertTrue(reply.reply)

    def test_saved_as_a_list_it_keeps_order_and_settings(self):
        profile = profiles.read("", GUS + "\n" + GAME)
        made = self.api.save(name="Ascendant", mods=self.entries, kind="world",
                             settings=mods_api.Settings(ini=profiles.ini_text(profile, "GameUserSettings.ini"),
                                                        game_ini=profiles.ini_text(profile, "Game.ini"),
                                                        map_id="Ragnarok"))
        back = self.api.get(made.id)
        self.assertEqual(tuple(entry.id for entry in back.mods), ORDER)
        self.assertEqual(back.settings.map_id, "Ragnarok")
        self.assertIn("[AwesomeTeleporters]", back.settings.ini)


if __name__ == "__main__":
    unittest.main()
