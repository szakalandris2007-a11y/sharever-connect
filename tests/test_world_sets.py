"""Every web world has its own settings files (after 0.5.1): GameUserSettings.ini, Game.ini, bans and in-game admins.

The two PCs and everything between sharever.app and ARK's start are test_settings_travel's: the real commands,
engine, INI writer and save package. ``as_051`` puts a PC's files back to how 0.5.1 left them: one set for all web
worlds ("studio") and one applied record."""

import json
import os
import re
import shutil
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import travel, world_config, world_handoff
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_studio import StudioEngine, _raw
from sharever_connect.ark_studio_config import overlay
from sharever_connect.ark_worlds import World
from sharever_connect.command_execution import Execution
from sharever_connect.preparation_io import PrepareError
from sharever_connect.world_config import (ADMINS, BANS, SHARED_SET, STUDIO, WorldConfigs, local_owner, own_text,
                                           web_owner)
from tests import test_settings_travel as travel_tests
from tests.test_handover import Protection

ALICE, BOB, CAROL = "76561198000000001", "76561198000000002", "76561198000000003"
OTHER_GUS = "[OtherMod]\nA=1\n"
LOCAL = "c" * 32
SPEED = ("serversettings", "tamingspeedmultiplier")


def ids(*values):
    return "".join(f"{value}\r\n" for value in values).encode()


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class SetsCase(unittest.TestCase):
    maxDiff = None
    base = travel_tests.SettingsTravelTests
    setUp, pc, create, world, change, bundle, host, move, assertSettings = (
        base.setUp, base.pc, base.create, base.world, base.change, base.bundle, base.host, base.move,
        base.assertSettings)
    del base

    def assertRead(self, pc, **changed):
        """assertSettings for a world that is stopped again."""
        for index, wanted in enumerate(travel_tests.expected(**changed)):
            self.assertEqual(pc.read[index], wanted, f"{travel.INI_FILES[index]} on the {pc.name}'s PC")

    def other(self):
        return self.create("Other", {"TamingSpeedMultiplier": 9, "XPMultiplier": 50}, [travel_tests.MODS[1]], OTHER_GUS, "")

    def stopped(self, pc):
        pc.engine._write(run=None)

    def play(self, pc, world_id, epoch=1):
        self.host(pc, epoch, world_id)
        self.stopped(pc)
        return pc.read

    def local_start(self, pc):
        """A world of this PC's own starts: its set goes on disk (ArkHosting.start's own step)."""
        StudioEngine(pc.install)._recover_config()
        WorldConfigs(pc.install).activate(local_owner(LOCAL))

    def restart(self, pc):
        """Connect starts again: nothing it had in memory is left."""
        observe = pc.ark_answers
        pc.engine = ArkHosting(pc.folder / "state/ark-local-worlds.json", lambda evidence: None, protection=Protection())
        pc.engine.observe, pc.engine._report_launch = lambda: None, lambda *args, **kwargs: None
        pc.engine.restore()
        pc.engine.observe = observe
        pc.execution = Execution(pc.engine, pc.install)

    def as_051(self, pc, last):
        """The files as 0.5.1 left them, with ``last`` the web world it started last."""
        configs, state = WorldConfigs(pc.install), pc.install / "studio"
        record = json.loads((state / f"applied-{last}.json").read_text())
        record.pop("set")
        files = configs.own_set(web_owner(last))[0]
        on_disk = configs.owner() == web_owner(last)
        for path in state.glob("applied-*.json"):
            path.unlink()
        (state / "applied.json").write_text(json.dumps(record))
        for folder in configs.root.glob("web-*"):
            shutil.rmtree(folder)
        configs.shared_worlds_path.unlink()
        if on_disk:
            configs._set_active(STUDIO)
        else:
            configs._write_copy(configs.root / STUDIO, files)
        self.assertEqual(sorted(path.name for path in state.glob("applied*")), ["applied.json"])


