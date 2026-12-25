"""Admin commands (contract v2.3): validation, fixed RCON templates, per-world access lists."""

import json
import os
import shutil
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_local_protocol import (
    UNANSWERED, AdminAction, AdminCommand, NoReply, Unanswered, execute_admin,
)
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World
from sharever_connect.command_execution import ADMIN_KINDS, Execution, Lease, parse_payload
from sharever_connect.device_protocol import (
    ADMIN_COMMAND_TYPES, COMMAND_TYPES, ProtocolError, command_types, encode_request, validate,
)
from sharever_connect.preparation_io import PrepareError
from sharever_connect.world_config import ADMINS, BANS, WorldConfigs, local_owner, web_owner
from tests.test_handover import write_saves

WORLD_ID = "313dd61d-1683-4022-a691-4919f2d121f2"
KEY = uuid.UUID(WORLD_ID).hex
ALICE, BOB = "76561198000000001", "76561198000000002"
SCOPE = Scope(WORLD_ID, 3, 2)
BASE = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 2}


def claim(kind, **payload):
    return SimpleNamespace(kind=kind, scope=SCOPE, payload=BASE | payload, command_id=str(uuid.uuid4()))


def connection():
    sock = Mock()
    sock.__enter__ = Mock(return_value=sock)
    sock.__exit__ = Mock(return_value=False)
    return sock


class ProtocolTests(unittest.TestCase):
    def test_commands_use_fixed_templates_and_reject_anything_else(self):
        self.assertEqual(AdminCommand(AdminAction.KICK, ALICE).body, f"KickPlayer {ALICE}".encode())
        self.assertEqual(AdminCommand(AdminAction.BAN, ALICE).body, f"BanPlayer {ALICE}".encode())
        self.assertEqual(AdminCommand(AdminAction.UNBAN, ALICE).body, f"UnbanPlayer {ALICE}".encode())
        self.assertEqual(AdminCommand(AdminAction.PLAYERS).body, b"ListPlayers")
        self.assertEqual(AdminCommand(AdminAction.BROADCAST, "Server restarts in 5 min – säve!").body,
                         "ServerChat Server restarts in 5 min – säve!".encode())
        for action, value in ((AdminAction.KICK, "7656119800000000"), (AdminAction.KICK, f"{ALICE}; DoExit"),
                              (AdminAction.BAN, " " + ALICE), (AdminAction.UNBAN, None), (AdminAction.PLAYERS, ALICE),
                              (AdminAction.BROADCAST, ""), (AdminAction.BROADCAST, "a" * 201),
                              (AdminAction.BROADCAST, "hi\nDoExit"), (AdminAction.BROADCAST, "tab\there"),
                              (AdminAction.BROADCAST, " padded"), (AdminAction.BROADCAST, "bell\x07"),
                              ("DoExit", None)):
            with self.subTest(action=action, value=value), self.assertRaises(ValueError):
                AdminCommand(action, value)
        self.assertNotIn(ALICE, repr(AdminCommand(AdminAction.BAN, ALICE)))
        self.assertNotIn("secret", repr(AdminCommand(AdminAction.BROADCAST, "secret plan")))

    def test_player_list_keeps_ids_and_trimmed_names_only(self):
        roster = (f"0. Name, with comma, {ALICE}\n1. {'L' * 60}, {BOB}\n2. Broken row\n"
                  f"3. Bell\x07Name, {BOB}").encode()
        with (patch("sharever_connect.ark_local_protocol.socket.create_connection", return_value=connection()),
              patch("sharever_connect.ark_local_protocol.secrets.randbelow", return_value=1),
              patch("sharever_connect.ark_local_protocol._receive", side_effect=[(2, 2, b""), (3, 0, roster)])):
            players = execute_admin(29003, "placeholder", AdminCommand(AdminAction.PLAYERS))
        self.assertEqual(players, [{"steamId": ALICE, "name": "Name, with comma"},
                                   {"steamId": BOB, "name": "L" * 40}, {"steamId": BOB, "name": "BellName"}])

    def test_rcon_connects_only_to_loopback(self):
        sock = connection()
        with (patch("sharever_connect.ark_local_protocol.socket.create_connection", return_value=sock) as connect,
              patch("sharever_connect.ark_local_protocol.secrets.randbelow", return_value=1),
              patch("sharever_connect.ark_local_protocol._receive", side_effect=[(2, 2, b""), (3, 0, b"")])):
            execute_admin(29003, "placeholder", AdminCommand(AdminAction.KICK, ALICE))
        self.assertEqual(connect.call_args[0][0], ("127.0.0.1", 29003))
        with self.assertRaises(ValueError):
            execute_admin(29003, "placeholder", "KickPlayer 1")


