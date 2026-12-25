import os
import struct
import socket
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psutil

from sharever_connect.ark_hosting import LOAD_STOPPED, ArkHosting, Evidence, Phase, Ports, Run
from sharever_connect.ark_join import STEAM_LAUNCH, ClientState, JoinStage, JoinTarget, ark_client_state, check_client
from sharever_connect.ark_local_protocol import GameQuery, LocalOperation, ObservationError, execute_local, parse_info
from sharever_connect.ark_process import PREFERRED_GAME_PORT, sockets_owned, take_ports
from sharever_connect import ark_firewall, ark_network
from sharever_connect.ark_worlds import World, own_world_directory, save_stamp, session_name, valid_session_name
from sharever_connect.preparation_io import PrepareError


def info_packet():
    fields = b"Sharever-123 - (v361.7)\0TheIsland\0ark_survival_evolved\0ARK: Survival Evolved\0"
    return b"\xff\xff\xff\xffI\x11" + fields + struct.pack("<HBBB", 0, 1, 4, 0) + b"dw\x00\x01"


class LocalProtocolTests(unittest.TestCase):
    def test_reads_real_shape_without_retaining_player_identity(self):
        self.assertEqual(parse_info(info_packet()), GameQuery("Sharever-123 - (v361.7)", "TheIsland", 1))
        with self.assertRaises(ObservationError):
            parse_info(info_packet().replace(b"ark_survival_evolved", b"unrelated"))
        with self.assertRaises(ObservationError):
            parse_info(info_packet()[:-4])

    def test_rejects_arbitrary_requests_before_connecting(self):
        with patch("sharever_connect.ark_local_protocol.socket.create_connection") as connect:
            with self.assertRaises(ValueError):
                execute_local(29001, "placeholder", "not a local operation")
            connect.assert_not_called()

    def test_confirms_only_the_exact_steam_id_from_a_roster(self):
        steam_id = 0x0110000100000000 + 1234
        roster = f"0. Name, with comma, {steam_id}\n1. Other, {steam_id + 1}".encode("ascii")
        connection = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        for account, result in ((steam_id, True), (steam_id - 1, False), (None, 2)):
            with (patch("sharever_connect.ark_local_protocol.socket.create_connection", return_value=connection),
                  patch("sharever_connect.ark_local_protocol.secrets.randbelow", return_value=1),
                  patch("sharever_connect.ark_local_protocol._receive", side_effect=[(2, 2, b""), (3, 0, roster)])):
                self.assertEqual(execute_local(29001, "placeholder", LocalOperation.PLAYERS, steam_account=account),
                                 result)

    def test_rcon_socket_must_listen_on_loopback_or_wildcard_only(self):
        process = Mock()
        ports = Ports(29500, 29502, 29503)

        def tcp(ip):
            return SimpleNamespace(type=socket.SOCK_STREAM, status="LISTEN", laddr=SimpleNamespace(ip=ip, port=ports.rcon))

        for listeners, expected in (([tcp("127.0.0.1")], True), ([tcp("0.0.0.0")], True),
                                    ([tcp("0.0.0.0"), tcp("::")], True), ([tcp("192.168.1.5")], False),
                                    ([tcp("0.0.0.0"), tcp("192.168.1.5")], False), ([], False)):
            with self.subTest(listeners=[item.laddr.ip for item in listeners]):
                process.net_connections.return_value = listeners
                self.assertIs(sockets_owned(process, ports, require_rcon=True), expected)

    def test_game_and_query_ports_may_bind_all_interfaces(self):
        process = Mock()
        ports = Ports(7777, 27015, 29503)
        process.net_connections.return_value = [
            SimpleNamespace(type=socket.SOCK_DGRAM, status="NONE", laddr=SimpleNamespace(ip="0.0.0.0", port=port))
            for port in (7777, 27015)]
        self.assertTrue(sockets_owned(process, ports))