class TwoWorldsTests(SetsCase):
    def test_two_worlds_one_after_the_other_never_mix(self):
        other = self.other()
        self.play(self.a, self.world_id)
        configs = WorldConfigs(self.a.install)
        configs.write_access(web_owner(self.world_id), ADMINS, ids(ALICE))
        configs.write_access(web_owner(self.world_id), BANS, ids(CAROL))
        self.a.edit(0, lambda text: text + "[HandMadeMod]\nLimit=3\n")
        self.a.edit(1, lambda text: text + "[HandMadeMod]\nGameLimit=4\n")

        read = self.play(self.a, other)
        self.assertEqual((read[0][SPEED], read[0][("othermod", "a")]), (["9"], ["1"]))
        for section in ("handmademod", "superstructures", "dinostorage2", "creaturemod"):
            self.assertFalse([key for file in read for key in file if key[0] == section], section)
        admins = self.a.install / "server/ShooterGame/Saved/AllowedCheaterSteamIDs.txt"
        bans = self.a.install / "server/ShooterGame/Binaries/Win64/BanList.txt"
        self.assertFalse(admins.exists() or bans.exists(), "the first world's admins and bans are its own")
        configs.write_access(web_owner(other), ADMINS, ids(BOB))
        self.a.edit(0, lambda text: text + "[SecondMod]\nX=1\n")

        self.play(self.a, self.world_id)
        self.assertRead(self.a, gus={("handmademod", "limit"): ["3"]}, game={("handmademod", "gamelimit"): ["4"]})
        self.assertEqual((admins.read_bytes(), bans.read_bytes()), (ids(ALICE), ids(CAROL)))
        configs.write_access(web_owner(self.world_id), ADMINS, None)      # the right is taken back

        read = self.play(self.a, other)
        self.assertEqual((read[0][("secondmod", "x")], admins.read_bytes()), (["1"], ids(BOB)))
        self.play(self.a, self.world_id)
        self.assertFalse(admins.exists(), "taken back, and the other world's admin didn't come along")

    def test_a_local_world_in_between_and_back(self):
        self.play(self.a, self.world_id)
        self.a.edit(0, lambda text: text + "[HandMadeMod]\nLimit=3\n")
        self.local_start(self.a)
        self.assertFalse(self.a.ini(0).exists(), "a local world starts from the install's own settings")
        self.a.ini(0).write_bytes(b"[ServerSettings]\r\nServerPVE=True\r\n")
        self.play(self.a, self.world_id)
        self.assertRead(self.a, gus={("handmademod", "limit"): ["3"]})
        self.local_start(self.a)
        self.assertEqual(self.a.ini(0).read_bytes(), b"[ServerSettings]\r\nServerPVE=True\r\n")

    def test_a_start_never_writes_its_settings_over_another_worlds(self):
        """0.5.1 put the web world's applied files back before it looked whose files were on disk."""
        self.play(self.a, self.world_id)
        self.local_start(self.a)
        self.a.ini(0).write_bytes(b"[ServerSettings]\r\nServerPVE=True\r\n")
        prepare, _apply, start = self.bundle(self.world_id, 1)
        with patch.object(self, "bundle", return_value=[prepare, start]):   # a start with nothing to apply
            self.host(self.a, 1)
        self.assertRead(self.a)
        self.stopped(self.a)
        self.local_start(self.a)
        self.assertEqual(self.a.ini(0).read_bytes(), b"[ServerSettings]\r\nServerPVE=True\r\n")


