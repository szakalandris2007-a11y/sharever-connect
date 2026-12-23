"""Handover safety (20 Dec, the owner: "nothing may be lost, no throwback"): the mod sections and per-class rows a
host applied travel inside the save as a cross-check (sharever.app stays the source), the next host compares,
and lines sharever.app never sent are named instead of silently staying behind. A → B → A with real packages
and the applied-INI records Connect keeps; the INIs themselves are written here as Studio would write them."""

import json
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path

from sharever_connect import travel, world_handoff, world_saves
from sharever_connect.ark_worlds import World
from tests.test_handover import KEY, WORLD_ID, write_saves

GUS = """[ServerSettings]
XPMultiplier=1.5
ServerAdminPassword=secret
[AwesomeTeleporters]
TeleportCooldown=30
AllowFindDinos=1
[DinoStorage2]
EnableEggGeneration=True
"""
GAME = """[/script/shootergame.shootergamemode]
MatingIntervalMultiplier=0.1
HarvestResourceItemAmountClassMultipliers=(ClassName="PrimalItemResource_Wood_C",Multiplier=2.0)
HarvestResourceItemAmountClassMultipliers=(ClassName="PrimalItemResource_Stone_C",Multiplier=2.0)
"""
SERVER_OWNED = [[["ServerSettings", "XPMultiplier", [], ["1.5"]], ["AwesomeTeleporters", "TeleportCooldown", [], ["30"]],
                 ["AwesomeTeleporters", "AllowFindDinos", [], ["1"]], ["DinoStorage2", "EnableEggGeneration", [], ["True"]]],
                [["/script/shootergame.shootergamemode", "HarvestResourceItemAmountClassMultipliers", [], []]]]


def applied(install, gus, game, owned=SERVER_OWNED, world_id=WORLD_ID):
    """studio/applied.json and its staged copy, as StudioEngine._commit leaves them."""
    state = Path(install) / "studio"
    job = "ini-txn-" + uuid.uuid4().hex
    (state / job).mkdir(parents=True)
    (state / job / "after-0").write_text(gus, encoding="utf-8")
    (state / job / "after-1").write_text(game, encoding="utf-8")
    (state / "applied.json").write_text(json.dumps({"job": job, "plan": {"scope": [world_id, 1, 1]},
                                                    "changes": owned}), encoding="utf-8")


class CarriedLinesTests(unittest.TestCase):
    def test_mod_sections_and_class_rows_travel_secrets_and_plain_settings_dont(self):
        self.assertEqual(travel.carried_lines(GUS), ["[AwesomeTeleporters] TeleportCooldown=30",
                                                     "[AwesomeTeleporters] AllowFindDinos=1",
                                                     "[DinoStorage2] EnableEggGeneration=True"])
        rows = travel.carried_lines(GAME)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all("ClassName" in row for row in rows))
        self.assertNotIn("secret", " ".join(travel.carried_lines(GUS)))


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.a, self.b = self.root / "pc-a", self.root / "pc-b"
        self.world_a = World(KEY, "TheIsland", "Crew Island", str(self.a), studio=True)
        self.world_b = World(KEY, "TheIsland", "Crew Island", str(self.b), studio=True)
        write_saves(self.world_a)
        write_saves(self.world_b, b"older")

    def hop(self, source, target, epoch, *, target_gus=GUS, target_game=GAME):
        """source packs its newest save with its applied lines; target takes it in, applies, and checks."""
        snapshot, _ = world_saves.take(source, "pre-stop")
        lines, _ = travel.applied_lines(source.install, WORLD_ID)
        package = world_handoff.export_package(source, snapshot, Path(source.install) / "out", world_id=WORLD_ID,
                                               host_epoch=epoch, ini_lines=lines)
        package = world_handoff.read_package(package.path, sha256=package.sha256, size=package.size)
        world_handoff.install_package(target, package, latest=True)
        travel.arrived(target.install, package)
        applied(target.install, target_gus, target_game)   # what sharever.app's revision renders there
        return package, travel.ini_check(target.install, WORLD_ID)

    def test_a_to_b_to_a_keeps_save_settings_and_rows_identical(self):
        applied(self.a, GUS, GAME)
        package, check = self.hop(self.world_a, self.world_b, 4)
        self.assertEqual(package.ini_lines, {"gus": travel.carried_lines(GUS), "game": travel.carried_lines(GAME)})
        self.assertTrue(check["matched"], check)
        back, check = self.hop(self.world_b, self.world_a, 5)
        self.assertTrue(check["matched"], check)
        self.assertEqual(world_saves.snapshots(self.world_a)[-1].files, world_saves.snapshots(self.world_b)[-1].files,
                         "the same save files on both PCs after A → B → A")
        self.assertEqual(travel.ini_check_words(travel.last_ini_check(self.a))[1], "success")

    def test_a_difference_after_the_hop_is_named_not_merged(self):
        applied(self.a, GUS, GAME)
        changed = GAME.replace('Stone_C",Multiplier=2.0', 'Stone_C",Multiplier=9.0')
        _package, check = self.hop(self.world_a, self.world_b, 4, target_gus=GUS.replace("[DinoStorage2]\n"
                                   "EnableEggGeneration=True\n", ""), target_game=changed)
        self.assertFalse(check["matched"])
        self.assertEqual(check["missing"], ["[dinostorage2] enableegggeneration"])
        self.assertEqual(len(check["different"]), 1)
        words, tone = travel.ini_check_words(travel.last_ini_check(self.b))
        self.assertEqual(tone, "warning")
        self.assertIn("1 differ, 1 missing", words)

    def test_lines_sharever_never_sent_are_named_before_they_stay_behind(self):
        applied(self.a, GUS, GAME, owned=[[["ServerSettings", "XPMultiplier", [], ["1.5"]]], []])
        kept = travel.local_only(self.a, WORLD_ID)
        self.assertEqual(len(kept), 5, kept)
        words, tone = travel.local_only_words(self.a)
        self.assertEqual(tone, "warning")
        self.assertTrue(words.startswith("5 lines in GameUserSettings.ini and Game.ini live only on this PC\n"), words)
        applied(self.a, GUS, GAME)
        self.assertIsNone(travel.local_only_words(self.a), "everything from sharever.app: nothing to say")

    def test_diagnostics_says_whether_the_last_handover_matched(self):
        from types import SimpleNamespace
        from sharever_connect.views.diagnostics import settings_travel
        applied(self.a, GUS, GAME)
        self.hop(self.world_a, self.world_b, 4)
        crew = SimpleNamespace(install=lambda: self.b)
        self.assertEqual(settings_travel(crew),
                         ("Last handover: the world’s settings matched the last host’s", "success"))
        self.assertIsNone(settings_travel(SimpleNamespace(install=lambda: None)))

    def test_an_old_package_without_lines_and_a_damaged_list_are_simply_unchecked(self):
        self.assertIsNone(travel.clean_ini_lines({"gus": ["no bracket"], "game": []}))
        self.assertIsNone(travel.clean_ini_lines(["x"]))
        snapshot, _ = world_saves.take(self.world_a, "pre-stop")
        package = world_handoff.export_package(self.world_a, snapshot, self.root / "old", world_id=WORLD_ID,
                                               host_epoch=4)
        self.assertIsNone(package.ini_lines)
        travel.arrived(self.b, package)
        applied(self.b, GUS, GAME)
        self.assertIsNone(travel.ini_check(self.b, WORLD_ID))


if __name__ == "__main__":
    unittest.main()