class NetworkTests(unittest.TestCase):
    def test_ports_prefer_ark_defaults_and_fall_back_when_taken(self):
        reserve, game, query, rcon = take_ports()
        with reserve:
            if game != PREFERRED_GAME_PORT:
                self.skipTest("Port 7777 is in use on this PC")
            self.assertIn(query, range(27015, 27021))
            again, other, _, _ = take_ports()  # 7777 is now held by the first reservation
            with again:
                self.assertNotEqual(other, PREFERRED_GAME_PORT)
            Ports(game, query, rcon)

    def test_firewall_change_is_one_script_with_exact_rules_and_legacy_cleanup(self):
        exe = Path(r"C:\Users\O'Brien\Sharever\server\ShooterGame\Binaries\Win64\ShooterGameServer.exe")
        script = ark_firewall.apply_script(exe, Ports(7777, 27015, 32330))
        game, control = ark_firewall.rule_names(exe)
        # A lone CimInstance returned from a function has no usable .Count (found on real Windows).
        self.assertIn("$rules = @(Only $name)", ark_firewall._CHECK)
        self.assertTrue(game.startswith("Sharever Connect ARK ") and game.endswith(" game"))
        self.assertTrue(control.startswith("Sharever Connect ARK ") and control.endswith(" control"))
        self.assertIn("$PORTS = @('7777','7778','27015')", script)
        self.assertIn("O''Brien", script)  # quoted, not injectable
        # Private to Sharever Network: the game ports answer only 127.0.0.1, where sharever-netd delivers friends.
        self.assertIn("-Action Block -Profile Any -Program $EXE `\n    -Protocol UDP -RemoteAddress $REMOTE",
                      script)
        self.assertNotIn("-Action Allow", script)
        self.assertIn("'Block' 'UDP' @('Any')", ark_firewall._CHECK)   # every UDP port, not just three
        self.assertIn("-Action Block -Profile Any -Program $EXE `\n    -Protocol TCP -RemoteAddress $REMOTE", script)
        self.assertNotIn("32330", script)  # the control port is blocked whatever it is
        self.assertIn("Sharever Connect Local ARK ", script)  # legacy local-only rule is removed
        from sharever_connect.uninstall import FIREWALL_NAME
        self.assertTrue(FIREWALL_NAME in game and FIREWALL_NAME in control)  # Remove finds them by name

    def test_firewall_prompt_only_when_rules_differ_and_result_is_read_back(self):
        exe, ports = Path("C:/x/ShooterGameServer.exe"), Ports(7777, 27015, 32330)
        for statuses, prompts, ok in (([0], 0, True), ([2, 0], 1, True), ([2, 2], 1, False), ([3], 0, False)):
            with self.subTest(statuses=statuses), \
                    patch.object(ark_firewall, "_status", side_effect=statuses), \
                    patch.object(ark_firewall, "run_setup", return_value=0) as setup:
                if ok:
                    ark_firewall.ensure_rules(exe, ports)
                else:
                    with self.assertRaises(PrepareError):
                        ark_firewall.ensure_rules(exe, ports)
                self.assertEqual(setup.call_count, prompts)

    def test_reachability_reports_each_address_kind(self):
        found = {"lan": ["192.168.0.20"], "tailscale": []}
        answers = {"192.168.0.20": GameQuery("Sharever-abc - (v361.7)", "TheIsland", 0)}

        def query(port, host, timeout=1.0):
            if host not in answers:
                raise OSError
            return answers[host]

        with patch.object(ark_network, "query_game", query):
            self.assertEqual(ark_network.reachability(27015, "Sharever-abc", loopback_ok=True, found=found),
                             {"loopback": "ok", "lan": "ok", "tailscale": "unknown"})
            self.assertEqual(ark_network.reachability(27015, "Sharever-other", loopback_ok=True, found=found)["lan"],
                             "unreachable")
            found["tailscale"] = ["100.64.0.51"]
            self.assertEqual(ark_network.reachability(27015, "Sharever-abc", loopback_ok=True, found=found)["tailscale"],
                             "unreachable")

    def test_address_kinds_skip_loopback_link_local_and_public(self):
        entry = lambda ip: SimpleNamespace(family=socket.AF_INET, address=ip)
        interfaces = {"Wi-Fi": [entry("192.168.0.20"), entry("169.254.3.4")], "Tailscale": [entry("100.64.0.51")],
                      "Loopback": [entry("127.0.0.1")], "Hamachi": [entry("25.1.2.3")], "Down": [entry("10.0.0.5")]}
        stats = {name: SimpleNamespace(isup=name != "Down") for name in interfaces}
        with patch.object(ark_network.psutil, "net_if_addrs", return_value=interfaces), \
                patch.object(ark_network.psutil, "net_if_stats", return_value=stats):
            self.assertEqual(ark_network.addresses(), {"lan": ["192.168.0.20"], "tailscale": ["100.64.0.51"]})