class UpdateTests(SetsCase):
    """The first starts after the update from 0.5.1's one shared set."""

    def shared(self, *, last=None, local=False):
        other = self.other()
        self.play(self.a, other)
        self.play(self.a, self.world_id)
        self.a.edit(0, lambda text: text.replace("[ServerSettings]\n", "[ServerSettings]\nServerPassword=abcd1234\n"
                                                 "SpectatorPassword=look\n") + "[HandMadeMod]\nLimit=3\n")
        WorldConfigs(self.a.install).write_access(web_owner(self.world_id), BANS, ids(CAROL))
        self.as_051(self.a, self.world_id)
        if local:
            configs = WorldConfigs(self.a.install)
            configs._switch(STUDIO, local_owner(LOCAL), [None] * 4, None)
        self.restart(self.a)
        return other

    def studio_set(self):
        configs = WorldConfigs(self.a.install)
        return configs._disk() if configs.owner() == STUDIO else configs.stored(STUDIO)

    def test_each_world_begins_from_a_copy_and_the_shared_set_stays(self):
        for local in (False, True):
            with self.subTest(local_world_on_disk=local):
                other = self.shared(local=local)
                before = self.studio_set()
                record = (self.a.install / "studio/applied.json").read_bytes()
                read = self.play(self.a, other)
                self.assertEqual(read[0][("handmademod", "limit")], ["3"], "lines nobody can tell apart come along")
                self.assertEqual(read[0][SPEED], ["9"])
                self.assertNotIn(("superstructures", "craftingspeed"), read[0], "Sharever's lines of the last world don't")
                self.assertNotIn(("serversettings", "serverpassword"), read[0])
                self.assertNotIn(("serversettings", "spectatorpassword"), read[0])
                self.assertEqual(self.studio_set(), before)
                self.play(self.a, self.world_id)
                self.assertRead(self.a, gus={("handmademod", "limit"): ["3"],
                                                 ("serversettings", "spectatorpassword"): ["look"]})
                self.assertEqual(self.studio_set(), before, "the shared set is never changed or deleted")
                self.assertEqual((self.a.install / "studio/applied.json").read_bytes(), record)
                configs = WorldConfigs(self.a.install)
                self.assertEqual([configs.read_access(web_owner(world_id), BANS) for world_id in (other, self.world_id)],
                                 [None, ids(CAROL)])
                shutil.rmtree(self.a.install / "configs")
                shutil.rmtree(self.a.install / "studio")
                for index in (0, 1):
                    self.a.ini(index).unlink()

    def test_a_server_still_running_through_the_update_keeps_its_files(self):
        self.shared()
        configs, disk = WorldConfigs(self.a.install), self.a.ini(0).read_bytes()
        configs.write_access(web_owner(self.world_id), ADMINS, ids(ALICE))
        self.assertEqual((configs.owner(), configs.set_id()), (web_owner(self.world_id), SHARED_SET))
        self.assertEqual(self.a.ini(0).read_bytes(), disk)
        self.a.edit(0, lambda text: text + "[LateMod]\nY=2\n")          # ARK writes it as it closes
        self.play(self.a, self.world_id)
        self.assertEqual(self.a.read[0][("latemod", "y")], ["2"])
        self.assertIsNone(configs.stored(STUDIO)[3], "the shared set has no admin that came after the update")

    def test_a_world_that_is_new_on_this_pc_begins_with_nothing_of_the_shared_set(self):
        """Created after the update, or a friend's that never ran here: sharever.app's list says so."""
        self.shared()
        self.a.engine.note_hosted([self.world_id])
        new = self.create("New", {}, [], "", "")
        self.a.engine.note_hosted([self.world_id, new])      # only the first list tells what was here before
        self.assertIsNone(WorldConfigs(self.a.install).own_set(web_owner(new)))
        read = self.play(self.a, new)
        self.assertFalse([key for file in read for key in file if key[0] == "handmademod"])
        self.assertIsNone(WorldConfigs(self.a.install).read_access(web_owner(new), BANS))

    def test_three_worlds_from_before_the_update_each_go_on_with_the_shared_lines(self):
        third = self.create("Third", {"TamingSpeedMultiplier": 7}, [], "", "")
        self.play(self.a, third)
        other = self.shared()
        self.a.edit(0, lambda text: text + "ApiKey=the-last-worlds\n")
        self.a.edit(1, lambda text: text + "[HandMadeMod]\nGameLimit=4\n")
        self.a.engine.note_hosted([])                       # the traces here say enough
        worlds = {self.world_id: "3.5", other: "50", third: None}
        for number, (world_id, rate) in enumerate(worlds.items()):
            read = self.play(self.a, world_id)
            self.assertEqual([read[0][("handmademod", "limit")], read[1][("handmademod", "gamelimit")]], [["3"], ["4"]])
            self.assertEqual(read[0].get(("serversettings", "xpmultiplier")), [rate] if rate else None)
            self.assertEqual(("handmademod", "apikey") in read[0], world_id == self.world_id, "a key isn't copied")
            self.assertEqual(("superstructures", "craftingspeed") in read[0], world_id == self.world_id)
            self.a.edit(0, lambda text: text.replace("Limit=3", f"Limit=1{number}"))
        for number, world_id in enumerate(worlds):          # and from then on each has its own
            self.assertEqual(self.play(self.a, world_id)[0][("handmademod", "limit")], [f"1{number}"])
        configs = WorldConfigs(self.a.install)
        self.assertEqual([configs.read_access(web_owner(world_id), BANS) for world_id in worlds], [ids(CAROL), None, None])

    def test_a_world_without_a_trace_here_takes_the_lines_unless_the_list_says_it_never_ran_here(self):
        for hosted, taken in ((True, True), (False, False), (None, True)):       # None: no list came yet
            with self.subTest(this_pc_was_its_last_host=hosted):
                self.shared()
                lost = self.create("Lost", {}, [], "", "")
                if hosted is not None:
                    self.a.engine.note_hosted([lost] if hosted else [])
                self.assertEqual(("handmademod", "limit") in self.play(self.a, lost)[0], taken)
                self.assertIsNone(WorldConfigs(self.a.install).read_access(web_owner(lost), BANS))
                shutil.rmtree(self.a.install / "configs")
                shutil.rmtree(self.a.install / "studio")
                for index in (0, 1):
                    self.a.ini(index).unlink()

    def test_a_start_051_left_halfway_is_undone_on_the_shared_set(self):
        """0.5.1 closed while it wrote the settings: its record names no world."""
        self.shared()
        engine, before = StudioEngine(self.a.install), self.a.ini(0).read_bytes()
        job = "ini-txn-" + "b" * 32
        (engine.state / job).mkdir()
        game = _raw(self.a.ini(1))
        for index, data in enumerate((before, game)):
            (engine.state / job / f"before-{index}").write_bytes(data)
        after = b"[ServerSettings]\r\nXPMultiplier=1\r\n"
        self.a.ini(0).write_bytes(after)
        digest = world_config._digest
        engine.pending.write_text(json.dumps({"job": job, "before": [digest(before), digest(game)],
                                              "after": [digest(after), digest(game)]}))
        self.play(self.a, self.world_id)
        self.assertRead(self.a, gus={("handmademod", "limit"): ["3"],
                                         ("serversettings", "spectatorpassword"): ["look"]})


