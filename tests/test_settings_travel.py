"""A world's settings follow it from host to host, as ARK reads them from the INI files.

Two PCs with their own server folders. Everything between sharever.app's stored world and ARK's start is the
real thing: the command payloads, Execution, StudioEngine, the INI writer, the Workshop receipts on disk, the
start itself, the handover package and Start here. Stand-ins only for what isn't on a test PC: SteamCMD (it
writes a small mod folder), ARK (it reads the INI files at the moment it is launched, keeps them and says it is
ready), Windows' firewall and the network (MemoryTransport). sharever.app is FakeParityServer.
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil

from sharever_connect import travel, world_saves
from sharever_connect.ark_hosting import ArkHosting, Phase
from sharever_connect.ark_studio import RuntimeMods
from sharever_connect.ark_workshop import fingerprint
from sharever_connect.ark_worlds import write_record
from sharever_connect.command_execution import Execution, Lease, parse_payload
from sharever_connect.command_journal import Claim
from sharever_connect.crew_hosting import CrewHosting
from sharever_connect.handover import MemoryTransport
from sharever_connect.preparation_io import PrepareError
from sharever_connect.replication import ReplicaSender, ReplicaStore
from sharever_connect.server_preparation import RECEIPT, SteamBuild
from tests.fake_parity_server import FakeParityServer
from tests.test_handover import Protection
from tests.test_handover_e2e import FakeSite, run_now

SHOOTER = "/script/shootergame.shootergamemode"
RATE = "HarvestResourceItemAmountClassMultipliers"
MODS = ["1999447172", "1404697612", "0731604991", "2885125393"]   # not sorted, one switched off below
ACTIVE = [MODS[0], MODS[2], MODS[3]]
SETTINGS = {"XPMultiplier": 3.5, "HarvestAmountMultiplier": 2, "MaxPlayers": 12, "serverPVE": True,
            "MatingIntervalMultiplier": 0.25, "bAllowUnlimitedRespecs": True}
GUS = """[SuperStructures]
CraftingSpeed=4
; the wall's own list: the first match wins
AllowRule=Wall,Roof
AllowRule=Door
AllowRule=Ceiling
[DinoStorage2]
EnableEggGeneration=True
Radius=25
"""
RATES = [("Wood", "2.0"), ("Stone", "3.5"), ("Metal", "4.0")]
LEVELS = ["8", "8", "12", "10", "40"]
GAME = f"[{SHOOTER}]\n" + "".join(
    f'{RATE}=(ClassName="PrimalItemResource_{name}_C",Multiplier={value})\n' for name, value in RATES) + "".join(
    f"OverridePlayerLevelEngramPoints={points}\n" for points in LEVELS) + "[CreatureMod]\nSpawnWeight=0.4\nBoss=B\nBoss=A\n"


def as_ark_reads(text):
    """{(section, key): [values in file order]}, folded like ARK does. Written out here on purpose: Connect's own
    INI reader is part of what is tested."""
    found, section = {}, ""
    for line in text.replace("\r", "\n").split("\n"):
        line = line.strip("\ufeff \t")
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].casefold()
        elif "=" in line and not line.startswith((";", "#")):
            key, value = line.split("=", 1)
            found.setdefault((section, key.strip().casefold()), []).append(value.strip())
    return found


def expected(**changed):
    """What GameUserSettings.ini and Game.ini hold for the world above, and nothing else."""
    server, mode = "serversettings", SHOOTER
    gus = {(server, "xpmultiplier"): ["3.5"], (server, "harvestamountmultiplier"): ["2"],
           (server, "serverpve"): ["True"], ("/script/engine.gamesession", "maxplayers"): ["12"],
           (server, "activemods"): [",".join(ACTIVE)],
           ("superstructures", "craftingspeed"): ["4"],
           ("superstructures", "allowrule"): ["Wall,Roof", "Door", "Ceiling"],
           ("dinostorage2", "enableegggeneration"): ["True"], ("dinostorage2", "radius"): ["25"],
           ("/script/shootergame.shootergameusersettings", "version"): ["5"]}
    game = {(mode, "matingintervalmultiplier"): ["0.25"], (mode, "ballowunlimitedrespecs"): ["True"],
            (mode, RATE.casefold()): [f'(ClassName="PrimalItemResource_{name}_C",Multiplier={value})'
                                      for name, value in RATES],
            (mode, "overrideplayerlevelengrampoints"): list(LEVELS),
            ("creaturemod", "spawnweight"): ["0.4"], ("creaturemod", "boss"): ["B", "A"]}
    gus.update(changed.get("gus", {}))
    game.update(changed.get("game", {}))
    return ({key: value for key, value in gus.items() if value is not None},
            {key: value for key, value in game.items() if value is not None})


class Pc:
    """One PC: its server folder, hosting engine, crew copies and what its ARK read at each start."""

    def __init__(self, test, name):
        self.test, self.name = test, name
        self.folder = test.root / name
        self.install = self.folder / "hosting"
        (self.folder / "state").mkdir(parents=True)
        (self.install / "server/ShooterGame/Content/Mods").mkdir(parents=True)
        (self.install / RECEIPT).write_text("{}", encoding="utf-8")
        self.engine = ArkHosting(self.folder / "state/ark-local-worlds.json", lambda evidence: None,
                                 protection=Protection())
        self.engine.observe = self.ark_answers
        self.engine._report_launch = lambda *args, **kwargs: None
        self.execution = Execution(self.engine, self.install)
        self.store = ReplicaStore(self.folder / "replicas")
        self.transport = test.network.peer(name)
        self.clock = [1000.0]
        self.sender = ReplicaSender(self.engine, self.transport, self.folder / "out", run_now,
                                    now=lambda: self.clock[0], clock=lambda: 5555.0)
        self.sender.recovered = True
        self.crew = CrewHosting(self.engine, self.store, lambda: self.install, run_now, test.site,
                                transport=self.transport, spawn=run_now, folder=self.folder / "crew",
                                sleep=lambda seconds: self.clock.__setitem__(0, self.clock[0] + seconds),
                                now=lambda: self.clock[0])
        self.crew.sender = self.sender
        self.read = None        # (GameUserSettings, Game) as ARK read them at the last launch
        self.arguments = None

    def ini(self, index):
        return self.install / "server/ShooterGame/Saved/Config/WindowsServer" / ("GameUserSettings.ini", "Game.ini")[index]

    def edit(self, index, change):
        """The INI on this PC changes while Connect isn't looking (by hand, by ARK or by a mod)."""
        self.ini(index).write_bytes(change(self.ini(index).read_bytes().decode("utf-8")).encode("utf-8"))

    # ARK, Steam -----------------------------------------------------------------------------------
    def launched(self, command):
        self.arguments = command[1:]
        self.read = tuple(as_ark_reads(self.ini(index).read_bytes().decode("utf-8")) for index in (0, 1))
        return SimpleNamespace(pid=4242, poll=lambda: None)

    def ark_answers(self):
        run = self.engine.run
        if run is None:
            return
        loaded = (self.read[0].get(("serversettings", "activemods")) or [""])[0]
        mods = RuntimeMods(run.studio_scope, True, tuple(loaded.split(",")) if loaded else ())
        self.engine.evidence = SimpleNamespace(phase=Phase.READY, process_running=True, studio_mods=mods)

    def steam(self, workshop, number, cancel, report):
        """SteamCMD and the cook: a small mod folder with the receipt Workshop leaves."""
        content, mod_file = workshop._targets(number)
        content.mkdir(parents=True, exist_ok=True)
        (content / "mod.info").write_bytes(b"mod " + number.encode())
        mod_file.write_bytes(number.encode())
        receipt = {"id": number, "version": "77", "sha": fingerprint(content, mod_file), "job": "mod-txn-" + "0" * 32}
        write_record(workshop._receipt(number), receipt)
        return receipt

    # one world ------------------------------------------------------------------------------------
    def start(self, world_id, epoch):
        """The three commands sharever.app sends for a start. Returns the last Outcome."""
        for kind, payload in self.test.bundle(world_id, epoch):
            now = datetime.now(timezone.utc)
            claim = Claim.parse({"claimToken": "shvc_" + "a" * 64, "command": {
                "commandId": str(uuid.uuid4()), "type": kind, "contract": 2, "issuedAt": now.isoformat(),
                "expiresAt": (now + timedelta(seconds=90)).isoformat(), "idempotencyKey": "settings/" + kind,
                "worldId": world_id, "worldRevision": self.test.world(world_id)["revision"], "hostEpoch": epoch,
                "payload": json.loads(json.dumps(payload))}})
            lease = Lease()
            lease.renew(time.monotonic() + 60)
            outcome = self.execution.perform(claim, parse_payload(claim), lease)
            if outcome.state != "succeeded":
                break
        return outcome

    def stop(self, world_id, epoch, content):
        """Save and stop: ARK's last save, then Connect packs it for the crew."""
        key = uuid.UUID(world_id).hex
        self.sender.tick(SimpleNamespace(process_running=True, phase=Phase.PLAYING))
        self.clock[0] += 121
        world = self.engine.worlds[key]
        (world.directory / "TheIsland.ark").write_bytes(content * 1000)
        self.engine.worlds[key] = replace(world, has_verified_save=True)
        self.engine._write(run=None)
        world_saves.take(self.engine.worlds[key], "pre-stop")
        self.sender.tick(SimpleNamespace(process_running=False, phase=Phase.STOPPED))
        self.sender.seed_tick()
        self.test.site.latest = self.sender.latest_save(world_id, epoch)


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class SettingsTravelTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.network, self.site, self.server = MemoryTransport(), FakeSite(), FakeParityServer()
        self.site.epoch = 1
        self.pcs = {}
        self.a, self.b = self.pc("creator"), self.pc("friend")
        by_install = lambda path: next(pc for pc in self.pcs.values() if pc.install in Path(path).parents)
        executable = lambda root, *args, **kwargs: Path(root) / "server/ShooterGame/Binaries/Win64/ShooterGameServer.exe"
        build = SteamBuild("21291776", "1100426918788335118", 0, 0)
        for target, stand_in in (
                ("ark_studio.check_install", executable), ("ark_hosting.check_install", executable),
                ("command_execution.check_install", executable),
                ("ark_studio.prepared_build", lambda root: build),
                ("ark_studio.uses_executable", lambda path: False), ("ark_hosting.uses_executable", lambda path: False),
                ("command_execution.uses_executable", lambda path: False),
                ("ark_studio._require_space", lambda *args: None),
                ("ark_hosting.build_note", lambda *args, **kwargs: ""),
                ("ark_hosting.windows_supported", lambda: True),
                ("ark_hosting.firewall.ensure_rules", lambda *args: None),
                ("ark_hosting.take_ports", lambda: (nullcontext(), 7777, 27015, 27020)),
                ("ark_hosting.unthrottle", lambda pid: (False, False)),
                ("ark_hosting.subprocess.Popen", lambda command, **_: by_install(command[0]).launched(command)),
                ("ark_workshop.Workshop.acquire", lambda shop, number, cancel, report:
                    by_install(shop.content).steam(shop, number, cancel, report))):
            self.enterContext(patch("sharever_connect." + target, stand_in))
        self.enterContext(patch("sharever_connect.ark_hosting.psutil.Process", side_effect=psutil.NoSuchProcess(4242)))
        # The look for links above every file has tests of its own; here it would take two thirds of the time.
        for name, module in list(sys.modules.items()):
            if name.startswith("sharever_connect.") and hasattr(module, "_check_path"):
                self.enterContext(patch.object(module, "_check_path", lambda path: None))
        self.world_id = self.create("Crew Island", SETTINGS, MODS, GUS, GAME, off=(MODS[1],))

    def pc(self, name):
        self.pcs[name] = Pc(self, name)
        return self.pcs[name]

    # sharever.app ---------------------------------------------------------------------------------
    def create(self, name, settings, mods, gus, game, off=()):
        return self.server.worlds_create({
            "name": name, "mapId": "TheIsland", "privacy": "private", "settings": settings, "iniOverrides": gus,
            "gameIniOverrides": game,
            "mods": [{"id": number, "label": "Mod " + number, "enabled": number not in off} for number in mods]})["worldId"]

    def world(self, world_id):
        return self.server.worlds_get({"worldId": world_id})

    def change(self, **fields):
        self.server.worlds_update({"worldId": self.world_id, "expectedRevision": self.world(self.world_id)["revision"],
                                   **fields})

    def bundle(self, world_id, epoch):
        """What sharever.app sends for a start: always the world as it is stored now."""
        world = self.world(world_id)
        common = {"game": "ark_se", "mapId": world["mapId"], "hostEpoch": epoch}
        active = [mod["id"] for mod in world["mods"] if mod["enabled"]]
        return [("world.prepare", {**common, "branch": "public", "mods": active}),
                ("world.applyConfig", {**common, "settings": world["settings"], "iniOverrides": world["iniOverrides"],
                                       "gameIniOverrides": world["gameIniOverrides"], "mods": world["mods"],
                                       "activeMods": active, "launch": world["launch"], "catalogVersion": 2}),
                ("world.start", {**common, "branch": "public", "mods": active, "launch": world["launch"],
                                 "requires": {"preparedRevision": world["revision"],
                                              "appliedRevision": world["revision"]}})]

    # steps ----------------------------------------------------------------------------------------
    def host(self, pc, epoch, world_id=None):
        outcome = pc.start(world_id or self.world_id, epoch)
        self.assertEqual(outcome.state, "succeeded", outcome.detail)
        self.assertIsNotNone(pc.engine.run)

    def move(self, source, target, epoch, content=b"played"):
        """Save and stop on ``source``, Start here on ``target``. Returns the new host epoch."""
        source.stop(self.world_id, epoch, content)
        self.site.crew_pc = (target.engine, target.store)
        answers = []
        latest = dict(self.site.latest)
        target.crew.remember(self.world_id, latest, source.name)
        self.assertTrue(target.crew.start_here(self.world_id, lambda *answer: answers.append(answer), need_copy=False,
                                               latest=latest))
        self.assertEqual(answers, [(epoch + 1, None, None)])
        source.engine.mark_superseded({self.world_id: epoch})
        self.assertEqual((target.engine.worlds[uuid.UUID(self.world_id).hex].directory / "TheIsland.ark").read_bytes(),
                         content * 1000)
        return epoch + 1

    def assertSettings(self, pc, mods=ACTIVE, **changed):
        gus, game = expected(**changed)
        self.assertEqual(pc.read[0], gus, f"GameUserSettings.ini on the {pc.name}'s PC")
        self.assertEqual(pc.read[1], game, f"Game.ini on the {pc.name}'s PC")
        self.assertEqual(list(pc.engine.run.mods), mods)
        # The list goes to ARK through ActiveMods alone: nothing on the command line may override it.
        self.assertNotRegex(" ".join(pc.arguments), r"(?i)modids|activemods|automanagedmods")
        self.assertIn("?MaxPlayers=12", pc.arguments[0])

    # tests ----------------------------------------------------------------------------------------
    def test_there_and_back_every_start_reads_the_same_settings(self):
        self.host(self.a, 1)
        self.assertSettings(self.a)
        epoch = self.move(self.a, self.b, 1, b"on-a")
        self.host(self.b, epoch)
        self.assertSettings(self.b)
        self.assertTrue(travel.last_ini_check(self.b.install)["matched"])
        epoch = self.move(self.b, self.a, epoch, b"on-b")
        self.host(self.a, epoch)
        self.assertSettings(self.a)
        self.assertTrue(travel.last_ini_check(self.a.install)["matched"])

    def test_a_change_made_while_a_friend_has_the_save_is_used_at_the_friends_next_start(self):
        """The save says how the last host ran the world; sharever.app says how it runs now. sharever.app wins."""
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        order = [MODS[3], MODS[1], MODS[0]]    # the creator reorders, switches one on and takes one out
        self.change(settings={"XPMultiplier": 9, "HarvestAmountMultiplier": None},
                    iniOverrides=GUS.replace("Radius=25", "Radius=60").replace("AllowRule=Door\n", ""),
                    gameIniOverrides=GAME.replace("Multiplier=3.5", "Multiplier=7.5"),
                    mods=[{"id": number, "label": "", "enabled": True} for number in order])
        # The friend is a member of the world, not its creator: the start carries the same settings.
        self.server.worlds[self.world_id].update(role="member", canEdit=False)
        self.host(self.b, epoch)
        server = "serversettings"
        now = {"gus": {(server, "xpmultiplier"): ["9"], (server, "harvestamountmultiplier"): None,
                       (server, "activemods"): [",".join(order)], ("dinostorage2", "radius"): ["60"],
                       ("superstructures", "allowrule"): ["Wall,Roof", "Ceiling"]},
               "game": {(SHOOTER, RATE.casefold()): [row.replace("3.5", "7.5") for row in
                                                     expected()[1][(SHOOTER, RATE.casefold())]]}}
        self.assertSettings(self.b, mods=order, **now)
        self.assertIn("[dinostorage2] radius", travel.last_ini_check(self.b.install)["different"])
        # And back: the creator's PC last applied the old settings; nothing of them comes back.
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertSettings(self.a, mods=order, **now)

    def test_a_setting_changed_on_the_host_pc_stays_there_and_ends_at_its_next_start(self):
        """Changed in the game, by a mod or by hand: sharever.app's value is what every next start uses."""
        self.host(self.a, 1)
        self.a.edit(0, lambda text: text.replace("Radius=25", "Radius=99").replace("XPMultiplier=3.5", "XPMultiplier=1"))
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertSettings(self.b)
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertSettings(self.a)

    def test_mod_lines_sharever_doesnt_have_are_named_and_move_with_the_save(self):
        self.host(self.a, 1)
        self.a.engine._write(run=None)
        self.a.edit(0, lambda text: text + "[HandMadeMod]\nLimit=3\n")
        self.host(self.a, 1)
        report = travel.local_lines(self.a.install)
        self.assertEqual(report.lines(), ["[HandMadeMod] Limit=3"])
        self.assertIn("1 setting for HandMadeMod is only in the save", travel.local_lines_words(report))
        with self.assertLogs("sharever_connect.ark_hosting", "WARNING") as logs:
            epoch = self.move(self.a, self.b, 1)
        self.assertIn("1 INI line(s) on this PC aren't from sharever.app", logs.output[0])
        self.host(self.b, epoch)
        self.assertSettings(self.b, gus={("handmademod", "limit"): ["3"]})
        self.assertTrue(travel.last_ini_check(self.b.install)["matched"])

    def test_an_outdated_start_and_a_mod_that_isnt_here_never_start_the_world(self):
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        with patch("sharever_connect.ark_workshop.Workshop.acquire", side_effect=PrepareError("Steam didn’t answer.")):
            outcome = self.b.start(self.world_id, epoch)
        self.assertEqual((outcome.state, outcome.detail), ("failed", "Steam didn’t answer."))
        self.assertIsNone(self.b.read, "ARK was started without one of the world's mods")
        old, revision = self.bundle(self.world_id, epoch), self.world(self.world_id)
        self.change(iniOverrides="")
        self.host(self.b, epoch)
        self.b.engine._write(run=None)
        self.b.read = None
        with patch.object(self, "bundle", return_value=old), patch.object(self, "world", return_value=revision):
            outcome = self.b.start(self.world_id, epoch)
        self.assertEqual(outcome.state, "failed")
        self.assertIn("already has a newer version", outcome.detail)
        self.assertIsNone(self.b.read)

    def test_a_save_from_an_older_connect_without_the_lines_starts_with_the_same_settings(self):
        self.a.engine.travelling_ini = self.a.engine.travelling_mods = None   # 0.4.6 packs neither
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertSettings(self.b)
        self.assertIsNone(travel.last_ini_check(self.b.install), "nothing to compare with, and nothing claimed")

    def test_long_settings_never_keep_the_last_save_on_its_pc(self):
        """Within sharever.app's 200,000 characters a file, the comparison lines alone passed what a package may
        hold: packing failed as "damaged", so the crew never got the world's last save."""
        gus = "[BigMod]\n" + "".join(f"SomeRatherLongSettingName{n:04}=True\n" for n in range(1500))
        game = f"[{SHOOTER}]\n" + "".join(f'ConfigOverrideItemMaxQuantity=(ItemClassString="PrimalItem_Thing{n:04}_C",'
                                          "Quantity=(MaxItemQuantity=1000,bIgnoreMultiplier=true))\n"
                                          for n in range(1400))
        self.assertLess(max(len(gus), len(game)), 200_000)
        self.change(iniOverrides=gus, gameIniOverrides=game)
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertEqual(self.b.read, self.a.read)
        self.assertEqual(len(self.b.read[1][(SHOOTER, "configoverrideitemmaxquantity")]), 1400)

    def test_the_players_own_row_beside_one_of_sharevers_is_used_on_every_host(self):
        row = f'{RATE}=(ClassName="PrimalItemResource_%s_C",Multiplier=%s)\n'
        self.change(gameIniOverrides=f"[{SHOOTER}]\n" + row % ("Wood", "2.0"))
        self.host(self.a, 1)
        self.stop_only(self.a)
        self.a.edit(1, lambda text: text + row % ("Oil", "9.0"))
        self.host(self.a, 1)
        rows = lambda pc: sorted(value.split("Resource_")[1].split("_C")[0] for value in pc.read[1][(SHOOTER, RATE.casefold())])
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertEqual(rows(self.b), ["Oil", "Wood"])
        epoch = self.move(self.b, self.a, epoch)
        self.host(self.a, epoch)
        self.assertEqual(rows(self.a), ["Oil", "Wood"])

    def stop_only(self, pc):
        pc.engine._write(run=None)

    def other_world(self, pc):
        """``pc`` hosted another web world before, and stopped it."""
        world_id = self.create("Other", {"TamingSpeedMultiplier": 9, "XPMultiplier": 50}, [MODS[1]], "[OtherMod]\nA=1\n",
                               f'[{SHOOTER}]\n{RATE}=(ClassName="PrimalItemResource_Oil_C",Multiplier=9.0)\n')
        self.host(pc, 1, world_id)
        pc.engine._write(run=None)

    def test_another_worlds_settings_on_the_next_host_dont_leak_in(self):
        self.other_world(self.b)
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertSettings(self.b)

    def test_lines_another_world_left_on_the_next_host_dont_leak_in(self):
        """Lines added to one world's INIs by hand, by ARK or by a mod are that world's: up to 0.5.1 every web world
        on a PC shared one pair of files, and they applied to the next world too."""
        self.other_world(self.b)
        self.b.edit(0, lambda text: text.replace("[ServerSettings]\n", "[ServerSettings]\nDinoDamageMultiplier=7\n")
                    + "[LeftMod]\nX=1\n")
        self.b.edit(1, lambda text: text + f'[{SHOOTER}]\n{RATE}=(ClassName="PrimalItemResource_Fiber_C",Multiplier=99.0)\n')
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        self.assertSettings(self.b)

    def test_a_row_kept_with_the_world_then_removed_goes_on_the_pc_it_came_from_too(self):
        """Rows this PC had before sharever.app did ("Keep with the world") came back from the noted original when
        sharever.app dropped one of them, so this PC ran a row no other host had."""
        self.change(gameIniOverrides="")
        self.host(self.a, 1)
        self.a.engine._write(run=None)
        self.a.edit(1, lambda text: text + GAME)
        self.change(name="Crew Island, own rates")
        self.host(self.a, 1)
        for text in (GAME, GAME.replace(f'{RATE}=(ClassName="PrimalItemResource_Metal_C",Multiplier=4.0)\n', "")):
            self.a.engine._write(run=None)
            self.change(gameIniOverrides=text)
            self.host(self.a, 1)
        self.assertSettings(self.a, game={(SHOOTER, RATE.casefold()): expected()[1][(SHOOTER, RATE.casefold())][:2]})