class SteamJoinTests(unittest.TestCase):
    def test_steam_opens_the_retail_app_and_does_not_dispatch_a_rejected_invite(self):
        self.assertEqual(STEAM_LAUNCH, "steam://rungameid/346110")
        self.assertEqual(JoinTarget("world", "session", "TheIsland", 52132, 54731).game_port, 52132)
        for invalid in (None, 0, True, 65536, "52132?password=custom"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                JoinTarget("world", "session", "TheIsland", 52132, invalid)
        with self.assertRaises(ValueError):
            JoinTarget("world", "session", "TheIsland", 52132, 52133)

    def test_checks_steam_game_and_public_branch_separately(self):
        client = dict(kind="client", app_id="346110", branch="public", build="21291776")
        for updates, expected in (({}, None), ({"app_id": "2399830"}, JoinStage.CLIENT_NOT_FOUND),
                                  ({"kind": "existing server"}, JoinStage.CLIENT_NOT_FOUND),
                                  ({"branch": "preaquatica"}, JoinStage.CLIENT_INCOMPATIBLE),
                                  # A different or unknown public build only warns; it never blocks.
                                  ({"build": "99999999"}, None), ({"build": None}, None)):
            with self.subTest(updates=updates):
                found = SimpleNamespace(installations=(SimpleNamespace(**(client | updates)),))
                self.assertIs(check_client(found), expected)

    def test_dedicated_server_does_not_count_as_the_client(self):
        with patch("sharever_connect.ark_join.psutil.process_iter") as processes:
            processes.return_value = [SimpleNamespace(info={"name": "ShooterGameServer.exe"})]
            self.assertIs(ark_client_state(), ClientState.CLOSED)
            processes.return_value.append(SimpleNamespace(info={"name": "ShooterGame_BE.exe"}))
            self.assertIs(ark_client_state(), ClientState.STARTING)
            processes.return_value.append(SimpleNamespace(info={"name": "ShooterGame.exe"}))
            self.assertIs(ark_client_state(), ClientState.OPEN)


@unittest.skipUnless(os.name == "nt", "Windows native join monitor")
class JoinFlowTests(unittest.TestCase):
    def make(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.local import Paths

        app = QApplication.instance() or QApplication([])
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        jobs = HostingJobs(paths, SimpleNamespace(), app)
        self.addCleanup(jobs.deleteLater)
        self.addCleanup(jobs.close)
        target = JoinTarget("world", "Sharever-abc", "TheIsland", 7777, 27015)
        jobs.join_target = target
        jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=target.world, join_target=target)
        return jobs, target

    def test_join_preselects_arks_lan_list_only_while_ark_is_closed(self):
        jobs, target = self.make()
        jobs.engine.check_join_target = lambda _: None
        inventory = SimpleNamespace(installations=("client",))
        for state, expected in ((ClientState.CLOSED, 1), (ClientState.OPEN, 0), (ClientState.STARTING, 0)):
            with self.subTest(state=state), \
                    patch("sharever_connect.hosting_panel.discover", return_value=inventory), \
                    patch("sharever_connect.hosting_panel.check_client", return_value=None), \
                    patch("sharever_connect.hosting_panel.ark_client_state", return_value=state), \
                    patch("sharever_connect.hosting_panel.preset_filter") as preset, \
                    patch.object(jobs, "_join_status"):
                jobs.join_stage = None
                jobs.request_join()
                jobs.join_preflight.result(timeout=5)
                self.assertEqual(preset.call_count, expected)
                if expected:
                    self.assertEqual(preset.call_args.args, (("client",), 5, jobs.state_dir))

    def test_join_opens_ark_once_then_waits_for_the_roster(self):
        jobs, target = self.make()
        for state in (ClientState.CLOSED, ClientState.STARTING, ClientState.OPEN):
            with self.subTest(state=state), \
                    patch("sharever_connect.hosting_panel.QDesktopServices.openUrl", return_value=True) as launch:
                jobs.join_id = uuid.uuid4()
                jobs.join_stage = JoinStage.CHECKING
                jobs.steam_handoff_until = 0.0
                jobs._checked_join(jobs.join_id, None, state)
                self.assertEqual(launch.call_count, int(state is ClientState.CLOSED))
                if launch.called:
                    self.assertEqual(launch.call_args.args[0].toString(), STEAM_LAUNCH)
                self.assertIs(jobs.join_stage, JoinStage.IN_GAME)
                self.assertTrue(jobs.joining)
                self.assertEqual(JoinStage.IN_GAME.text(target),
                                 "In ARK, choose Join ARK and pick “Sharever-abc” from the LAN list. The first join "
                                 "can take a few minutes.")
                jobs._observe_join(uuid.uuid4(), True)  # another attempt never counts
                self.assertIs(jobs.join_stage, JoinStage.IN_GAME)
                jobs._observe_join(jobs.join_id, False)
                self.assertIs(jobs.join_stage, JoinStage.IN_GAME)
                jobs._observe_join(jobs.join_id, True)
                self.assertIs(jobs.join_stage, JoinStage.JOINED)
        jobs.join_id = uuid.uuid4()
        jobs.join_stage = JoinStage.IN_GAME
        jobs.join_deadline = 0.0
        jobs._observe_join(jobs.join_id, False)
        self.assertIs(jobs.join_stage, JoinStage.STILL_LOADING)   # ARK is open: it may still load

    def test_join_problems_and_steam_failure_are_reported(self):
        jobs, _ = self.make()
        jobs.join_id = uuid.uuid4()
        jobs.join_stage = JoinStage.CHECKING
        jobs._checked_join(jobs.join_id, JoinStage.FIREWALL_UNVERIFIED, None)
        self.assertIs(jobs.join_stage, JoinStage.FIREWALL_UNVERIFIED)
        jobs.join_stage = JoinStage.CHECKING
        with patch("sharever_connect.hosting_panel.QDesktopServices.openUrl", return_value=False):
            jobs._checked_join(jobs.join_id, None, ClientState.CLOSED)
        self.assertIs(jobs.join_stage, JoinStage.STEAM_UNAVAILABLE)
        self.assertFalse(hasattr(jobs, "local_route_active"))


class HostingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.world = World("a" * 32, "TheIsland", "The Island", str(self.root / "install"))
        self.run = Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0)
        self.observed = []
        # This PC's own LAN and Tailscale addresses are never asked: what they answer depends on the PC.
        self.enterContext(patch("sharever_connect.ark_network.addresses", return_value={"lan": [], "tailscale": []}))
        self.host = ArkHosting(self.root / "host.json", self.observed.append)
        self.host.worlds[self.world.key] = self.world
        self.host._write(run=self.run)

    def test_a_run_that_ended_with_a_problem_still_says_which_world_it_was(self):
        self.host._emit(Phase.READY, True)
        self.assertEqual((self.observed[-1].world, self.observed[-1].ended_world), (self.world.key, None))
        with patch.object(self.host, "_process", return_value=None):
            self.host.observe()
        for _ in range(2):   # as it ends, and at every look after it
            crashed = self.observed[-1]
            self.assertEqual((crashed.phase, crashed.world, crashed.ended_world),
                             (Phase.CRASHED, None, self.world.key))
            self.host.observe()
        self.host._write(run=None, last=self.host.last)   # another world noted meanwhile
        self.assertEqual(self.host.ended_world, self.world.key)
        self.host.dismiss_note()
        self.host.observe()
        self.assertEqual((self.observed[-1].phase, self.observed[-1].ended_world), (Phase.STOPPED, None))
        self.host._write(run=self.run)
        self.host._write(run=None)                        # a clean stop has no problem to tell
        self.assertIsNone(self.host.ended_world)
        self.host._write(run=self.run)
        self.host._write(run=None, last=LOAD_STOPPED)   # nor has a start the player cancelled
        self.assertIsNone(self.host.ended_world)

    def test_starting_worlds_carry_an_estimate_and_only_this_processs_runs_are_timed(self):
        from sharever_connect.estimates import Estimate

        with patch("sharever_connect.estimates.hardware", return_value=(8 * 2**30, 4)):
            self.host._emit(Phase.RUNNING, True)
        evidence = self.observed[-1]
        self.assertEqual(evidence.started_at, 1.0)
        self.assertEqual(evidence.expected_start, Estimate(294, 588, False))
        self.host._emit(Phase.READY, True)
        self.assertIsNone(self.observed[-1].expected_start)
        self.assertFalse(self.host.startup.path.exists())
        self.host.startup.record(self.world.install, 80)
        self.host._expected.clear()
        self.host._emit(Phase.STARTING)
        self.assertTrue(self.observed[-1].expected_start.measured)

    def test_reports_server_cpu_and_memory_only_for_the_owned_running_process(self):
        process = Mock(pid=481)
        process.cpu_percent.return_value = 80.0
        process.memory_info.return_value = SimpleNamespace(rss=6 * 1024**3)
        self.host._observed_process = process
        with patch("sharever_connect.ark_hosting.psutil.cpu_count", return_value=8):
            self.host._emit(Phase.READY, True)
            first = self.observed[-1]
            self.host._emit(Phase.READY, True)
            second = self.observed[-1]
        self.assertIsNone(first.server_cpu_percent)  # needs two samples
        self.assertEqual(first.server_memory_bytes, 6 * 1024**3)
        self.assertEqual(second.server_cpu_percent, 10.0)  # 80% of one core on 8 logical CPUs
        process.memory_info.side_effect = psutil.NoSuchProcess(481)
        self.host._emit(Phase.READY, True)
        self.assertIsNone(self.observed[-1].server_memory_bytes)
        self.host._emit(Phase.STOPPED)
        self.assertEqual((self.observed[-1].server_cpu_percent, self.observed[-1].server_memory_bytes), (None, None))

    def test_local_arguments_keep_port_and_credentials_controlled(self):
        args = self.run.arguments(self.world, "local-generated-password")
        self.assertIn(f"?AltSaveDirectoryName={self.world.slot}?", args[0])
        self.assertIn("?RCONPort=29503", args[0])
        self.assertFalse(any(arg.casefold().startswith("-multihome") for arg in args))  # friends can reach it
        self.assertIn("?ServerAdminPassword=local-generated-password?", args[0])
        self.assertNotIn("-log", args)
        self.assertNotIn("protected", " ".join(args))

    def test_existing_unowned_save_directory_is_never_claimed(self):
        self.world.directory.mkdir(parents=True)
        original = self.world.directory / "TheIsland.ark"
        original.write_bytes(b"untouched")
        with self.assertRaises(PrepareError):
            own_world_directory(self.world, allow_create=True)
        self.assertEqual(original.read_bytes(), b"untouched")

    def test_save_evidence_tracks_profiles_tribes_and_the_expected_world(self):
        own_world_directory(self.world, allow_create=True)
        for name in ("TheIsland.ark", "TheIsland-backup.ark", "123.arkprofile", "456.arktribe", "unrelated.ini"):
            (self.world.directory / name).write_bytes(b"data")
        self.assertEqual({name for name, *_ in save_stamp(self.world)}, {"TheIsland.ark", "123.arkprofile", "456.arktribe"})

    def test_process_exists_before_readiness_and_wrong_map_never_qualifies(self):
        with (patch.object(self.host, "_process", return_value=Mock()),
              patch.object(self.host, "_safe_firewall", return_value=True),
              patch.object(self.host, "_command", return_value=3),
              patch("sharever_connect.ark_hosting.hide_server_console"),
              patch("sharever_connect.ark_hosting.sockets_owned", return_value=True),
              patch("sharever_connect.ark_hosting.time.time", return_value=50),
              patch("sharever_connect.ark_hosting.query_game",
                    side_effect=(GameQuery(self.run.session, "Extinction", 3),
                                 GameQuery(self.run.session, "TheIsland", 3)))):
            self.host.observe()
            self.assertEqual(self.host.evidence.phase, Phase.RUNNING)
            self.assertTrue(self.host.evidence.process_running)
            self.assertIsNone(self.host.evidence.players)
            self.host.observe()
            self.assertEqual(self.host.evidence.phase, Phase.PLAYING)
            self.assertEqual(self.host.evidence.players, 3)

    def test_save_controls_starting_up_is_a_calm_wait_then_a_clear_problem(self):
        """The laptop's "Your world is up, but its save controls aren't answering": RCON opens after the server list."""
        from sharever_connect import ark_hosting

        clock = [1000.0]
        with (patch.object(self.host, "_process", return_value=Mock()),
              patch.object(self.host, "_safe_firewall", return_value=True),
              patch.object(self.host, "_command", side_effect=OSError("refused")),
              patch("sharever_connect.ark_hosting.hide_server_console"),
              patch("sharever_connect.ark_hosting.sockets_owned", return_value=True),
              patch("sharever_connect.ark_hosting.time.time", return_value=50),
              patch("sharever_connect.ark_hosting.time.monotonic", side_effect=lambda: clock[0]),
              patch("sharever_connect.ark_hosting.query_game", return_value=GameQuery(self.run.session, "TheIsland", 0))):
            self.host.observe()
            self.assertEqual(self.host.evidence.phase, Phase.RUNNING)
            self.assertEqual(self.host.evidence.message, ark_hosting.RCON_WAIT)
            clock[0] += ark_hosting.RCON_GRACE_S + 1
            self.host.observe()
            self.assertEqual(self.host.evidence.phase, Phase.ATTENTION)
            self.assertEqual(self.host.evidence.message, ark_hosting.RCON_STUCK)
        with (patch.object(self.host, "_process", return_value=Mock()),
              patch.object(self.host, "_safe_firewall", return_value=True),
              patch.object(self.host, "_command", return_value=0),
              patch("sharever_connect.ark_hosting.hide_server_console"),
              patch("sharever_connect.ark_hosting.sockets_owned", return_value=True),
              patch("sharever_connect.ark_hosting.time.time", return_value=50),
              patch("sharever_connect.ark_hosting.query_game", return_value=GameQuery(self.run.session, "TheIsland", 0))):
            self.host.observe()
        self.assertEqual(self.host.evidence.phase, Phase.READY)
        self.assertIsNone(self.host._rcon_wait)

    def test_join_preflight_refuses_changed_host_and_unverified_firewall(self):
        target = JoinTarget(self.world.key, self.run.session, self.world.map, self.run.ports.game, self.run.ports.query)
        self.assertIs(self.host.check_join_target(target), JoinStage.SERVER_NOT_READY)
        self.host._emit(Phase.READY, True, query=GameQuery(self.run.session, self.world.map, 0))
        with patch.object(self.host, "_safe_firewall", return_value=False):
            self.assertIs(self.host.check_join_target(target), JoinStage.FIREWALL_UNVERIFIED)
        self.host.run = None
        self.assertIs(self.host.check_join_target(target), JoinStage.WORLD_CHANGED)

    def test_ordinary_stop_requests_no_exit_when_save_fails(self):
        with (patch.object(self.host, "_save", side_effect=PrepareError("disk unavailable")),
              patch.object(self.host, "_exit") as exit_world):
            with self.assertRaisesRegex(PrepareError, "disk"):
                self.host.save(stop=True)
        exit_world.assert_not_called()
        self.assertEqual(self.host.run, self.run)

    def test_save_requires_changed_stable_map_before_exit(self):
        world_before = ("TheIsland.ark", 100, 1, 10)
        world_after = ("TheIsland.ark", 101, 2, 11)
        with (patch("sharever_connect.ark_hosting.save_stamp",
                    side_effect=[(world_before,), (world_after,), (world_after,)]),
              patch("sharever_connect.ark_hosting.check_disk"),
              patch("sharever_connect.ark_hosting.time.monotonic", side_effect=[0, 0, 1, 1, 4, 5, 5]),   # sent, answered, then the wait
              patch("sharever_connect.ark_hosting.time.sleep"),
              patch.object(self.host, "_process", return_value=Mock()),
              patch.object(self.host, "_command") as command,
              patch.object(self.host, "_exit") as exit_world):
            self.host.save(stop=True)
        command.assert_called_once_with(self.run, self.world, LocalOperation.SAVE)
        self.assertIsNotNone(exit_world.call_args.args[0].saved_at)
        self.assertEqual(exit_world.call_args.args[2], (world_after,))
        self.assertTrue(self.host.worlds[self.world.key].has_verified_save)

    def test_missing_verified_map_cannot_launch_a_fresh_world_in_its_place(self):
        guarded = World(self.world.key, self.world.map, self.world.title, self.world.install, True)
        self.host.worlds[guarded.key] = guarded
        own_world_directory(guarded, allow_create=True)
        with (patch("sharever_connect.ark_hosting.firewall.ensure_rules"),
              patch("sharever_connect.ark_hosting.take_ports") as ports):
            with self.assertRaisesRegex(PrepareError, "last save is missing"):
                self.host._launch(guarded, guarded.executable)
        ports.assert_not_called()

    def test_restore_unmatched_process_reports_crash_and_preserves_world(self):
        restored = ArkHosting(self.host.path, self.observed.append)
        with patch.object(restored, "_process", return_value=None):
            restored.restore()
        self.assertEqual(restored.evidence.phase, Phase.CRASHED)
        self.assertIsNone(restored.run)
        self.assertIn(self.world.key, restored.worlds)

    def closed(self, *, ready, free=(), mods=(), copies=0):
        """ARK is gone on its own, after ``free`` GB of memory were free while it loaded."""
        from sharever_connect import ark_hosting

        self.host.worlds[self.world.key] = self.world
        self.host._write(run=replace(self.run, ready=ready, mods=mods, started=2.0 + len(self.observed)))
        for gib in free:
            with patch.object(ark_hosting, "memory_gib", return_value=(16.0, gib)):
                self.host._log_memory(self.host.run)
        kept = [SimpleNamespace(held=False)] * copies
        with patch.object(self.host, "_process", return_value=None), \
                patch.object(ark_hosting.world_saves, "snapshots", return_value=kept):
            self.host.observe()
        self.assertIs(self.host.evidence.phase, Phase.CRASHED)
        return self.host.evidence.message

    def test_ark_closing_while_it_loads_says_what_to_try(self):
        from sharever_connect.ark_hosting import LOAD_CLOSED, passing_note

        said = self.closed(ready=False, free=(7.0, 0.8, 9.0), mods=("731604991",), copies=2)
        self.assertTrue(said.startswith(LOAD_CLOSED))
        for words in ("only 0.8 GB of memory free", "start it again", "the mod you added last", "earlier save"):
            self.assertIn(words, said)
        self.assertLessEqual(len(said), 300, "Sharever cuts it there")
        self.assertTrue(passing_note(said))

        said = self.closed(ready=False, free=(8.0,), copies=1)
        self.assertTrue(said.startswith(LOAD_CLOSED + ": close other programs, then start it again."))
        for words in ("GB", "mod ", "earlier save"):
            self.assertNotIn(words, said, "only what is known and possible")

    def test_ark_closing_after_the_world_was_up_isnt_called_a_failed_load(self):
        for ready in (True, None):
            self.assertEqual(self.closed(ready=ready), "ARK closed unexpectedly. Your saves are safe.")

    def test_failed_startup_remains_owned_with_no_readiness(self):
        with (patch.object(self.host, "_process", return_value=Mock()),
              patch.object(self.host, "_safe_firewall", return_value=True),
              patch.object(self.host, "_query", return_value=None),
              patch("sharever_connect.ark_hosting.hide_server_console"),
              patch("sharever_connect.ark_hosting.time.time", return_value=500),
              # The first-start estimate depends on this PC's hardware (GitHub's runner expects a slower
              # start): pin it, so 500 s is past "longer than usual" everywhere.
              patch.object(self.host, "_expected_start", return_value=SimpleNamespace(high=100))):
            self.host.observe()
        # 0.4.9: a slow load is a start under way (no red "Needs attention"), with the slow-load note.
        from sharever_connect.ark_hosting import SLOW_LOAD
        self.assertEqual(self.host.evidence.phase, Phase.RUNNING)
        self.assertTrue(self.host.evidence.message.startswith(SLOW_LOAD))
        self.assertTrue(self.host.evidence.process_running)
        self.assertIsNone(self.host.evidence.local_port)