class PayloadTests(unittest.TestCase):
    def test_payloads_are_exact(self):
        self.assertEqual(parse_payload(claim("world.kick", steamId=ALICE)).command.argument, ALICE)
        self.assertEqual(parse_payload(claim("world.admins", steamIds=[ALICE, BOB])).admins, (ALICE, BOB))
        self.assertEqual(parse_payload(claim("world.admins", steamIds=[])).admins, ())
        self.assertEqual(parse_payload(claim("world.admins", steamIds=[BOB, ALICE, BOB])).admins, (BOB, ALICE))
        self.assertEqual(parse_payload(claim("world.admins", steamIds=[ALICE], beforeStart=True)).admins, (ALICE,))
        self.assertIsNone(parse_payload(claim("world.players")).command.argument)
        bad = [claim("world.kick"), claim("world.kick", steamId=ALICE, extra=1), claim("world.kick", steamId=12),
               claim("world.ban", steamId="123"), claim("world.broadcast", message="two\nlines"),
               claim("world.broadcast", message=5), claim("world.broadcast", message="hi|DoExit"), claim("world.players", steamId=ALICE),
               claim("world.admins", steamIds=[ALICE], beforeStart="yes"), claim("world.ban", steamId=ALICE, beforeStart=True),
               claim("world.admins", beforeStart=True), claim("world.admins", steamIds=ALICE),
               claim("world.admins", steamIds=[f"7656119{index:010d}" for index in range(51)]),
               SimpleNamespace(kind="world.kick", scope=SCOPE, payload=BASE | {"hostEpoch": 3, "steamId": ALICE})]
        for item in bad:
            with self.subTest(payload=item.payload), self.assertRaises(PrepareError) as raised:
                parse_payload(item)
            self.assertNotIn(ALICE, str(raised.exception))

    def test_request_repr_carries_no_id_or_message(self):
        self.assertNotIn(ALICE, repr(parse_payload(claim("world.ban", steamId=ALICE))))
        self.assertNotIn("hello", repr(parse_payload(claim("world.broadcast", message="hello"))))

    def test_admin_commands_are_offered_only_to_a_v23_server(self):
        self.assertEqual(command_types(2), COMMAND_TYPES)
        self.assertEqual(command_types(None), COMMAND_TYPES)
        self.assertEqual(command_types(3), COMMAND_TYPES + ADMIN_COMMAND_TYPES)
        self.assertEqual(set(ADMIN_COMMAND_TYPES), set(ADMIN_KINDS))

    def test_the_requests_that_carry_them_pass_connects_own_wire_check(self):
        # Connect checks every request before sending it; a heartbeat that failed this check
        # dropped the connection once a v2.3 server unlocked the admin types.
        heartbeat = {"contract": 2, "agentVersion": "0.3.0", "reported": {"capabilities": {
            "contractMinor": 3, "games": {"ark_se": {"branches": ["public"], "commands": list(command_types(3))}},
            "features": ["worldReport", "commandLease", "deletedWorlds", "worldName"]}}}
        encode_request("heartbeat", heartbeat)
        heartbeat["reported"]["capabilities"]["features"].append("worldUnknown")
        with self.assertRaises(ProtocolError):
            encode_request("heartbeat", heartbeat)
        heartbeat["reported"]["capabilities"]["features"].pop()
        heartbeat["reported"]["capabilities"]["games"]["ark_se"]["commands"].append("world.unknown")
        with self.assertRaises(ProtocolError):
            encode_request("heartbeat", heartbeat)
        encode_request("worlds/players", {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 2,
                                          "observedAt": "2026-12-05T16:00:00.000Z",
                                          "players": [{"steamId": ALICE, "name": "Player"}]})
        with self.assertRaises(ProtocolError):
            encode_request("worlds/players", {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 2,
                                              "observedAt": "2026-12-05T16:00:00.000Z",
                                              "players": [{"steamId": "1", "name": "Player"}]})