class Connect05(WorldConfigs):
    """What 0.5.2's world_config did to these files: one "studio" set for all web worlds, and no other name known."""
    NAMES05 = re.compile(r"studio|shared|local-[0-9a-f]{32}")

    def owner(self):
        name = json.loads(self.active_path.read_text())["owner"]
        if not self.NAMES05.fullmatch(name):
            raise PrepareError("Connect couldn’t read which world’s settings are in use.")
        return name

    def copy(self, name, files):
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        for file, data in zip(world_config.NAMES, files):
            (folder / file).unlink(missing_ok=True)
            if data is not None:
                (folder / file).write_bytes(data)
        (folder / "copy.json").write_text(json.dumps({"version": 1, "files": list(map(world_config._digest, files))}))

    def activate(self, target):
        if self.switch_path.exists():
            record = json.loads(self.switch_path.read_text())
            if not self.NAMES05.fullmatch(record["to"]):
                raise PrepareError("Connect couldn’t finish switching to this world’s settings.")
            self.put(record["to"], self._staged_files(record["files"]))
            self.switch_path.unlink()
        current = self.owner()
        if current != target:
            self.copy(current, self._disk())
            files = [_raw(self.root / target / name) for name in world_config.NAMES]
            self.put(target, files if (self.root / target / "copy.json").exists() else [None] * 4)

    def put(self, target, files):
        for path, data in zip(self.paths, files):
            path.unlink(missing_ok=True)
            if data is not None:
                path.write_bytes(data)
        self.active_path.write_text(json.dumps({"version": 1, "owner": target}))

    def play(self, world_id, gus, epoch):
        """A web world's settings are applied to the shared set (its own lines stay in it), and it runs."""
        self.activate(STUDIO)
        path = self.state / "applied.json"
        old = json.loads(path.read_text())
        text, changes = overlay(self._disk()[0] or b"", gus, old["changes"][0], settings_file=True)
        self.paths[0].write_bytes(text)
        same = json.loads((self.state / f"applied-{world_id}.json").read_text())   # sharever.app sends what it sent here
        plan = {**same["plan"], "scope": [world_id, same["plan"]["scope"][1], epoch]}
        path.write_text(json.dumps({**{key: same[key] for key in ("version", "flags", "desired", "desiredFingerprint")},
                                    "job": "ini-txn-" + uuid.uuid4().hex, "plan": plan,
                                    "changes": [changes, old["changes"][1]],
                                    "fingerprints": [world_config._digest(data) for data in self._disk()[:2]]}))


class GoingBackTests(SetsCase):
    """0.5.x is installed again for a while, on the same folders."""

    def updated(self):
        """The update from 0.5.1, and then both web worlds were played with lines of their own."""
        other = UpdateTests.shared(self)
        self.play(self.a, self.world_id)
        self.a.edit(0, lambda text: text.replace("Limit=3", "Limit=5"))
        self.play(self.a, other)
        self.a.edit(0, lambda text: text + "[SecondMod]\nX=1\n")
        return other

    def test_05_starts_again_and_every_world_finds_its_own_lines_afterwards(self):
        for local in (False, True):
            with self.subTest(a_local_world_was_on_disk=local):
                other = self.updated()
                if local:
                    self.local_start(self.a)
                old = Connect05(self.a.install)
                old.activate(local_owner("d" * 32))         # one of 0.5's local worlds, then a web world
                old.play(self.world_id, "[ServerSettings]\nXPMultiplier=2\n", 1)
                self.assertIn(b"Limit=3", old._disk()[0], "0.5 goes on from the shared set as it left it")
                self.assertNotIn(b"SecondMod", old._disk()[0], "and gets no other world's lines")
                old.paths[0].write_bytes(old._disk()[0].replace(b"Limit=3", b"Limit=7"))

                self.restart(self.a)
                self.assertEqual(self.a.engine.run, None)
                read = self.play(self.a, other)
                self.assertEqual((read[0][("secondmod", "x")], read[0][SPEED]), (["1"], ["9"]), "its newest lines")
                self.assertEqual(read[0][("handmademod", "limit")], ["3"], "its own copy, from the update")
                self.play(self.a, self.world_id)
                self.assertRead(self.a, gus={("handmademod", "limit"): ["7"],
                                             ("serversettings", "spectatorpassword"): ["look"]})
                shutil.rmtree(self.a.install / "configs")
                shutil.rmtree(self.a.install / "studio")
                for index in (0, 1):
                    self.a.ini(index).unlink(missing_ok=True)

    def test_what_05_left_belongs_to_the_world_it_applied_last(self):
        other = self.updated()
        old = Connect05(self.a.install)
        old.play(other, "[ServerSettings]\nTamingSpeedMultiplier=9\n", 1)
        old.paths[0].write_bytes(old._disk()[0] + b"[ThirdMod]\r\nZ=1\r\n")
        self.restart(self.a)
        read = self.play(self.a, other)
        self.assertEqual((read[0][("thirdmod", "z")], read[0][SPEED]), (["1"], ["9"]))
        backups = [_raw(path / "GameUserSettings.ini") or b"" for path in WorldConfigs(self.a.install).backups.iterdir()]
        self.assertTrue(any(b"SecondMod" in data for data in backups), "what it had before is kept as a backup")
        self.play(self.a, self.world_id)
        self.assertRead(self.a, gus={("handmademod", "limit"): ["5"], ("serversettings", "spectatorpassword"): ["look"]})

    def test_a_switch_that_stopped_halfway_is_finished_by_05(self):
        other = self.updated()
        configs = WorldConfigs(self.a.install)
        with patch.object(WorldConfigs, "_finish", side_effect=OSError("power cut")), self.assertRaises(OSError):
            configs.activate(web_owner(self.world_id))
        old = Connect05(self.a.install)
        old.activate(local_owner("d" * 32))
        self.restart(self.a)
        self.play(self.a, self.world_id)
        self.assertRead(self.a, gus={("handmademod", "limit"): ["5"], ("serversettings", "spectatorpassword"): ["look"]})
        self.assertEqual(self.play(self.a, other)[0][("secondmod", "x")], ["1"])