class SessionNameTests(unittest.TestCase):
    KEY = "a" * 32

    def test_title_becomes_a_plain_ark_safe_name(self):
        for title, expected in (("The Island", "The Island"), ("Árpád világa", "Arpad vilaga"),
                                ("Crew?Port=1", "Crew Port=1"), ('  "Quoted"\\  \n', "Quoted"),
                                ("x" * 80, "x" * 63), ("龍の島", "Sharever-aaaaaaaaaaaa"), ("", "Sharever-aaaaaaaaaaaa")):
            with self.subTest(title=title):
                self.assertEqual(session_name(title, self.KEY), expected)
                self.assertTrue(valid_session_name(session_name(title, self.KEY)))

    def test_world_record_keeps_only_valid_names(self):
        record = dict(key=self.KEY, map="TheIsland", title="The Island", install=str(Path.cwd()))
        self.assertIsNone(World.read(record).session_name)
        self.assertEqual(World.read(record | {"session_name": "The Island"}).session_name, "The Island")
        for bad in ("a?b", "", " padded", "x" * 64, 'say "hi"'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                World.read(record | {"session_name": bad})

    def test_run_uses_the_world_name_every_start_and_old_records_still_read(self):
        world = World(self.KEY, "TheIsland", "The Island", str(Path.cwd()), session_name="The Island")
        for nonce in ("b" * 32, "c" * 32):
            run = Run(world.key, nonce, Ports(7777, 27015, 32330), 1.0, "protected", session_name=world.session_name)
            self.assertEqual(run.session, "The Island")
            self.assertIn("?SessionName=The Island?", run.arguments(world, "pw")[0])
        legacy = Run(world.key, "b" * 32, Ports(7777, 27015, 32330), 1.0, "protected")
        self.assertEqual(legacy.session, "Sharever-bbbbbbbbbbbb")
        with self.assertRaises(ValueError):
            Run.read({"world": world.key, "nonce": "b" * 32, "ports": {"game": 7777, "query": 27015, "rcon": 32330},
                      "started": 1.0, "protected_key": "protected", "session_name": "bad?name"})


if __name__ == "__main__":
    unittest.main()