class FakeHost:
    def __init__(self, root, *, running=True, online=()):
        self.storage_available = True
        self.worlds = {KEY: World(KEY, "TheIsland", "Crew Island", str(root), studio=True, managed_epoch=2)}
        self.run = SimpleNamespace(world=KEY, studio_scope=SCOPE) if running else None
        self.online = list(online)
        self.sent = []

    def web_deleted(self, world_id):
        return False

    def _superseded(self, scope):
        return False

    def admin(self, scope, command):
        if self.run is None:
            raise PrepareError("This world is not running on this PC.")
        self.sent.append(command)
        if command.action is AdminAction.PLAYERS:
            return [{"steamId": value, "name": "Player"} for value in self.online]
        return None


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lease = Lease()
        self.lease.renew(float("inf"))
        self.enterContext(patch("sharever_connect.command_execution.install_lock",
                                side_effect=lambda _: __import__("contextlib").nullcontext()))

    def run_command(self, host, kind, **payload):
        item = claim(kind, **payload)
        return Execution(host, self.root).perform(item, parse_payload(item), self.lease)

    def test_players_are_reported_for_the_running_world(self):
        outcome = self.run_command(FakeHost(self.root, online=[ALICE]), "world.players")
        self.assertEqual(outcome.state, "succeeded")
        self.assertEqual(outcome.report["players"], [{"steamId": ALICE, "name": "Player"}])
        self.assertEqual((outcome.report["worldId"], outcome.report["hostEpoch"]), (WORLD_ID, 2))
        validate("PlayersReport", outcome.report)

    def test_kick_needs_the_player_online_and_details_name_nobody(self):
        host = FakeHost(self.root, online=[BOB])
        outcome = self.run_command(host, "world.kick", steamId=ALICE)
        self.assertEqual((outcome.state, outcome.detail), ("failed", "That player isn’t online."))
        self.assertEqual([command.action for command in host.sent], [AdminAction.PLAYERS])
        outcome = self.run_command(host, "world.kick", steamId=BOB)
        self.assertEqual((outcome.state, outcome.detail), ("succeeded", "Player kicked."))
        self.assertEqual(host.sent[-1].body, f"KickPlayer {BOB}".encode())
        for kind in ("world.ban", "world.unban"):
            outcome = self.run_command(host, kind, steamId=ALICE)
            self.assertEqual(outcome.state, "succeeded")
            self.assertNotIn(ALICE, outcome.detail)
        outcome = self.run_command(host, "world.broadcast", message="Restart soon")
        self.assertNotIn("Restart", outcome.detail)

    def test_an_interrupted_read_fails_but_an_interrupted_change_stays_unknown(self):
        from sharever_connect.command_execution import INTERRUPTED, UncertainOperation

        host = FakeHost(self.root, online=[ALICE])
        host.admin = Mock(side_effect=UncertainOperation)
        self.assertEqual((self.run_command(host, "world.players").state, self.run_command(host, "world.players").detail),
                         ("failed", INTERRUPTED))
        self.assertIsNone(self.run_command(host, "world.broadcast", message="Hello").state)

    def test_a_command_that_went_out_without_an_answer_says_it_may_have_worked(self):
        host = FakeHost(self.root, online=[ALICE])
        host.admin = Mock(side_effect=Unanswered(UNANSWERED))
        outcome = self.run_command(host, "world.broadcast", message="Hello")
        self.assertEqual((outcome.state, outcome.detail), ("failed", UNANSWERED))
        host.admin = Mock(side_effect=NoReply("late"))   # a list that didn't come: nothing to be careful about
        self.assertIn("isn’t answering", self.run_command(host, "world.players").detail)

    def test_commands_for_a_stopped_or_other_world_fail(self):
        outcome = self.run_command(FakeHost(self.root, running=False), "world.ban", steamId=ALICE)
        self.assertEqual((outcome.state, outcome.detail), ("failed", "This world is not running on this PC."))
        host = FakeHost(self.root)
        host.worlds[KEY] = World(KEY, "TheIsland", "Crew Island", str(self.root), studio=True, managed_epoch=1)
        self.assertEqual(self.run_command(host, "world.players").detail, "This PC doesn’t have this world yet. Start the world to set it up here.")

    def test_an_admin_list_always_ends_in_a_clear_answer(self):
        """An unknown outcome would hold up the start the list was sent ahead of."""
        from sharever_connect.command_execution import SAFE_TO_FAIL, UncertainOperation
        self.assertIn("world.admins", SAFE_TO_FAIL)
        for error in (UncertainOperation(), OSError("in use"), PrepareError("no")):
            with patch.object(WorldConfigs, "write_access", side_effect=error):
                outcome = self.run_command(FakeHost(self.root, running=False), "world.admins", steamIds=[ALICE],
                                           beforeStart=True)
            self.assertEqual(outcome.state, "failed", error)
            self.assertNotIn(ALICE, outcome.detail)

    def test_the_admin_list_may_come_before_the_worlds_first_start_here(self):
        host = FakeHost(self.root, running=False)
        host.worlds[KEY] = World(KEY, "TheIsland", "Crew Island", str(self.root), studio=True)   # no host epoch yet
        WorldConfigs(self.root).config.mkdir(parents=True)
        outcome = self.run_command(host, "world.admins", steamIds=[ALICE])
        self.assertEqual((outcome.state, outcome.detail), ("succeeded", "Admin list saved."))
        self.assertEqual(WorldConfigs(self.root).read_access(web_owner(WORLD_ID), ADMINS), f"{ALICE}\r\n".encode())
        self.assertEqual(self.run_command(host, "world.players").state, "failed", "nothing else goes to it yet")

    def test_admin_list_goes_to_the_studio_worlds_own_copy(self):
        configs = WorldConfigs(self.root)
        configs.config.mkdir(parents=True)
        (configs.config / "GameUserSettings.ini").write_bytes(b"[ServerSettings]\r\n")
        configs.activate(local_owner("a" * 32))
        admins = self.root / "server/ShooterGame/Saved/AllowedCheaterSteamIDs.txt"
        outcome = self.run_command(FakeHost(self.root, running=False), "world.admins", steamIds=[ALICE, BOB])
        self.assertEqual((outcome.state, outcome.detail), ("succeeded", "Admin list saved."))
        # The local world on disk keeps no admins; the Studio world gets them when it is switched in.
        self.assertFalse(admins.exists())
        self.assertEqual(configs.read_access(web_owner(WORLD_ID), ADMINS), f"{ALICE}\r\n{BOB}\r\n".encode())
        configs.activate(web_owner(WORLD_ID), empty_ok=True)
        self.assertEqual(admins.read_bytes(), f"{ALICE}\r\n{BOB}\r\n".encode())
        configs.activate(local_owner("a" * 32))
        self.assertFalse(admins.exists())
        configs.activate(web_owner(WORLD_ID))
        outcome = self.run_command(FakeHost(self.root), "world.admins", steamIds=[])
        self.assertEqual(outcome.detail, "Admin list saved. It takes effect at the next start.")
        self.assertFalse(admins.exists())


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class HandoverAccessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "source"), studio=True, managed_epoch=4)
        write_saves(self.world)
        configs = WorldConfigs(self.world.install)
        configs.write_access(web_owner(WORLD_ID), BANS, f"{ALICE}\r\n{ALICE}\r\nnot an id\r\n".encode())
        configs.write_access(web_owner(WORLD_ID), ADMINS, f"{BOB}\n".encode("utf-16"))
        self.snapshot, _ = world_saves.take(self.world, "manual")

    def test_bans_and_admins_move_with_the_world(self):
        package = world_handoff.export_package(self.world, self.snapshot, self.root / "out", world_id=WORLD_ID,
                                               host_epoch=4)
        self.assertEqual(package.access, {"bans": [ALICE], "admins": [BOB]})
        target = ArkHosting(self.root / "target.json", lambda _: None)
        install = self.root / "target"
        configs = WorldConfigs(install)
        configs.config.mkdir(parents=True)
        (configs.config / "GameUserSettings.ini").write_bytes(b"[ServerSettings]\r\n")
        configs.activate(local_owner("b" * 32))
        target.import_handover(install, package)
        # Stored as the Studio world's own lists, not on the local world that is on disk.
        self.assertEqual(configs.read_access(web_owner(WORLD_ID), BANS), f"{ALICE}\r\n".encode())
        self.assertEqual(configs.read_access(web_owner(WORLD_ID), ADMINS), f"{BOB}\r\n".encode())
        self.assertIsNone(configs.read_access(local_owner("b" * 32), BANS))

    def test_packages_without_lists_still_import_and_bad_lists_are_refused(self):
        package = world_handoff.export_package(self.world, self.snapshot, self.root / "out", world_id=WORLD_ID,
                                               host_epoch=4)
        for access in (None, {"bans": ["123"]}, {"bans": [ALICE, ALICE]}, {"other": []}, {"admins": ALICE}):
            with zipfile.ZipFile(package.path) as source:
                metadata = json.loads(source.read("handoff.json"))
                members = {item: source.read(item) for item in source.namelist() if item != "handoff.json"}
            if access is None:
                metadata.pop("access")
            else:
                metadata["access"] = access
            path = self.root / f"case-{len(str(access))}.sharever-world"
            with zipfile.ZipFile(path, "w") as target:
                target.writestr("handoff.json", json.dumps(metadata))
                for name, data in members.items():
                    target.writestr(name, data)
            with self.subTest(access=access):
                if access is None:
                    self.assertIsNone(world_handoff.read_package(path).access)
                else:
                    with self.assertRaises(world_handoff.HandoffError):
                        world_handoff.read_package(path)


if __name__ == "__main__":
    unittest.main()