class OwnedRowsTests(unittest.TestCase):
    """ark_studio_config.overlay: whose a row is once sharever.app has sent it (0.5.0)."""

    ROW = f'{RATE}=(ClassName="PrimalItemResource_%s_C",Multiplier=%s)\n'

    def apply(self, disk, sent, prior=()):
        from sharever_connect.ark_studio_config import overlay
        head = f"[{SHOOTER}]\n"
        made, changes = overlay(disk.encode(), head + sent, prior, settings_file=False)
        return made.decode(), changes

    def rows(self, text):
        return [line.split("Resource_")[1].split("_C")[0] for line in text.splitlines() if line.startswith(RATE)]

    def test_a_row_only_this_pc_has_stays_and_one_the_world_took_over_goes_with_it(self):
        metal, fiber = self.ROW % ("Metal", "4.0"), self.ROW % ("Fiber", "2.0") + self.ROW % ("Stone", "3.0")
        text, prior = self.apply(f"[{SHOOTER}]\n" + metal + fiber + self.ROW % ("Oil", "9.0"), metal + fiber)
        self.assertEqual(sorted(self.rows(text)), ["Fiber", "Metal", "Oil", "Stone"])
        text, prior = self.apply(text, fiber, prior)
        self.assertEqual(sorted(self.rows(text)), ["Fiber", "Oil", "Stone"])
        text, prior = self.apply(text, "", prior)
        self.assertEqual(self.rows(text), ["Oil"])

    def test_the_same_start_again_changes_no_row(self):
        wood, stone, thatch = (self.ROW % (name, "2.0") for name in ("Wood", "Stone", "Thatch"))
        for disk, starts in ((wood + stone, (wood, wood, wood)), (stone, (wood + thatch, wood, wood)),
                             (wood + stone, (wood + stone, wood, wood))):
            with self.subTest(disk=disk, starts=starts):
                text, prior = self.apply(f"[{SHOOTER}]\n" + disk, starts[0])
                seen = []
                for sent in starts[1:]:
                    text, prior = self.apply(text, sent, prior)
                    seen.append(sorted(self.rows(text)))
                self.assertEqual(seen[0], seen[1], "an identical start leaves every row as it was")
        text, prior = self.apply(f"[{SHOOTER}]\n" + wood + stone, wood)
        for _ in range(3):
            text, prior = self.apply(text, wood, prior)
            self.assertEqual(sorted(self.rows(text)), ["Stone", "Wood"], "the player's own row stays")

    def test_the_players_one_row_and_the_worlds_one_are_both_used_from_the_first_start(self):
        for key, mine, sent in ((RATE, '(ClassName="Wood",Multiplier=2.0)', '(ClassName="Stone",Multiplier=2.0)'),
                                ("DinoSpawnWeightMultipliers", "(DinoNameTag=Bronto,SpawnWeightMultiplier=2)",
                                 "(DinoNameTag=Rex,SpawnWeightMultiplier=2)")):
            with self.subTest(key=key):
                text, prior = self.apply(f"[{SHOOTER}]\n{key}={mine}\n", f"{key}={sent}\n")
                for _ in range(2):
                    self.assertTrue(mine in text and sent in text, text)
                    text, prior = self.apply(text, f"{key}={sent}\n", prior)
                text, _ = self.apply(text, "", prior)
                self.assertTrue(mine in text and sent not in text, "the world drops its own row only")

    def test_one_value_stays_one_value(self):
        for key, mine, sent in ((RATE, '(ClassName="Wood",Multiplier=2.0)', '(ClassName="Wood",Multiplier=9.0)'),
                                ("ModRule", "(Speed=2,Limit=1)", "(Speed=3,Limit=1)"), ("AllowRule", "Door", "Roof")):
            with self.subTest(key=key):
                text, prior = self.apply(f"[{SHOOTER}]\n{key}={mine}\n", f"{key}={sent}\n")
                self.assertTrue(mine not in text and sent in text, text)
                self.assertIn(mine, self.apply(text, "", prior)[0])

    def test_one_row_the_world_took_over_goes_with_it(self):
        wood, stone = self.ROW % ("Wood", "2.0"), self.ROW % ("Stone", "3.0")
        text, prior = self.apply(f"[{SHOOTER}]\n" + wood, wood + stone)
        self.assertEqual(self.rows(self.apply(text, "", prior)[0]), [])

    def test_a_value_of_this_pc_that_differs_comes_back_when_the_world_drops_its_own(self):
        text, prior = self.apply(f"[{SHOOTER}]\nMatingIntervalMultiplier=0.5\n", "MatingIntervalMultiplier=0.1\n")
        self.assertIn("MatingIntervalMultiplier=0.1", text)
        self.assertIn("MatingIntervalMultiplier=0.5", self.apply(text, "", prior)[0])

    def test_an_edited_row_stops_the_start_with_words_that_work(self):
        from sharever_connect.ark_studio_config import PrepareError
        sent = self.ROW % ("Metal", "4.0") + self.ROW % ("Fiber", "2.0")
        text, prior = self.apply(f"[{SHOOTER}]\n", sent)
        with self.assertRaises(PrepareError) as caught:
            self.apply(text.replace("4.0", "5.0"), sent, prior)
        words = str(caught.exception)
        self.assertIn(RATE, words)
        self.assertIn("Game.ini", words)
        self.assertIn(f"delete every {RATE} line", words)
        # What it says to do works: with those lines gone, the world's own are written again.
        cleared = "".join(line for line in text.splitlines(True) if not line.startswith(RATE))
        self.assertEqual(sorted(self.rows(self.apply(cleared, sent, prior)[0])), ["Fiber", "Metal"])


if __name__ == "__main__":
    unittest.main()