class InterruptedTests(SetsCase):
    """Connect is closed, or the disk is full, at every single write of a start: no world loses anything."""

    def interrupted(self, start, check, *, full, step=1):
        """Run ``start`` with the n-th write failing, for every n (or every ``step``-th); then Connect starts again and ``check`` runs."""
        from sharever_connect.preparation_io import replace_file
        keep = self.root / "keep"
        shutil.copytree(self.a.folder, keep)
        for number in range(1, 200, step):
            writes = []

            def write(source, target):
                writes.append(target)
                if len(writes) == number or full and len(writes) > number:
                    raise OSError(28, "There is not enough space on the disk")
                return replace_file(source, target)
            with patch("sharever_connect.ark_studio.replace_file", write), \
                    patch("sharever_connect.ark_worlds.replace_file", write):
                try:
                    start()
                except OSError:
                    pass
            if len(writes) < number:
                shutil.rmtree(self.a.folder)
                shutil.move(keep, self.a.folder)
                self.restart(self.a)
                return number - 1
            with self.subTest(failed_write=number, full=full):
                self.restart(self.a)
                self.a.engine._write(run=None)
                check()
            shutil.rmtree(self.a.folder)
            shutil.copytree(keep, self.a.folder)
            self.restart(self.a)
        self.fail("the start never finished")

    def test_the_first_start_of_another_world_after_the_update(self):
        other = UpdateTests.shared(self)
        disk = (self.a.ini(0).read_bytes(), self.a.ini(1).read_bytes(), ids(CAROL))
        mine = {("handmademod", "limit"): ["3"], ("serversettings", "spectatorpassword"): ["look"]}

        def shared_is_whole():
            files = UpdateTests.studio_set(self)
            self.assertEqual(tuple(files[:3]), disk)

        def check():
            configs = WorldConfigs(self.a.install)
            if not configs.switch_path.exists():
                shared_is_whole()
            self.play(self.a, self.world_id)        # the old world works,
            self.assertRead(self.a, gus=mine)
            shared_is_whole()
            read = self.play(self.a, other)         # and so does the one that was interrupted
            self.assertEqual((read[0][SPEED], read[0][("othermod", "a")]), (["9"], ["1"]))
            self.assertNotIn(("superstructures", "craftingspeed"), read[0])
            self.assertNotIn(("serversettings", "spectatorpassword"), read[0])
            self.play(self.a, self.world_id)
            self.assertRead(self.a, gus=mine)
        for full in (False, True):
            self.assertGreater(self.interrupted(lambda: self.a.start(other, 1), check, full=full, step=4 if full else 1), 20)

    def test_the_first_start_after_05_ran_here_again(self):
        other = GoingBackTests.updated(self)
        old = Connect05(self.a.install)
        old.play(self.world_id, "[ServerSettings]\nXPMultiplier=2\n", 1)
        old.paths[0].write_bytes(old._disk()[0].replace(b"Limit=3", b"Limit=7"))

        def check():
            self.assertEqual(self.play(self.a, other)[0][("secondmod", "x")], ["1"])
            self.play(self.a, self.world_id)
            self.assertEqual(self.a.read[0][("handmademod", "limit")], ["7"])
        self.assertGreater(self.interrupted(lambda: self.a.start(other, 1), check, full=False, step=3), 20)

    def test_a_list_changed_for_a_world_that_isnt_on_disk(self):
        """Its copy is changed in place: a crash halfway once left it without any copy at all."""
        other = self.other()
        self.play(self.a, other)
        self.a.edit(0, lambda text: text + "[SecondMod]\nX=1\n")
        self.play(self.a, self.world_id)

        def check():
            read = self.play(self.a, other)
            self.assertEqual((read[0][("secondmod", "x")], read[0][SPEED]), (["1"], ["9"]))
            self.assertIn(_raw(self.a.install / "server/ShooterGame/Saved/AllowedCheaterSteamIDs.txt"), (None, ids(BOB)))
        self.assertGreater(self.interrupted(lambda: WorldConfigs(self.a.install).write_access(
            web_owner(other), ADMINS, ids(BOB)), check, full=False), 4)


class HandoverTests(SetsCase):
    OWN = "[HandMadeMod]\nLimit=3\nApiKey=only-on-a\n"

    def test_there_and_back_a_world_takes_its_own_set_and_no_other(self):
        other = self.other()
        self.play(self.b, other)
        self.b.edit(0, lambda text: text + "[LeftMod]\nX=1\n")
        theirs = WorldConfigs(self.b.install)
        theirs.write_access(web_owner(other), ADMINS, ids(BOB))
        self.host(self.a, 1)
        WorldConfigs(self.a.install).write_access(web_owner(self.world_id), ADMINS, ids(ALICE))
        self.a.edit(0, lambda text: text + self.OWN)
        self.a.edit(1, lambda text: text + "[HandMadeMod]\nGameLimit=4\n")
        epoch = self.move(self.a, self.b, 1)

        self.host(self.b, epoch)
        self.assertSettings(self.b, gus={("handmademod", "limit"): ["3"]}, game={("handmademod", "gamelimit"): ["4"]})
        admins = "server/ShooterGame/Saved/AllowedCheaterSteamIDs.txt"
        self.assertEqual((self.b.install / admins).read_bytes(), ids(ALICE))
        self.b.edit(0, lambda text: text.replace("Limit=3", "Limit=8"))      # the mod changes its own line there
        epoch = self.move(self.b, self.a, epoch)

        self.host(self.a, epoch)
        self.assertSettings(self.a, gus={("handmademod", "limit"): ["8"], ("handmademod", "apikey"): ["only-on-a"]},
                            game={("handmademod", "gamelimit"): ["4"]})
        self.b.engine._write(run=None)
        read = self.play(self.b, other)
        self.assertEqual((read[0][("leftmod", "x")], read[0][SPEED]), (["1"], ["9"]))
        self.assertNotIn(("handmademod", "limit"), read[0])
        self.assertEqual((self.b.install / admins).read_bytes(), ids(BOB))

    def test_lines_sharever_dropped_meanwhile_dont_come_back_with_the_save(self):
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        self.change(iniOverrides=travel_tests.GUS.replace("Radius=25\n", ""))
        self.host(self.b, epoch)
        self.assertSettings(self.b, gus={("dinostorage2", "radius"): None})
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertSettings(self.a, gus={("dinostorage2", "radius"): None})

    def test_a_save_from_an_older_connect_leaves_the_set_that_is_here(self):
        self.play(self.b, self.world_id)
        self.b.edit(0, lambda text: text + "[LeftMod]\nX=1\n")
        with patch("sharever_connect.world_config.own_settings", return_value=None):
            self.host(self.a, 1)
            epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertSettings(self.b, gus={("leftmod", "x"): ["1"]})

    def test_the_same_save_taken_in_again_undoes_nothing(self):
        self.host(self.a, 1)
        self.a.edit(0, lambda text: text + "[HandMadeMod]\nLimit=3\n")
        self.move(self.a, self.b, 1)
        world = self.b.engine.worlds[uuid.UUID(self.world_id).hex]
        configs, owner = WorldConfigs(self.b.install), web_owner(self.world_id)
        self.assertIn(b"Limit=3", configs.own_set(owner)[0][0])
        path = next((self.a.folder / "out").rglob("*.sharever-world"))
        package = world_handoff.read_package(path)
        configs.replace_ini(owner, [b"[HandMadeMod]\r\nLimit=5\r\n", None], f"save-{package.sha256}")
        self.assertFalse(world_config.receive_settings(world, package))
        self.assertIn(b"Limit=5", configs.own_set(owner)[0][0])


    def test_a_save_after_an_interrupted_switch_takes_nothing_of_the_other_world(self):
        """Connect closed after one of the two files was written: the other world's keys were on disk then."""
        other = self.other()
        self.play(self.a, other)
        self.a.edit(0, lambda text: text + "[OtherMod]\nApiKey=the-other-worlds\n")
        self.play(self.a, self.world_id)
        configs, owner = WorldConfigs(self.a.install), web_owner(self.world_id)
        write = world_config._atomic

        def crash(path, data):
            if path == configs.paths[1]:
                raise OSError("Connect was closed")
            write(path, data)
        with patch("sharever_connect.world_config._atomic", crash), self.assertRaises(OSError):
            configs.activate(web_owner(other))
        package = SimpleNamespace(own_ini=("[Mod]\r\nA=1\r\n", ""), sha256="f" * 64, host_epoch=2)
        self.assertTrue(world_config.receive_settings(self.a.engine.worlds[uuid.UUID(self.world_id).hex], package,
                                                      access={"bans": [], "admins": []}))
        self.assertNotIn(b"the-other-worlds", configs.own_set(owner)[0][0])
        self.assertIn(b"the-other-worlds", configs.own_set(web_owner(other))[0][0])


class MissedLinesTests(SetsCase):
    """A host that never got the world's own lines (0.5.x doesn't send them) doesn't erase them on the others."""
    ROW = f'{travel_tests.RATE}=(ClassName="PrimalItemResource_%s_C",Multiplier=%s)\n'

    def without_lines(self):
        """This host's save goes without the world's own lines, as 0.5.x's do."""
        return patch("sharever_connect.world_config.own_settings", return_value=None)

    def after_051(self):
        """A ran the world with 0.5.1 and its save went to B; then A gets this version."""
        self.host(self.a, 1)
        self.a.edit(0, lambda text: text + "[HandMadeMod]\nLimit=3\nBoth=a\nApiKey=only-on-a\n")
        self.a.edit(1, lambda text: text + f"[{travel_tests.SHOOTER}]\n" + self.ROW % ("Oil", 9)
                    + "[HandMadeMod]\nGameLimit=4\n")
        with self.without_lines():
            epoch = self.move(self.a, self.b, 1)
        self.as_051(self.a, self.world_id)
        self.restart(self.a)
        self.a.crew.engine = self.a.sender.engine = self.a.engine
        self.host(self.b, epoch)
        self.assertNotIn(("handmademod", "limit"), self.b.read[0])
        return epoch

    def rows(self, pc):
        rate = (travel_tests.SHOOTER, travel_tests.RATE.casefold())
        return sorted(value.split("Resource_")[1].split("_C")[0] for value in pc.read[1][rate])

    def assertOnA(self, both):
        self.assertEqual(self.rows(self.a), ["Metal", "Oil", "Stone", "Wood"])
        self.assertEqual(self.a.read[1][("handmademod", "gamelimit")], ["4"])
        self.assertEqual([self.a.read[0].get(("handmademod", key)) for key in ("limit", "both", "apikey")],
                         [["3"], both, ["only-on-a"]])

    def test_the_first_hosts_lines_survive_a_friend_who_never_got_them(self):
        epoch = self.after_051()
        self.b.edit(0, lambda text: text + "[HandMadeMod]\nBoth=b\nFromB=1\nApiKey=only-on-b\n")
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertOnA(["b"])
        self.assertEqual(self.a.read[0][("handmademod", "fromb")], ["1"])

        epoch = self.move(self.a, self.b, epoch)     # now B has them all, and can take one out
        self.host(self.b, epoch)
        self.assertEqual(self.rows(self.b), ["Metal", "Oil", "Stone", "Wood"])
        self.assertEqual([self.b.read[0][("handmademod", key)] for key in ("limit", "apikey")], [["3"], ["only-on-b"]])
        self.b.edit(0, lambda text: text.replace("Limit=3\r\n", "").replace("Limit=3\n", ""))
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertNotIn(("handmademod", "limit"), self.a.read[0], "taken out on purpose stays out")
        epoch = self.move(self.a, self.b, epoch)
        self.host(self.b, epoch)
        self.assertNotIn(("handmademod", "limit"), self.b.read[0])

    def test_a_friend_with_an_older_connect_in_between(self):
        """A and C have this version, B hosts between them with 0.5.x."""
        c = self.pc("third")
        self.host(self.a, 1)
        self.a.edit(0, lambda text: text + "[HandMadeMod]\nLimit=3\n")
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        with self.without_lines():
            epoch = self.move(self.b, c, epoch)
        self.host(c, epoch)
        self.assertNotIn(("handmademod", "limit"), c.read[0])
        epoch = self.move(c, self.a, epoch)
        self.host(self.a, epoch)
        self.assertEqual(self.a.read[0][("handmademod", "limit")], ["3"])
        epoch = self.move(self.a, c, epoch)
        self.host(c, epoch)
        self.assertEqual(c.read[0][("handmademod", "limit")], ["3"])

    def test_a_friends_own_lines_from_a_session_that_sent_none(self):
        """B's lines never left B. A went on without them, and doesn't say that it had them."""
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.b.edit(0, lambda text: text + "[LeftMod]\nX=1\n")
        with self.without_lines():
            epoch = self.move(self.b, self.a, epoch)
        world = self.a.engine.worlds[uuid.UUID(self.world_id).hex]
        self.assertNotIn("since", world_config.own_settings(world), "also before its next start here")
        self.host(self.a, epoch)
        epoch = self.move(self.a, self.b, epoch)
        self.host(self.b, epoch)
        self.assertEqual(self.b.read[0][("leftmod", "x")], ["1"])

    def test_a_save_that_doesnt_say_since_when_adds_to_the_lines_here(self):
        """A test build of this version packed the lines without it."""
        epoch = self.after_051()
        whole = world_config.own_settings
        with patch("sharever_connect.world_config.own_settings",
                   lambda world: {key: value for key, value in whole(world).items() if key != "since"}):
            epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertOnA(["a"])

    def test_a_removed_sharever_line_doesnt_come_in_as_an_own_one(self):
        epoch = self.after_051()
        self.change(iniOverrides=travel_tests.GUS.replace("Radius=25\n", ""))
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertNotIn(("dinostorage2", "radius"), self.a.read[0])
        self.assertOnA(["a"])

    def test_lines_copied_at_the_update_count_when_the_world_changes_pcs(self):
        """Neither PC wipes them on the other, and no line is there twice."""
        rate = "[" + travel_tests.SHOOTER + "]\n" + self.ROW % ("Oil", 9)
        for pc, name in ((self.a, "FromA"), (self.b, "FromB")):   # both ran the world and, last, another one with 0.5.1
            last = self.create("Last", {}, [], "", "")
            self.play(pc, self.world_id)
            self.play(pc, last)
            pc.edit(0, lambda text, name=name: text + f"[HandMadeMod]\nLimit=3\n{name}=1\nApiKey=x\n")
            pc.edit(1, lambda text: text + rate)
            self.as_051(pc, last)
            self.restart(pc)
            pc.crew.engine = pc.sender.engine = pc.engine
        epoch = 1
        self.host(self.a, epoch)
        for source, target in ((self.a, self.b), (self.b, self.a), (self.a, self.b)):
            epoch = self.move(source, target, epoch)
            self.host(target, epoch)
            self.assertEqual([target.read[0].get(("handmademod", key)) for key in ("limit", "froma", "fromb", "apikey")],
                             [["3"], ["1"], ["1"], None])
            self.assertEqual(self.rows(target), ["Metal", "Oil", "Stone", "Wood"])
        self.b.edit(0, lambda text: text.replace("FromA=1", "Other=1"))
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertNotIn(("handmademod", "froma"), self.a.read[0], "taken out on purpose stays out")

    def test_a_test_builds_copy_takes_its_lines_along_but_no_key(self):
        other = UpdateTests.shared(self)
        self.a.edit(0, lambda text: text + "ApiKey=the-last-worlds\n")
        configs, owner = WorldConfigs(self.a.install), web_owner(other)
        files = configs._disk()                              # the shared set, last for the other world
        configs._write_copy(configs.root / owner, files, {"set": SHARED_SET})
        world_config.write_record(configs.shared_worlds_path, {"version": 1, "worlds": [owner[4:]]})
        configs._settle()
        world = self.a.engine.worlds[owner[4:]]
        lines = travel_tests.as_ark_reads(world_config.clean_own(world_config.own_settings(world))[0])
        self.assertEqual(lines, {("handmademod", "limit"): ["3"]})
        self.assertTrue(world_config.receive_settings(world, SimpleNamespace(
            own_ini=("[Mod]\r\nA=1\r\n", ""), own_since=2, sha256="f" * 64, host_epoch=2)))
        self.assertEqual(travel_tests.as_ark_reads(configs.own_set(owner)[0][0].decode()),
                         {("mod", "a"): ["1"], ("handmademod", "limit"): ["3"]})

    def test_what_a_package_may_claim(self):
        for value, since in (({"since": 3}, 3), ({"since": 9}, 7), ({"since": 0}, 7), ({"since": True}, 7), ({}, 7),
                             (None, 7)):
            self.assertEqual(world_config.own_since(value, 7), since)


class OwnTextTests(unittest.TestCase):
    ROW = 'HarvestResourceItemAmountClassMultipliers=(ClassName="%s",Multiplier=%s)'
    MODE = "/script/shootergame.shootergamemode"

    def test_what_never_leaves_a_pc_isnt_in_it(self):
        text = ("[ServerSettings]\r\nServerPassword=abcd\r\nServerAdminPassword=x\r\nRCONPort=27020\r\nActiveMods=1\r\n"
                "BanListURL=http://x.example\r\nOwn=1\r\n[SessionSettings]\r\nSessionName=X\r\n; ApiKey=abc\r\n"
                "[Mod]\r\nApiKey=abc\r\nHome=https://x.example\r\nBroken=(A=1\r\nGood=(A=1)\r\n")
        self.assertEqual(own_text(text), "[ServerSettings]\r\nOwn=1\r\n[Mod]\r\nGood=(A=1)\r\n")

    def test_rows_a_mod_added_to_a_list_sharever_writes_stay_the_worlds(self):
        wood, oil, fiber = self.ROW % ("Wood", 2), self.ROW % ("Oil", 9), self.ROW % ("Fiber", 5)
        value = lambda row: row.partition("=")[2]
        prior = [[self.MODE, self.ROW.partition("=")[0].casefold(), [oil + "\n"], [value(oil), value(wood)]]]
        text = own_text(f"[{self.MODE}]\n{oil}\n{wood}\n{fiber}\n", prior)
        self.assertEqual(text.splitlines()[1:], [oil, fiber])

    def test_a_damaged_or_hostile_part_is_left_out_and_the_save_stays_good(self):
        import zlib
        from base64 import b64encode
        pack = lambda text: b64encode(zlib.compress(text)).decode()
        self.assertEqual(world_config.clean_own({"version": 1, "gus": pack(b"[ServerSettings]\nRCONPort=1\nA=1\n"),
                                                 "game": pack(b"")}), ("[ServerSettings]\r\nA=1\r\n", ""))
        bomb = pack(b"A" * (world_config.SAFE_INI_SIZE + 1))
        for value in (None, [], {"version": 2}, {"version": 1, "gus": "?", "game": ""},
                      {"version": 1, "gus": bomb, "game": pack(b"")}, {"version": 1, "gus": pack(b"\xff\xfe"), "game": ""}):
            self.assertIsNone(world_config.clean_own(value))


if __name__ == "__main__":
    unittest.main()
