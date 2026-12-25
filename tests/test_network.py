"""Sharever Network wiring in Connect: NetworkLink and HostingJobs, with a fake supervisor."""

import os
import threading
import time
import unittest
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect.ark_hosting import Evidence, Phase
from sharever_connect.ark_join import ClientState, JoinStage, JoinTarget
from sharever_connect.network_link import (OFF, PROBLEMS, UNSTABLE_HOLD, NetworkLink, NetworkMember, NetworkStatus,
                                           WorldNetwork, guest_port_map, steady_warnings, summarize)

WORLD_KEY = "a" * 32
WORLD_ID = str(uuid.UUID(hex=WORLD_KEY))
FRIEND = "0b5c6c5e-9a43-4d62-9e9b-1d1f0c2a7e11"


class FakeSupervisor:
    def __init__(self, on_change):
        self.on_change = on_change
        self.calls = []
        self.state = "stopped"
        self.desired = {}           # world -> role, oldest first (like NetworkSupervisor 0.3)
        self.raw = {}
        self.fail_start = False
        self.purposes = []          # (world, why) of every start

    def start(self, world_id, role, ports=(), port_map=None, purpose=None):
        if self.fail_start:
            raise RuntimeError("netd missing")
        self.purposes.append((world_id, purpose))
        self.calls.append(("start", world_id, role, list(ports), port_map))
        self.desired.pop(world_id, None)
        self.desired[world_id] = role
        self.state = "running"

    def stop(self, world_id=None, wait=True, timeout=8.0):
        self.calls.append(("stop", world_id, wait))
        if world_id is None:
            self.desired.clear()
        else:
            self.desired.pop(world_id, None)
        if not self.desired:
            self.state = "stopped"
        return True

    def close(self):
        self.calls.append(("close",))
        self.desired.clear()
        self.state = "stopped"

    def status(self):
        worlds = [{"worldId": world, "role": role, "backendError": None} for world, role in self.desired.items()]
        raw = {"members": [], "sessions": [{"worldId": world} for world in self.desired]} | self.raw
        return raw | {"supervisor": {"state": self.state, "worlds": worlds,
                                     "worldId": worlds[-1]["worldId"] if worlds else None,
                                     "role": worlds[-1]["role"] if worlds else None, "error": None,
                                     "backendError": None, "restarts": 0, "pid": 1}}


class FakeRule:
    def __init__(self, state="needs_permission", allow=True):
        self.current, self.answer, self.asked = state, allow, 0
        self.answered = threading.Event()

    def state(self):
        return self.current

    def allow(self):
        self.asked += 1
        if self.answer:
            self.current = "ok"
        self.answered.set()
        return self.answer


class Factory:
    def __init__(self):
        self.supervisor = None
        self.fail = False

    def __call__(self, on_change):
        if self.fail:
            raise OSError("no sharever_network")
        self.supervisor = FakeSupervisor(on_change)
        return self.supervisor


def settle(link, published):
    """Wait until the link's status reader has published at least once more."""
    before = len(published)
    link.refresh()
    deadline = time.monotonic() + 5
    while len(published) <= before and time.monotonic() < deadline:
        time.sleep(0.01)
    return published[-1]


class PortMapTests(unittest.TestCase):
    def test_no_map_when_nothing_collides(self):
        self.assertIsNone(guest_port_map((7777, 7778, 27015), set()))
        self.assertIsNone(guest_port_map((7777, 7778, 27015), {7790, 7791, 27017}))

    def test_moves_game_ports_and_keeps_query_in_steam_lan_range(self):
        self.assertEqual(guest_port_map((7777, 7778, 27015), {7777, 7778, 27015}), "17777=7777,17778=7778,27016=27015")
        self.assertEqual(guest_port_map((7777, 7778, 27016), {7777, 7778, 27015}), "17777=7777,17778=7778,27016=27016")
        busy = {7777, 7778} | set(range(27015, 27021))
        self.assertEqual(guest_port_map((7777, 7778, 27015), busy), "17777=7777,17778=7778,37015=27015")
        self.assertEqual(guest_port_map((60000, 60001, 27015), {60000}), "50000=60000,50001=60001,27015=27015")


class SummaryTests(unittest.TestCase):
    def test_members_path_quality_and_traffic(self):
        status = summarize({
            "members": [
                {"name": "Bea", "state": "connected", "path": "relay",
                 "quality": {"pingMs": 120, "lossPct": 2, "rating": "ok", "warnings": ["relay"]}},
                {"name": "Cy", "state": "searching", "path": "carrier-pigeon", "quality": {"pingMs": -4}},
                "junk",
            ],
            "session": {"worldId": FRIEND, "role": "guest", "gameTraffic": "on", "activeGameSessions": 1},
            "supervisor": {"state": "running", "worldId": FRIEND, "role": "guest", "restarts": 2},
        })
        self.assertEqual(status.state, "running")
        visit = status.guest
        self.assertEqual((visit.role, visit.world), ("guest", FRIEND))
        self.assertIsNone(status.host)
        self.assertEqual(len(status.members), 2)
        bea, cy = status.members
        self.assertEqual((bea.path, bea.ping_ms, bea.loss_percent, bea.rating, bea.warnings),
                         ("relay", 120, 2, "ok", ("relay",)))
        self.assertEqual((cy.path, cy.ping_ms, cy.rating), (None, None, "unknown"))
        self.assertEqual((visit.game_traffic, visit.active_game_sessions, visit.members_connected), ("on", 1, 1))
        self.assertEqual((status.problem, status.restarts, status.firewall), ("", 2, "unknown"))

    def test_hosting_and_visiting_are_read_per_world(self):
        status = summarize({
            "members": [
                {"name": "Bea", "state": "connected", "path": "direct", "worlds": [FRIEND]},
                {"name": "Dan", "state": "searching", "worlds": [WORLD_ID]},
                {"name": "Eve", "state": "connected", "worlds": [WORLD_ID, FRIEND]},
            ],
            "sessions": [{"worldId": WORLD_ID, "role": "host", "gameTraffic": "waiting_for_host"},
                         {"worldId": FRIEND, "role": "guest", "gameTraffic": "on", "activeGameSessions": 2}],
            "session": {"worldId": FRIEND, "role": "guest", "gameTraffic": "on", "activeGameSessions": 2},
            "supervisor": {"state": "running", "worldId": FRIEND, "role": "guest",
                           "worlds": [{"worldId": WORLD_ID, "role": "host", "backendError": "rate_limited"},
                                      {"worldId": FRIEND, "role": "guest", "backendError": None}]},
        })
        own, visit = status.worlds
        self.assertEqual((own.world, own.role), (WORLD_ID, "host"))
        self.assertIs(status.host, own)
        self.assertIs(status.guest, visit)
        self.assertIs(status.world(FRIEND), visit)
        self.assertEqual([member.name for member in own.members], ["Dan", "Eve"])
        self.assertEqual([member.name for member in visit.members], ["Bea", "Eve"])
        self.assertEqual((own.game_traffic, own.members_connected, own.problem),
                         ("waiting_for_host", 1, PROBLEMS["rate_limited"]))
        self.assertEqual((visit.game_traffic, visit.active_game_sessions, visit.members_connected, visit.problem),
                         ("on", 2, 2, ""))
        self.assertEqual(status.problem, PROBLEMS["rate_limited"])
        self.assertEqual(len(status.members), 3)

    def test_host_marks_in_own_and_visited_worlds(self):
        status = summarize({
            "members": [
                {"name": "Bea", "role": "host", "worlds": [FRIEND]},                 # hosts the visited world
                {"name": "Eve", "role": "host", "worlds": [WORLD_ID, FRIEND]},       # ambiguous: one role, two worlds
                {"name": "Ann", "role": "host", "worlds": [WORLD_ID]},               # hosts this PC's world (handover)
                {"name": "Dan", "role": "guest", "worlds": [WORLD_ID]},
                {"name": "Kim", "role": "guest", "worlds": [WORLD_ID, FRIEND],
                 "roles": {WORLD_ID: "host", FRIEND: "guest"}},                     # per-world roles decide
            ],
            "supervisor": {"state": "running",
                           "worlds": [{"worldId": WORLD_ID, "role": "host"}, {"worldId": FRIEND, "role": "guest"}]},
        })
        hosts = {world.world: [member.name for member in world.members if member.is_host] for world in status.worlds}
        self.assertEqual(hosts, {WORLD_ID: ["Ann", "Kim"], FRIEND: ["Bea", "Eve"]})
        self.assertEqual(status.guest.host_name, "Bea")

    def test_waiting_answers_are_quiet(self):
        """An announce sharever.app hasn't seen yet is no problem; a friend's world that isn't running yet keeps
        its words for the Join card (notify keeps it out of notices)."""
        def world(role, code):
            return summarize({"supervisor": {"state": "running", "worlds": [
                {"worldId": FRIEND, "role": role, "backendError": code}]}}).worlds[0]
        self.assertEqual(world("guest", "not_announced").problem, "")
        self.assertEqual(world("guest", "not_announced").backend_error, "not_announced")
        self.assertEqual(world("guest", "not_running").problem, PROBLEMS["not_running"])
        self.assertEqual(world("host", "not_announced").problem, "")
        self.assertEqual(world("host", "not_running").problem, PROBLEMS["not_running"])
        self.assertEqual(world("guest", "forbidden").problem, PROBLEMS["forbidden"])   # today's site still says so

    def test_problems_are_short_and_never_raw(self):
        cases = (
            ({"state": "error", "error": r"cannot start sharever-netd (C:\x\netd.exe): WinError 2"}, PROBLEMS["start"]),
            ({"state": "restarting", "error": "netd stopped (exit 3)"}, PROBLEMS["restarting"]),
            ({"state": "running", "backendError": "unauthorized"}, PROBLEMS["unauthorized"]),
            ({"state": "running", "backendError": "network"}, PROBLEMS["offline"]),
            ({"state": "running", "backendError": "rate_limited"}, PROBLEMS["rate_limited"]),
            ({"state": "running", "backendError": "backend: KeyError"}, PROBLEMS["backend"]),
            ({"state": "running", "error": "netd: HTTP 500"}, PROBLEMS["netd"]),
            ({"state": "stopped", "error": "anything"}, ""),
        )
        for supervisor, problem in cases:
            with self.subTest(supervisor=supervisor):
                self.assertEqual(summarize({"supervisor": supervisor}).problem, problem)
        port = summarize({"session": {"gameTraffic": "error"},
                          "supervisor": {"state": "running", "worldId": WORLD_ID, "role": "host"}})
        self.assertEqual(port.problem, PROBLEMS["port"])
        self.assertEqual(summarize(None), OFF)


class UnstableHoldTests(unittest.TestCase):
    """One slow ping makes netd call a link unstable for a minute; Connect waits until it lasts longer."""

    def status(self, *members):
        return NetworkStatus(state="running", worlds=(WorldNetwork(world="w1", role="host", members=members),),
                             members=members)

    def member(self, name, *warnings, device="dev-1"):
        return NetworkMember(name=name, state="connected", path="direct", ping_ms=18, loss_percent=0,
                             rating="ok" if "unstable" in warnings else "good", warnings=warnings,
                             device_id=device, jitter_ms=95 if "unstable" in warnings else 3)

    def test_a_short_spike_is_not_shown(self):
        since = {}
        status, since = steady_warnings(self.status(self.member("Ann", "unstable")), since, 100.0)
        shown = status.worlds[0].members[0]
        self.assertEqual((), shown.warnings)
        self.assertEqual("good", shown.rating)
        self.assertEqual((), status.members[0].warnings)
        status, since = steady_warnings(self.status(self.member("Ann", "unstable")), since,
                                        100.0 + UNSTABLE_HOLD - 1)
        self.assertEqual((), status.worlds[0].members[0].warnings)

    def test_a_lasting_problem_is_shown(self):
        since = {}
        for now in (100.0, 130.0, 160.0, 100.0 + UNSTABLE_HOLD):
            status, since = steady_warnings(self.status(self.member("Ann", "relay", "unstable")), since, now)
        shown = status.worlds[0].members[0]
        self.assertEqual(("relay", "unstable"), shown.warnings)
        self.assertEqual("ok", shown.rating)

    def test_the_clock_restarts_when_the_link_settles(self):
        since = {}
        _, since = steady_warnings(self.status(self.member("Ann", "unstable")), since, 0.0)
        _, since = steady_warnings(self.status(self.member("Ann")), since, 50.0)
        self.assertEqual({}, since)
        status, since = steady_warnings(self.status(self.member("Ann", "unstable")), since, 80.0)
        self.assertEqual((), status.worlds[0].members[0].warnings)

    def test_members_are_tracked_apart(self):
        since = {"dev-2": 0.0}
        status, _ = steady_warnings(self.status(self.member("Ann", "unstable"),
                                                self.member("Bob", "unstable", device="dev-2")), since, 100.0)
        self.assertEqual(((), ("unstable",)), tuple(m.warnings for m in status.worlds[0].members))

    def test_the_warning_names_the_numbers(self):
        from sharever_connect.views.network import warnings_text
        text = warnings_text(self.member("Ann", "unstable"))
        self.assertIn("ping 18 ms", text)
        self.assertIn("95 ms", text)

    def test_jitter_is_read_from_netd(self):
        from sharever_connect.network_link import _member
        member = _member({"name": "Ann", "state": "connected", "quality": {"pingMs": 18, "jitterMs": 95}})
        self.assertEqual(95, member.jitter_ms)


class NetworkLinkTests(unittest.TestCase):
    def setUp(self):
        self.factory = Factory()
        self.published = []
        self.link = NetworkLink(self.factory, self.published.append)
        self.addCleanup(self.link.close)

    def test_nothing_starts_until_a_session_is_wanted(self):
        self.link.stop_host()
        self.link.leave()
        self.assertIsNone(self.factory.supervisor)

    def test_host_shares_game_and_query_ports_only_once(self):
        self.link.host(WORLD_ID, 7777, 27015)
        self.link.host(WORLD_ID, 7777, 27015)
        self.assertEqual(self.factory.supervisor.calls, [("start", WORLD_ID, "host", [7777, 7778, 27015], None)])
        status = settle(self.link, self.published)
        self.assertEqual((status.state, status.host.world), ("running", WORLD_ID))
        self.link.stop_host()
        self.assertEqual(self.factory.supervisor.calls[-1], ("stop", None, False))  # no world left: netd stops
        self.assertEqual(self.published[-1], OFF)

    def test_a_copy_session_joins_a_crew_world_only_while_a_save_comes(self):
        self.link.host(WORLD_ID, 7777, 27015)
        self.assertTrue(self.link.copy_world(FRIEND))
        self.assertEqual(self.factory.supervisor.calls[-1], ("start", FRIEND, "guest", [], None))
        # Several crews' copies at once (0.4.8: a stopped world's offer held the only slot for hours).
        self.assertTrue(self.link.copy_world("another"))
        self.assertEqual(self.factory.supervisor.calls[-1], ("start", "another", "guest", [], None))
        self.assertTrue(self.link.copy_world("third"))
        self.assertFalse(self.link.copy_world("fourth"))           # host + 3 copies: Sharever Network's limit
        self.assertFalse(self.link.visiting())
        self.link.end_copy("third")
        self.link.end_copy("another")
        self.link.end_copy(FRIEND)
        self.assertEqual(self.factory.supervisor.calls[-1], ("stop", FRIEND, False))
        self.link.join(FRIEND, (7777, 7778, 27015), "17777=7777,17778=7778,27016=27015")
        self.assertFalse(self.link.copy_world(WORLD_ID))           # never next to a visit
        self.assertTrue(self.link.visiting())
        calls = len(self.factory.supervisor.calls)
        self.assertTrue(self.link.copy_world(FRIEND))              # the visit itself carries the copy
        self.link.end_copy(FRIEND)
        self.assertEqual(len(self.factory.supervisor.calls), calls)  # ... and ending it leaves the visit alone
        self.assertTrue(self.link.guest)

    def test_only_a_visit_is_told_as_play(self):
        """24 Dec, the owner: a friend whose PC only fetched a save was shown as playing."""
        ports, moved = (7777, 7778, 27015), "17777=7777,17778=7778,27016=27015"
        self.link.host(WORLD_ID, 7777, 27015)
        self.link.copy_world(FRIEND)
        self.link.join(FRIEND, ports, moved)   # Join while its save is still coming
        self.link.leave()                      # back to only the copy
        self.assertEqual(self.factory.supervisor.purposes,
                         [(WORLD_ID, None), (FRIEND, "sync"), (FRIEND, "play"), (FRIEND, "sync")])

    def test_host_and_visit_run_together(self):
        self.link.host(WORLD_ID, 7777, 27015)
        self.link.join(FRIEND, (7777, 7778, 27015), "17777=7777,17778=7778,27016=27015")
        supervisor = self.factory.supervisor
        self.assertEqual(supervisor.calls, [
            ("start", WORLD_ID, "host", [7777, 7778, 27015], None),
            ("start", FRIEND, "guest", [], "17777=7777,17778=7778,27016=27015")])  # the host keeps running
        self.assertTrue(self.link.guest)
        status = settle(self.link, self.published)
        self.assertEqual([(world.world, world.role) for world in status.worlds],
                         [(WORLD_ID, "host"), (FRIEND, "guest")])

    def test_leaving_the_visit_keeps_the_own_world(self):
        self.link.host(WORLD_ID, 7777, 27015)
        self.link.join(FRIEND, (7777, 7778, 27015), "17777=7777,17778=7778,27016=27015")
        supervisor = self.factory.supervisor
        self.link.leave()
        self.assertEqual(supervisor.calls[-1], ("stop", FRIEND, False))  # that world only
        self.assertEqual(list(supervisor.desired), [WORLD_ID])
        status = settle(self.link, self.published)
        self.assertEqual([(world.world, world.role) for world in status.worlds], [(WORLD_ID, "host")])
        self.assertIsNone(status.guest)
        self.link.stop_host()
        self.assertEqual(supervisor.calls[-1], ("stop", None, False))

    def test_stopping_the_own_world_keeps_the_visit(self):
        self.link.host(WORLD_ID, 7777, 27015)
        self.link.join(FRIEND, (7777, 7778, 27015), "17777=7777,17778=7778,27016=27015")
        supervisor = self.factory.supervisor
        self.link.stop_host()
        self.assertEqual(supervisor.calls[-1], ("stop", WORLD_ID, False))
        self.assertEqual(list(supervisor.desired), [FRIEND])
        self.assertEqual(settle(self.link, self.published).guest.world, FRIEND)
        self.link.leave()
        self.assertEqual(supervisor.calls[-1], ("stop", None, False))
        self.assertEqual(self.published[-1], OFF)

    def test_failures_never_raise_and_show_a_problem(self):
        self.factory.fail = True
        self.link.host(WORLD_ID, 7777, 27015)  # no exception
        self.assertEqual((self.published[-1].state, self.published[-1].problem), ("error", PROBLEMS["start"]))
        self.factory.fail = False
        self.link.stop_host()
        self.assertEqual(self.published[-1], OFF)
        self.link.host(WORLD_ID, 7777, 27015)
        self.assertEqual(settle(self.link, self.published).state, "running")
        self.factory.supervisor.fail_start = True
        self.link.join(FRIEND, (7777, 7778, 27015))
        self.assertEqual(self.published[-1].problem, PROBLEMS["start"])
        self.factory.supervisor.fail_start = False
        self.link.leave()  # retried: the own world is pushed again, the visit is gone
        self.assertEqual(self.factory.supervisor.calls[-1], ("start", WORLD_ID, "host", [7777, 7778, 27015], None))
        self.assertEqual(settle(self.link, self.published).state, "running")

    def test_close_stops_netd(self):
        self.link.host(WORLD_ID, 7777, 27015)
        supervisor = self.factory.supervisor
        self.link.close()
        self.assertEqual(supervisor.calls[-1], ("close",))
        self.link.host(WORLD_ID, 7777, 27015)
        self.assertEqual(supervisor.calls[-1], ("close",))  # nothing restarts after exit


class FirewallRuleTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.exe = folder / "network" / "sharever-netd.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"MZ")

    def test_rule_script_is_inbound_udp_for_netd_only(self):
        from sharever_connect.network_firewall import RULE, apply_script

        script = apply_script(r"C:\Users\O'Neil\AppData\Local\Sharever Connect\network\sharever-netd.exe")
        self.assertEqual(RULE, "Sharever Network")
        self.assertIn("$RULE = 'Sharever Network'", script)
        self.assertIn(r"$EXE = 'C:\Users\O''Neil\AppData", script)  # quoted for PowerShell
        self.assertIn("-Direction Inbound -Action Allow -Profile Any -Program $EXE", script)
        self.assertIn("-Protocol UDP", script)
        self.assertNotIn("TCP", script)
        self.assertNotIn("Outbound", script)
        self.assertNotIn("-LocalPort", script)  # any local port: netd moves between 51888 and 51897

    @unittest.skipUnless(os.name == "nt", "Windows Firewall")
    def test_prompts_only_when_the_rule_is_missing(self):
        from sharever_connect.network_firewall import ensure_rule

        prompts = []

        def elevate(program, args):
            prompts.append(args)
            return 0

        self.assertTrue(ensure_rule(str(self.exe), check=lambda exe: 0, elevate=elevate))
        self.assertEqual(prompts, [])  # already in place: no Windows prompt
        answers = iter((2, 0))
        self.assertTrue(ensure_rule(str(self.exe), check=lambda exe: next(answers), elevate=elevate))
        self.assertEqual(len(prompts), 1)
        self.assertIn("-EncodedCommand", prompts[0])
        self.assertFalse(ensure_rule(str(self.exe), check=lambda exe: 2, elevate=lambda *_: 1223))  # declined
        self.assertFalse(ensure_rule(str(self.exe), check=lambda exe: 3, elevate=elevate))  # firewall off

        def broken(exe):
            raise OSError("no powershell")

        self.assertFalse(ensure_rule(str(self.exe), check=broken, elevate=elevate))
        self.assertFalse(ensure_rule(str(self.exe.parent / "missing.exe"), check=lambda exe: 2, elevate=elevate))
        self.assertEqual(len(prompts), 1)

    def link(self, rule):
        factory, published = Factory(), []
        link = NetworkLink(factory, published.append, rule)
        self.addCleanup(link.close)
        return factory, published, link

    def wait(self, link, published, firewall):
        deadline = time.monotonic() + 5
        while link.status.firewall != firewall and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(link.status.firewall, firewall)
        return settle(link, published)

    def test_state_is_checked_without_a_prompt(self):
        rule = FakeRule("ok")
        factory, published, link = self.link(rule)
        link.host(WORLD_ID, 7777, 27015)
        status = self.wait(link, published, "ok")
        self.assertEqual(status.problem, "")
        self.assertEqual(rule.asked, 0)
        self.assertFalse(link.allow_firewall())  # nothing to ask
        self.assertEqual(rule.asked, 0)

    def test_missing_rule_waits_for_the_ui_and_the_network_runs_meanwhile(self):
        rule = FakeRule("needs_permission")
        factory, published, link = self.link(rule)
        link.host(WORLD_ID, 7777, 27015)
        link.stop_host()
        link.host(WORLD_ID, 7777, 27015)
        link.join(FRIEND, (7777, 7778, 27015))
        status = self.wait(link, published, "needs_permission")
        self.assertEqual(rule.asked, 0)  # never prompts on its own
        self.assertEqual(status.state, "running")
        self.assertEqual(status.problem, "")
        self.assertTrue(link.allow_firewall())
        rule.answered.wait(5)
        self.assertEqual(self.wait(link, published, "ok").problem, "")
        self.assertEqual(rule.asked, 1)

    def test_declined_runs_relay_only_and_can_ask_again(self):
        rule = FakeRule("needs_permission", allow=False)
        factory, published, link = self.link(rule)
        link.host(WORLD_ID, 7777, 27015)
        self.wait(link, published, "needs_permission")
        self.assertTrue(link.allow_firewall())
        status = self.wait(link, published, "declined")
        self.assertEqual(status.state, "running")  # the network runs anyway, through the relay
        self.assertEqual(status.problem, PROBLEMS["firewall"])
        self.assertEqual(factory.supervisor.calls[-1][0], "start")
        factory.supervisor.raw = {"sessions": [{"worldId": WORLD_ID, "gameTraffic": "error"}]}
        self.assertEqual(settle(link, published).problem, PROBLEMS["port"])  # a real problem wins
        rule.answer = True
        rule.answered.clear()
        self.assertTrue(link.allow_firewall())  # retry after a decline
        rule.answered.wait(5)
        self.wait(link, published, "ok")
        self.assertEqual(rule.asked, 2)

    def test_firewall_state_survives_the_network_stopping(self):
        rule = FakeRule("needs_permission", allow=False)
        factory, published, link = self.link(rule)
        link.host(WORLD_ID, 7777, 27015)
        self.wait(link, published, "needs_permission")
        link.allow_firewall()
        self.wait(link, published, "declined")
        link.stop_host()
        self.assertEqual((published[-1].state, published[-1].firewall, published[-1].problem), ("off", "declined", ""))

    def test_rule_state_never_prompts(self):
        from sharever_connect.network_firewall import FirewallRule

        prompts = []
        for code, state in ((0, "ok"), (2, "needs_permission"), (3, "ok"), (1, "unknown")):
            with self.subTest(code=code):
                rule = FirewallRule(lambda: str(self.exe), check=lambda exe, code=code: code,
                                    elevate=lambda *args: prompts.append(args))
                self.assertEqual(rule.state(), state if os.name == "nt" else "unknown")
        self.assertEqual(prompts, [])
        self.assertEqual(FirewallRule(str(self.exe.parent / "missing.exe"), check=lambda exe: 0).state(), "unknown")

    def test_uninstall_matches_the_network_rule(self):
        from sharever_connect import uninstall

        from sharever_connect import network_firewall

        self.assertIn(uninstall.FIREWALL_NAME, network_firewall.RULE)
        self.assertIn(f"-like '*{uninstall.FIREWALL_NAME}*'", uninstall.firewall_script([], remove=True))


class HostingWiringTests(unittest.TestCase):
    def make(self, **options):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.local import Paths

        self.app = QApplication.instance() or QApplication([])
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        self.factory = Factory()
        jobs = HostingJobs(paths, SimpleNamespace(), self.app, network=self.factory, **options)
        self.quiet(jobs)
        self.addCleanup(jobs.deleteLater)
        self.addCleanup(jobs.close)
        return jobs

    @staticmethod
    def quiet(jobs):
        """No real ARK here: the engine must not report "no server running" behind the test's back."""
        jobs.engine.restore = jobs.engine.observe = lambda: None

    def process(self, jobs, condition=lambda: True):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            jobs.network.refresh()
            time.sleep(0.02)
            self.app.processEvents()
            if condition():
                return

    def live(self, phase=Phase.READY, running=True):
        target = JoinTarget(WORLD_KEY, "Island Crew", "TheIsland", 7777, 27015)
        return Evidence(phase=phase, process_running=running, world=WORLD_KEY, join_target=target,
                        local_port=7777, local_query_port=27015)

    def test_live_world_is_shared_until_it_stops(self):
        jobs = self.make()
        jobs._receive(Evidence(phase=Phase.RUNNING, process_running=True, world=WORLD_KEY))
        self.assertIsNone(self.factory.supervisor)  # not Live yet
        jobs._receive(self.live())
        jobs._receive(self.live(Phase.PLAYING))
        supervisor = self.factory.supervisor
        self.assertEqual(supervisor.calls, [("start", WORLD_ID, "host", [7777, 7778, 27015], None)])
        jobs._receive(Evidence(phase=Phase.SAVING, process_running=True, world=WORLD_KEY))
        self.assertEqual(len(supervisor.calls), 1)  # saving keeps the network
        self.process(jobs, lambda: jobs.evidence.network.state == "running")
        self.assertEqual(jobs.evidence.network.host.world, WORLD_ID)
        jobs._receive(Evidence(phase=Phase.STOPPED, process_running=False, message="World saved and stopped."))
        self.assertEqual(supervisor.calls[-1], ("stop", None, False))
        self.assertEqual(jobs.evidence.network, OFF)

    def test_crash_stops_sharing_and_netd_failure_never_blocks_hosting(self):
        jobs = self.make()
        self.factory.fail = True
        jobs._receive(self.live())
        self.assertIs(jobs.evidence.phase, Phase.READY)
        self.assertEqual(jobs.evidence.join_target.game_port, 7777)  # LAN play stays available
        self.process(jobs, lambda: jobs.evidence.network.problem)
        self.assertEqual(jobs.evidence.network.problem, PROBLEMS["start"])
        self.factory.fail = False
        jobs._receive(Evidence(phase=Phase.CRASHED, process_running=False, message="ARK closed unexpectedly."))
        jobs._receive(self.live())
        jobs._receive(Evidence(phase=Phase.CRASHED, process_running=False))
        self.assertEqual(self.factory.supervisor.calls[-1], ("stop", None, False))

    def test_app_exit_closes_the_network(self):
        jobs = self.make()
        jobs._receive(self.live())
        supervisor = self.factory.supervisor
        jobs.close()
        self.assertEqual(supervisor.calls[-1], ("close",))

    def friend(self):
        return JoinTarget(FRIEND, "Bea's Island", "TheIsland", 7777, 27015, remote=True)

    def join(self, jobs, target, client=ClientState.CLOSED, used=()):
        """``used``: the UDP ports other programs hold (never this PC's real ones)."""
        inventory = SimpleNamespace(installations=("client",))
        with patch("sharever_connect.hosting_panel.discover", return_value=inventory), \
                patch("sharever_connect.hosting_panel.check_client", return_value=None), \
                patch("sharever_connect.hosting_panel.ark_client_state", return_value=client), \
                patch("sharever_connect.network_link.ports_in_use", return_value=set(used)), \
                patch("sharever_connect.hosting_panel.preset_filter") as preset, \
                patch("sharever_connect.hosting_panel.QDesktopServices.openUrl", return_value=True) as launch:
            self.assertTrue(jobs.request_join_friend(target))
            jobs.join_preflight.result(timeout=5)
            self.process(jobs, lambda: jobs.join_stage is not JoinStage.CHECKING)
        return preset, launch

    def test_friend_world_joins_as_guest_with_lan_preset(self):
        jobs = self.make()
        target = self.friend()
        preset, launch = self.join(jobs, target)
        self.assertEqual(preset.call_count, 1)  # ARK opens on its LAN list
        self.assertEqual(launch.call_count, 1)
        self.assertIs(jobs.join_stage, JoinStage.IN_GAME)
        self.assertEqual(self.factory.supervisor.calls, [("start", FRIEND, "guest", [], None)])
        self.assertEqual(JoinStage.IN_GAME.text(target),
                         "In ARK, choose Join ARK and pick “Bea's Island [Sharever]” from the LAN list. The first "
                         "join can take a few minutes.")
        self.assertIn("Bea's Island [Sharever]", target.details)
        self.factory.supervisor.raw = {"sessions": [{"worldId": FRIEND, "gameTraffic": "on", "activeGameSessions": 1}]}
        self.process(jobs, lambda: jobs.join_stage is JoinStage.CONNECTED)
        self.assertIs(jobs.join_stage, JoinStage.CONNECTED)
        self.assertNotIn("Pro", JoinStage.CONNECTED.message)
        jobs.leave_friend()
        self.assertEqual(self.factory.supervisor.calls[-1], ("stop", None, False))

    def test_hosting_and_visiting_together(self):
        jobs = self.make()
        jobs._receive(self.live())
        self.join(jobs, self.friend(), ClientState.OPEN)
        supervisor = self.factory.supervisor
        self.assertEqual(supervisor.calls, [
            ("start", WORLD_ID, "host", [7777, 7778, 27015], None),
            ("start", FRIEND, "guest", [], "17777=7777,17778=7778,27016=27015")])  # mirror on free ports
        supervisor.raw = {"sessions": [{"worldId": WORLD_ID, "gameTraffic": "on", "activeGameSessions": 0},
                                       {"worldId": FRIEND, "gameTraffic": "on", "activeGameSessions": 1}]}
        self.process(jobs, lambda: jobs.join_stage is JoinStage.CONNECTED)
        self.assertIs(jobs.join_stage, JoinStage.CONNECTED)
        network = jobs.evidence.network
        self.assertEqual((network.host.world, network.guest.world), (WORLD_ID, FRIEND))
        jobs.leave_friend()
        self.assertEqual(supervisor.calls[-1], ("stop", FRIEND, False))  # the own world stays shared
        self.assertEqual(list(supervisor.desired), [WORLD_ID])
        jobs._receive(Evidence(phase=Phase.STOPPED, process_running=False, message="World saved and stopped."))
        self.assertEqual(supervisor.calls[-1], ("stop", None, False))

    def test_save_and_stop_while_visiting_leaves_only_the_own_world(self):
        jobs = self.make()
        jobs._receive(self.live())
        self.join(jobs, self.friend(), ClientState.OPEN)
        supervisor = self.factory.supervisor
        jobs._receive(Evidence(phase=Phase.STOPPED, process_running=False, message="World saved and stopped."))
        self.assertEqual(supervisor.calls[-1], ("stop", WORLD_ID, False))
        self.assertEqual(list(supervisor.desired), [FRIEND])
        self.assertTrue(jobs.network.guest)
        jobs.cancel_join()
        self.assertEqual(supervisor.calls[-1], ("stop", None, False))
        self.assertIs(jobs.join_stage, JoinStage.CANCELLED)

    def test_firewall_permission_is_asked_only_through_the_jobs(self):
        rule = FakeRule("needs_permission", allow=False)
        jobs = self.make(network_firewall=rule)
        jobs._receive(self.live())
        self.process(jobs, lambda: jobs.evidence.network.firewall == "needs_permission")
        self.assertEqual((jobs.evidence.network.firewall, rule.asked), ("needs_permission", 0))
        self.assertTrue(jobs.allow_network_firewall())
        self.process(jobs, lambda: jobs.evidence.network.firewall == "declined")
        self.assertEqual(jobs.evidence.network.firewall, "declined")
        self.assertEqual(jobs.evidence.network.problem, PROBLEMS["firewall"])
        self.assertEqual(jobs.evidence.network.state, "running")
        rule.answer = True
        self.assertTrue(jobs.allow_network_firewall())
        self.process(jobs, lambda: jobs.evidence.network.firewall == "ok")
        self.assertEqual((jobs.evidence.network.firewall, rule.asked), ("ok", 2))
        self.assertFalse(jobs.allow_network_firewall())

    def test_unreachable_friend_and_ark_closing_end_the_guest_session(self):
        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN)
        jobs.join_deadline = 0.0
        self.process(jobs, lambda: jobs.join_stage is JoinStage.NETWORK_UNAVAILABLE)
        self.assertIs(jobs.join_stage, JoinStage.NETWORK_UNAVAILABLE)  # nobody connected in time
        self.assertTrue(jobs.network.guest)
        self.close_ark(jobs)  # ARK was open and has closed
        self.assertFalse(jobs.network.guest)
        self.assertEqual(self.factory.supervisor.calls[-1], ("stop", None, False))

    def close_ark(self, jobs):
        """ARK is closed for good: its launcher's hand-over (a moment without ARK) never ends a visit."""
        from sharever_connect.hosting_panel import CLIENT_GONE

        jobs._client_seen(ClientState.CLOSED)
        self.assertTrue(jobs.network.guest, "the visit ended on one look")
        jobs.guest_gone_since -= CLIENT_GONE
        jobs._client_seen(ClientState.CLOSED)

    def test_ark_missing_for_one_look_keeps_the_visit(self):
        """23 Dec: one look between ARK's launcher and the game cut a playing friend's connection."""
        from sharever_connect.hosting_panel import CLIENT_GONE

        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN)
        for _ in range(3):
            jobs._client_seen(ClientState.CLOSED)
            self.assertTrue(jobs.network.guest)
            jobs.guest_gone_since -= CLIENT_GONE - 1
            jobs._client_seen(ClientState.STARTING)   # back: the wait begins anew next time
        self.close_ark(jobs)
        self.assertFalse(jobs.network.guest)

    def test_a_friends_world_is_joined_while_a_server_step_runs(self):
        """23 Dec: Join a friend stood at "Checking…" for as long as this PC downloaded its server files."""
        import threading

        from sharever_connect import hosting_panel

        jobs = self.make()
        jobs.timer.stop()
        self.process(jobs, lambda: not jobs.pending)
        done = threading.Event()
        self.addCleanup(done.set)
        self.assertTrue(jobs.submit(lambda: done.wait(30), action=True))
        self.join(jobs, self.friend())
        self.assertIs(jobs.join_stage, JoinStage.IN_GAME)
        # The step may be starting this PC's own world: its ports stay free for it.
        self.assertEqual(self.factory.supervisor.calls,
                         [("start", FRIEND, "guest", [], "17777=7777,17778=7778,27016=27015")])
        with patch.object(hosting_panel, "ark_client_state", return_value=ClientState.OPEN):
            jobs.poll()
            self.process(jobs, lambda: jobs.ark_client_open)
        self.assertTrue(jobs.ark_client_open and jobs.guest_saw_client)
        self.assertTrue(jobs.busy, "the step still runs")

    def test_looks_at_ark_never_pile_up_and_end_with_connect(self):
        import threading

        from sharever_connect import hosting_panel

        jobs = self.make()
        jobs.timer.stop()
        done, looks = threading.Event(), []
        self.addCleanup(done.set)

        def slow():
            looks.append(threading.current_thread())
            done.wait(30)
            return ClientState.CLOSED

        with patch.object(hosting_panel, "ark_client_state", slow):
            for _ in range(5):
                jobs.poll()
            self.process(jobs, lambda: looks)
            done.set()
            jobs.close()
        self.assertEqual(len(looks), 1)
        self.assertFalse(looks[0].is_alive())
        jobs.poll()   # a last tick after closing asks for nothing

    def answers(self, sessions=0, packets=0):
        """The friend's PC is connected; ``sessions`` and ``packets`` as netd counts them for the mirror."""
        self.factory.supervisor.raw = {
            "members": [{"deviceId": "d1", "state": "connected", "worlds": [FRIEND], "roles": {FRIEND: "host"}}],
            "sessions": [{"worldId": FRIEND, "gameTraffic": "on", "activeGameSessions": sessions,
                          "gamePackets": packets}]}

    def test_join_with_ark_already_open_connects_and_then_shows_the_steps(self):
        """0.5.2: a friend already in ARK pressed nothing and never found the world."""
        jobs = self.make()
        target = self.friend()
        preset, launch = self.join(jobs, target, ClientState.OPEN)
        self.assertEqual((preset.call_count, launch.call_count), (0, 0))   # ARK is left as it is
        self.assertEqual(self.factory.supervisor.calls, [("start", FRIEND, "guest", [], None)])
        self.assertIs(jobs.join_stage, JoinStage.OPEN_CONNECTING)   # no steps before ARK could find it
        self.assertTrue(jobs.joining)
        self.answers()
        self.process(jobs, lambda: jobs.join_stage is JoinStage.IN_OPEN_ARK)
        self.assertIs(jobs.join_stage, JoinStage.IN_OPEN_ARK)
        self.assertIn("Set Session Filter to LAN, press Refresh and pick “Bea's Island [Sharever]”.",
                      jobs.join_stage.text(target))
        jobs.join_deadline = 0.0   # the player takes their time: never "couldn't confirm", and the visit stays
        jobs.guest_since -= 10_000
        jobs._client_seen(ClientState.OPEN)
        self.process(jobs)
        self.assertIs(jobs.join_stage, JoinStage.IN_OPEN_ARK)
        self.assertTrue(jobs.network.guest)
        self.close_ark(jobs)
        self.assertFalse(jobs.network.guest)
        self.assertIs(jobs.join_stage, JoinStage.CANCELLED)

    def test_a_refresh_of_arks_list_isnt_playing_yet(self):
        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN)
        self.answers()
        self.process(jobs, lambda: jobs.join_stage is JoinStage.IN_OPEN_ARK)
        visit = lambda packets: WorldNetwork(FRIEND, "guest", game_traffic="on", active_game_sessions=1,  # noqa: E731
                                             members_connected=1, game_packets=packets)
        with patch("sharever_connect.hosting_panel.time.monotonic") as clock:
            clock.return_value = 1000.0
            for step, packets in enumerate((8, 20, 26, 40, 44)):   # someone presses Refresh again and again
                clock.return_value = 1000.0 + 11 * step
                jobs._follow_open_ark(visit(packets))
                self.assertIs(jobs.join_stage, JoinStage.IN_OPEN_ARK)
            for step, packets in enumerate((900, 1900), 5):        # and now they are in
                clock.return_value = 1000.0 + 11 * step
                jobs._follow_open_ark(visit(packets))
        self.assertIs(jobs.join_stage, JoinStage.CONNECTED)

    def test_an_open_ark_that_holds_the_port_moves_the_mirror_within_what_ark_searches(self):
        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN, used=(7777, 7778, 27015, 27016))
        self.assertEqual(self.factory.supervisor.calls,
                         [("start", FRIEND, "guest", [], "17777=7777,17778=7778,27017=27015")])

    def test_no_free_port_that_ark_searches_says_close_ark(self):
        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN, used=range(27015, 27021))
        self.assertIs(jobs.join_stage, JoinStage.NO_LAN_PORT)
        self.assertTrue(jobs.join_stage.message.endswith("It can’t show this world while it’s open."))
        self.assertFalse(jobs.network.guest)   # no steps that can't work, and no visit left behind
        far = JoinTarget(FRIEND, "Bea's Island", "TheIsland", 7777, 27090, remote=True)
        self.join(jobs, far, ClientState.OPEN)   # the host's own port is outside: mirrored inside
        self.assertEqual(self.factory.supervisor.calls[-1][-1], "17777=7777,17778=7778,27015=27090")

    def test_join_again_with_ark_open_keeps_the_session_and_its_ports(self):
        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN, used=(27015,))
        ports = jobs.network.guest_session[2]
        self.answers()
        self.process(jobs, lambda: jobs.join_stage is JoinStage.IN_OPEN_ARK)
        self.join(jobs, self.friend(), ClientState.OPEN, used=())
        self.assertEqual(jobs.network.guest_session[2], ports)
        self.process(jobs, lambda: jobs.join_stage is JoinStage.IN_OPEN_ARK)
        self.assertIs(jobs.join_stage, JoinStage.IN_OPEN_ARK)

    def test_another_worlds_visit_isnt_cut_under_an_open_ark(self):
        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN)
        self.answers()
        self.process(jobs, lambda: jobs.join_stage is JoinStage.IN_OPEN_ARK)
        jobs.ark_client = ClientState.OPEN
        other = JoinTarget(str(uuid.uuid4()), "Else", "TheIsland", 7777, 27015, remote=True)
        self.assertFalse(jobs.request_join_friend(other))
        self.assertEqual(jobs.network.guest_world, FRIEND)

    def test_ark_closing_during_the_join_ends_it(self):
        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN)
        self.close_ark(jobs)
        self.assertIs(jobs.join_stage, JoinStage.CANCELLED)
        self.assertFalse(jobs.network.guest)
        preset, launch = self.join(jobs, self.friend())   # Join now opens ARK as always
        self.assertEqual((preset.call_count, launch.call_count), (1, 1))
        self.assertIs(jobs.join_stage, JoinStage.IN_GAME)

    def test_guest_network_failure_is_reported(self):
        jobs = self.make()
        self.factory.fail = True
        self.join(jobs, self.friend())
        self.assertIs(jobs.join_stage, JoinStage.NETWORK_UNAVAILABLE)
        self.assertIn("Couldn’t reach your friend’s PC", jobs.join_stage.message)

    def test_handover_and_replica_fields_reach_the_evidence(self):
        from sharever_connect.handover import HandoverStatus
        from sharever_connect.replication import ReplicaState

        jobs = self.make()
        self.assertFalse(jobs.retry_handoff())  # no handover worker yet
        retried = []
        jobs.handover_retry = lambda: retried.append(1) or True
        self.assertTrue(jobs.retry_handoff())
        jobs._receive(self.live())
        status = HandoverStatus("h", WORLD_ID, "source", "sending")
        jobs.set_handovers((status,))
        jobs.set_replica(ReplicaState(WORLD_ID, 1234.0, 7, ("Bea",)))
        evidence = jobs.evidence
        self.assertEqual((evidence.handovers, evidence.replica_last_sent, evidence.replica_targets),
                         ((status,), 1234.0, ("Bea",)))
        jobs.handover_safe = lambda: True
        jobs._receive(self.live())
        self.assertFalse(jobs.evidence.safe_to_shutdown)  # a world still runs here
        jobs._receive(Evidence(phase=Phase.STOPPED, process_running=False, message="World saved and stopped."))
        self.assertTrue(jobs.evidence.safe_to_shutdown)
        self.assertIsNone(jobs.evidence.replica_last_sent)  # no running world to show it for
        self.assertEqual(jobs.evidence.handovers, (status,))

    def test_without_a_network_factory_nothing_changes(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.local import Paths

        app = QApplication.instance() or QApplication([])
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        jobs = HostingJobs(paths, SimpleNamespace(), app)
        self.addCleanup(jobs.deleteLater)
        self.addCleanup(jobs.close)
        jobs._receive(self.live())
        self.assertIsNone(jobs.evidence.network)
        self.assertFalse(jobs.request_join_friend(self.friend()))
        self.assertFalse(jobs.allow_network_firewall())


    def crew_jobs(self, items):
        calls = []

        def crew():
            calls.append(1)
            if isinstance(items, Exception):
                raise items
            return items

        jobs = self.make(crew=crew, display_name=lambda: "Alex-PC")
        return jobs, calls

    def wait_crew(self, jobs):
        deadline = time.monotonic() + 5
        while jobs.crew_fetching and time.monotonic() < deadline:
            time.sleep(0.01)
            self.app.processEvents()

    def test_crew_worlds_are_fetched_off_the_ui_thread_validated_and_throttled(self):
        good = {"worldId": FRIEND, "name": " Bea's Island ", "hostDeviceId": "dev_1", "hostName": "Bea",
                "running": True, "ports": {"game": 7777, "query": 27015}, "mapId": "TheIsland"}
        items = [good, {"worldId": "not-a-uuid", "name": "x"}, {"worldId": WORLD_ID, "name": ""}, "junk",
                 {"worldId": WORLD_ID, "name": "Bad ports", "ports": [0, 99999], "map": "Nowhere"}]
        jobs, calls = self.crew_jobs(items)
        self.assertEqual(jobs.crew_worlds, [])
        self.assertTrue(jobs.refresh_crew_worlds())
        self.assertFalse(jobs.refresh_crew_worlds())  # one read at a time
        self.wait_crew(jobs)
        self.assertEqual(jobs.crew_worlds, [
            {"worldId": FRIEND, "name": "Bea's Island", "hostName": "Bea", "hostDeviceId": "dev_1",
             "running": True, "ports": (7777, 27015), "map": "TheIsland"},
            {"worldId": WORLD_ID, "name": "Bad ports", "hostName": "", "hostDeviceId": None,
             "running": False, "ports": None, "map": ""}])
        self.assertFalse(jobs.refresh_crew_worlds())  # throttled
        self.assertEqual(len(calls), 1)

    def test_crew_worlds_list_each_world_once_and_read_running_strictly(self):
        from sharever_connect.hosting_panel import crew_worlds

        old = {"worldId": FRIEND, "name": "Bea's Island", "hostName": "Bea", "running": False}
        new = {"worldId": FRIEND.upper(), "name": "Bea's Island", "hostName": "Cid", "running": "true"}
        out = crew_worlds([old, new])
        self.assertEqual([(w["hostName"], w["running"]) for w in out], [("Cid", True)])  # the running host wins
        out = crew_worlds([dict(new, running=True), dict(old, running=True)])
        self.assertEqual([w["hostName"] for w in out], ["Cid"])  # both running: the first stays
        out = crew_worlds([old, dict(new, running=False)])
        self.assertEqual([w["hostName"] for w in out], ["Bea"])
        for value in (1, "yes", "True ", "1", None, [True], {"x": 1}):
            self.assertFalse(crew_worlds([dict(old, running=value)])[0]["running"], value)
        for value in (True, "true", "TRUE"):
            self.assertTrue(crew_worlds([dict(old, running=value)])[0]["running"], value)
        many = [{"worldId": str(uuid.UUID(int=i + 1)), "name": f"W{i}"} for i in range(40)]
        self.assertEqual(len(crew_worlds(many + many)), 32)

    def test_crew_world_failure_keeps_the_last_list(self):
        jobs, calls = self.crew_jobs(OSError("offline"))
        jobs.crew_worlds = [{"worldId": FRIEND, "name": "Old", "hostName": "", "hostDeviceId": None,
                             "running": False, "ports": None, "map": ""}]
        self.assertTrue(jobs.refresh_crew_worlds())
        self.wait_crew(jobs)
        self.assertEqual(jobs.crew_worlds[0]["name"], "Old")
        self.assertIn("Connect tries again", jobs.crew_error)
        jobs_without = self.make()
        self.assertFalse(jobs_without.refresh_crew_worlds())  # no source yet: nothing to ask

    def test_crew_world_errors_say_what_went_wrong_and_an_unlinked_pc_is_checked_at_once(self):
        from sharever_connect.local import Event
        from sharever_network.backend import BackendError

        checks, records = [], []
        jobs, _ = self.crew_jobs(BackendError("unauthorized", 401))
        jobs.unauthorized = lambda: checks.append(1)
        jobs.diagnostics = SimpleNamespace(record=lambda event, **fields: records.append((event, fields)))
        jobs.refresh_crew_worlds()
        self.wait_crew(jobs)
        self.assertEqual((jobs.crew_error, checks, records), ("", [], []))   # the first 401 is retried quietly
        jobs.refresh_crew_worlds(force=True)
        self.wait_crew(jobs)
        self.assertIn("Sign in", jobs.crew_error)
        self.assertEqual(checks, [1])  # the device session asks Sharever right away
        self.assertEqual(records, [(Event.CREW_WORLDS_FAILED, {"code": "unauthorized", "status": 401})])
        for error, words in ((BackendError("forbidden", 403), "didn’t let"),
                             (BackendError("network"), "internet connection"),
                             (BackendError("rate_limited", 429), "busy"),
                             (BackendError("server_error", 502), "(error 502)")):
            jobs, _ = self.crew_jobs(error)
            jobs.crew_retried = True
            jobs.unauthorized = lambda: checks.append(2)
            jobs.refresh_crew_worlds()
            self.wait_crew(jobs)
            self.assertIn(words, jobs.crew_error, error.code)
        self.assertEqual(checks, [1])
        # In the app, friends' worlds wait until the device session confirms the link: no 401 at startup.
        jobs, _ = self.crew_jobs({"worlds": []})
        jobs.link_wait = True
        self.assertFalse(jobs.refresh_crew_worlds())
        jobs.device_linked(True)
        self.assertTrue(jobs.crew_fetching)
        self.wait_crew(jobs)
        jobs, _ = self.crew_jobs({"worlds": "not a list"})
        jobs.refresh_crew_worlds()
        self.wait_crew(jobs)
        self.assertIn("Couldn’t read", jobs.crew_error)

    def test_diagnostics_keep_only_an_allowlisted_code_and_a_status(self):
        import json

        from sharever_connect.local import Diagnostics, Event

        folder = Path(self.enterContext(TemporaryDirectory()))
        log = Diagnostics(folder / "d.jsonl")
        log.record(Event.CREW_WORLDS_FAILED, code="unauthorized", status=401)
        log.record(Event.CREW_WORLDS_FAILED, code="secret <token>", status="401")
        log.close()
        lines = [json.loads(line) for line in (folder / "d.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(line["code"], line["status"]) for line in lines], [("unauthorized", 401), ("unknown", None)])

    def test_linking_again_refetches_and_unlinking_says_so_without_stopping_the_world(self):
        from dataclasses import replace

        jobs, calls = self.crew_jobs([])
        jobs.crew_next = time.monotonic() + 999  # throttled
        jobs.device_linked(True)
        self.wait_crew(jobs)
        self.assertEqual(len(calls), 1)  # linked again: fetched right away
        jobs.crew_worlds = [{"worldId": FRIEND, "name": "Old"}]
        jobs.evidence = replace(jobs.evidence, process_running=True)
        jobs.device_linked(False)
        self.assertEqual(jobs.crew_worlds, [])
        self.assertIn("Sign in", jobs.crew_error)
        self.assertIn("keeps running", jobs.web_notice)
        self.assertIn("until you sign in again", jobs.web_notice)

    def test_network_refusing_the_device_token_marks_the_status_unauthorized(self):
        status = summarize({"supervisor": {"state": "running", "worlds": [
            {"worldId": WORLD_ID, "role": "host", "backendError": "unauthorized"}]}})
        self.assertTrue(status.unauthorized)
        self.assertFalse(summarize({"supervisor": {"state": "running"}}).unauthorized)

    def test_world_and_host_names_reach_the_network_status(self):
        jobs, _ = self.crew_jobs([{"worldId": FRIEND, "name": "Bea's Island", "hostName": "Bea", "running": True}])
        jobs.engine.worlds = {WORLD_KEY: SimpleNamespace(title="Island Crew")}
        jobs.refresh_crew_worlds()
        self.wait_crew(jobs)
        jobs._receive(self.live())
        self.join(jobs, self.friend(), ClientState.OPEN)
        self.process(jobs, lambda: jobs.evidence.network.guest is not None)
        network = jobs.evidence.network
        self.assertEqual((network.host.world_name, network.host.host_name), ("Island Crew", "Alex-PC"))
        self.assertEqual((network.guest.world_name, network.guest.host_name), ("Bea's Island", "Bea"))

    def test_guest_names_fall_back_to_the_join_target_and_host_member(self):
        jobs = self.make()
        self.join(jobs, self.friend(), ClientState.OPEN)
        self.factory.supervisor.raw = {
            "members": [{"name": "Bea", "deviceId": "dev_1", "role": "host", "worlds": [FRIEND], "connected": True,
                         "path": "direct", "pingMs": 31}],
            "sessions": [{"worldId": FRIEND, "gameTraffic": "on", "activeGameSessions": 1}]}
        self.process(jobs, lambda: jobs.evidence.network.guest is not None
                     and jobs.evidence.network.guest.host_name is not None)
        guest = jobs.evidence.network.guest
        self.assertEqual((guest.world_name, guest.host_name), ("Bea's Island", "Bea"))

    def test_handoff_maps_to_the_ui_state(self):
        from sharever_connect.handover import HandoverStatus
        from sharever_connect.views.state import Handoff

        jobs = self.make()
        jobs.engine.worlds = {WORLD_KEY: SimpleNamespace(title="Island Crew")}
        self.assertIsNone(jobs.handoff)
        cases = [(HandoverStatus("h", WORLD_ID, "source", "packing", message="Packing…"),
                  Handoff("handing_off", "Island Crew", step="Packing…")),
                 (HandoverStatus("h", WORLD_ID, "target", "fetching", 0.4, "Downloading…"),
                  Handoff("progress", "Island Crew", step="Downloading…", done=0.4)),
                 (HandoverStatus("h", WORLD_ID, "target", "ready", message="Ready"),
                  Handoff("ready", "Island Crew", step="Ready")),
                 (HandoverStatus("h", WORLD_ID, "source", "delivered", message="Safe"),
                  Handoff("ready", "Island Crew", step="Safe")),
                 (HandoverStatus("h", WORLD_ID, "source", "superseded", message="Moved"),
                  Handoff("superseded", "Island Crew", step="Moved")),
                 (HandoverStatus("h", WORLD_ID, "source", "failed", error="Nope"),
                  Handoff("failed", "Island Crew", error="Nope"))]
        for status, expected in cases:
            jobs.handovers = (status,)
            self.assertEqual(jobs.handoff, expected)
        old = HandoverStatus("o", FRIEND, "source", "superseded")
        jobs.handovers = (cases[1][0], old)
        self.assertEqual(jobs.handoff.stage, "progress")  # the active one wins

    def test_transfers_reach_the_evidence_with_an_eta(self):
        from sharever_connect.handover import HandoverStatus
        from sharever_connect.network_link import RELAY_RATE

        jobs = self.make()
        item = {"transfer": "ab" * 32, "world": FRIEND, "direction": "receive", "state": "running",
                "bytes": 0, "size": RELAY_RATE * 100, "error": ""}
        clock = [1000.0]
        with patch("sharever_connect.hosting_panel.time.monotonic", lambda: clock[0]):
            first = jobs._timed((item,))
            self.assertEqual(first[0]["seconds_left"], 100)  # the relay pace until a rate is seen
            clock[0] += 10
            second = jobs._timed((dict(item, bytes=RELAY_RATE * 40),))  # 4x the relay pace: a direct link
        self.assertEqual(second[0]["seconds_left"], 15)
        self.assertIsNone(jobs._timed((dict(item, state="offered"),))[0]["seconds_left"])
        jobs.evidence = jobs.evidence.__class__(transfers=second)
        jobs.handovers = (HandoverStatus("h", FRIEND, "target", "fetching", 0.4, "Downloading…"),)
        self.assertEqual(jobs.handoff.seconds_left, 15)

    def test_handover_statuses_carry_the_eta_of_their_own_transfer(self):
        from sharever_connect.handover import HandoverStatus, with_seconds_left

        rows = ({"world": FRIEND, "direction": "send", "seconds_left": 40.0},
                {"world": FRIEND, "direction": "receive", "seconds_left": 12},
                {"world": WORLD_ID, "direction": "receive", "seconds_left": 99})
        source = HandoverStatus("s", FRIEND, "source", "sending", 0.2)
        target = HandoverStatus("t", FRIEND, "target", "fetching", 0.5)
        waiting = HandoverStatus("w", FRIEND, "target", "approved")  # no file moving yet
        failed = HandoverStatus("f", FRIEND, "target", "failed", 0.5, error="Nope")
        other = HandoverStatus("o", "33333333-3333-3333-3333-333333333333", "target", "fetching", 0.1)
        out = with_seconds_left((source, target, waiting, failed, other), rows)
        self.assertEqual([s.seconds_left for s in out], [40.0, 12.0, None, None, None])
        self.assertIs(with_seconds_left((waiting,), rows)[0], waiting)
        bad = ({"world": FRIEND, "direction": "receive", "seconds_left": True},
               {"world": FRIEND, "direction": "send", "seconds_left": -3})
        self.assertEqual([s.seconds_left for s in with_seconds_left((source, target), bad)], [None, None])

        jobs = self.make()
        jobs.evidence = jobs.evidence.__class__(transfers=rows)
        jobs.set_handovers((target,))
        self.assertEqual(jobs.evidence.handovers[0].seconds_left, 12.0)
        moved = (dict(rows[1], seconds_left=3),)
        with patch.object(jobs, "_network_fields", lambda status: {"transfers": moved}):
            jobs._network_status(None)
        self.assertEqual(jobs.evidence.handovers[0].seconds_left, 3.0)

    def test_the_visit_target_uses_the_ports_netd_mirrors_here(self):
        jobs = self.make()
        jobs._receive(self.live())
        self.join(jobs, self.friend(), ClientState.OPEN)
        self.factory.supervisor.raw = {"sessions": [
            {"worldId": FRIEND, "gameTraffic": "on", "localPorts": "17777=7777,17778=7778,27016=27015"}]}
        self.process(jobs, lambda: jobs.network.status.world(FRIEND) is not None
                     and jobs.network.status.world(FRIEND).local_ports)
        target = jobs.visit_target
        self.assertEqual((target.game_port, target.query_port), (17777, 27016))
        self.assertEqual(target.listed_name, self.friend().listed_name)


class NetworkFourTests(unittest.TestCase):
    """Sharever Network 0.4: transfers, moved mirror ports, reserved ports and content-addressed fetches."""

    SHA = "ab" * 32

    def raw(self, **extra):
        return {"supervisor": {"state": "running",
                               "worlds": [{"worldId": WORLD_ID, "role": "host"}, {"worldId": FRIEND, "role": "guest"}]},
                "sessions": [{"worldId": WORLD_ID, "role": "host", "gameTraffic": "on"},
                             {"worldId": FRIEND, "role": "guest", "gameTraffic": "on",
                              "localPorts": "17777=7777,17778=7778,27016=27015,bad"}]} | extra

    def test_transfers_and_moved_mirror_ports_are_read(self):
        status = summarize(self.raw(transfers=[
            {"sha256": self.SHA.upper(), "worldId": FRIEND, "direction": "receive", "path": r"C:\Users\x\file",
             "size": 100, "bytes": 40, "state": "running", "peer": "Bea"},
            {"sha256": "cd" * 32, "worldId": WORLD_ID, "direction": "send", "size": 9, "bytes": 9, "state": "offered",
             "timesServed": 1},
            {"sha256": "ef" * 32, "worldId": FRIEND, "direction": "receive", "size": 5, "bytes": 0, "state": "failed",
             "error": r"checksum mismatch at C:\x"},
            {"sha256": "short", "worldId": FRIEND}, "junk"]))
        self.assertEqual(status.transfers, (
            {"transfer": self.SHA, "world": FRIEND, "direction": "receive", "state": "running", "bytes": 40,
             "size": 100, "error": ""},
            {"transfer": "cd" * 32, "world": WORLD_ID, "direction": "send", "state": "offered", "bytes": 9,
             "size": 9, "error": ""},
            {"transfer": "ef" * 32, "world": FRIEND, "direction": "receive", "state": "failed", "bytes": 0,
             "size": 5, "error": "Couldn’t move the world file. Connect tries again."}))
        visit = status.guest
        self.assertEqual(visit.local_ports, ((17777, 7777), (17778, 7778), (27016, 27015)))
        self.assertEqual((visit.local_port(7777), visit.local_port(27015), visit.local_port(1234)), (17777, 27016, 1234))
        self.assertEqual(status.host.local_ports, ())

    def test_supervisor_gets_the_reserved_ports(self):
        from sharever_connect.network_link import RESERVED_PORTS, default_factory

        built = []

        class Supervisor:
            def __init__(self, backend, **options):
                built.append(options)

        with patch("sharever_network.NetworkSupervisor", Supervisor):
            default_factory(lambda: "token", lambda: "PC")(lambda: None)
        self.assertEqual(built[0]["reserved_ports"], RESERVED_PORTS)
        self.assertEqual(RESERVED_PORTS, (7777, 7778, 27015))

    def test_handover_transport_fetches_from_any_member_and_cancels(self):
        from sharever_connect.network_link import HandoverTransport

        calls = []
        supervisor = SimpleNamespace(
            fetch_file=lambda *args: calls.append(("fetch",) + args) or "path",
            offer_file=lambda *args: calls.append(("offer",) + args) or {"sha256": self.SHA, "size": 1},
            cancel_transfer=lambda sha: calls.append(("cancel", sha)))
        link = SimpleNamespace(supervisor=supervisor, _supervisor=lambda: supervisor)
        transport = HandoverTransport(link)
        transport.fetch_file(FRIEND, None, self.SHA, 10, Path("x"))
        transport.cancel_transfer(self.SHA)
        self.assertEqual(calls, [("fetch", FRIEND, "*", self.SHA, 10, "x"), ("cancel", self.SHA)])
        HandoverTransport(SimpleNamespace(supervisor=None)).cancel_transfer(self.SHA)  # nothing running: no-op


class TransferSettleTests(unittest.TestCase):
    """A failing world copy is retried once before anyone hears of it, and never alarms while closing."""

    SHA = "c" * 64

    def setUp(self):
        self.factory = Factory()
        self.link = NetworkLink(self.factory, [].append)
        self.addCleanup(self.link.close)
        self.link.supervisor = self.supervisor = FakeSupervisor(lambda: None)
        self.fetched = []
        self.supervisor.fetch_file = lambda *arguments: self.fetched.append(arguments)

    def item(self, state, direction="receive"):
        return {"transfer": self.SHA, "world": WORLD_ID, "direction": direction, "state": state,
                "bytes": 0, "size": 10, "error": "Couldn’t move the world file. Connect tries again."
                if state == "failed" else ""}

    def states(self, *states, direction="receive"):
        return [self.link._settle_transfers((self.item(state, direction),))[0] for state in states]

    def test_first_failure_waits_and_asks_again_second_failure_shows(self):
        self.link.remember_fetch(WORLD_ID, "*", self.SHA, 10, "C:/dest")
        settled = self.states("running", "failed", "failed", "running", "failed")
        self.assertEqual([item["state"] for item in settled], ["running", "waiting", "waiting", "running", "failed"])
        self.assertEqual(settled[1]["error"], "")
        self.assertEqual(self.fetched, [(WORLD_ID, "*", self.SHA, 10, "C:/dest")])  # asked again once
        self.assertTrue(settled[-1]["error"])

    def test_a_finished_copy_forgets_earlier_failures(self):
        self.link.remember_fetch(WORLD_ID, "*", self.SHA, 10, "C:/dest")
        settled = self.states("failed", "running", "done", "running", "failed")
        self.assertEqual(settled[-1]["state"], "waiting")
        self.assertEqual(len(self.fetched), 2)

    def test_sender_failure_waits_without_a_fetch(self):
        settled = self.states("failed", direction="send")
        self.assertEqual(settled[0]["state"], "waiting")
        self.assertEqual(self.fetched, [])

    def test_quiet_or_closed_link_cancels_failures_silently(self):
        self.link.quiet_transfers()
        settled = self.states("failed", "failed", "failed")
        self.assertEqual({(item["state"], item["error"]) for item in settled}, {("cancelled", "")})
        self.assertEqual(self.fetched, [])
        other = NetworkLink(Factory(), [].append)
        other.close()
        self.assertEqual(other._settle_transfers((self.item("failed"),))[0]["state"], "cancelled")

    def test_status_reads_apply_the_settling(self):
        self.link.host(WORLD_ID, 7777, 27015)
        published = []
        self.link.publish = published.append
        supervisor = self.supervisor
        supervisor.raw = {"transfers": [{"sha256": self.SHA, "worldId": WORLD_ID, "direction": "send",
                                         "state": "failed", "size": 10, "bytes": 3, "error": "rename"}]}
        status = settle(self.link, published)
        self.assertEqual(status.transfers[0]["state"], "waiting")

    def test_handover_transport_remembers_fetches(self):
        from sharever_connect.network_link import HandoverTransport

        link = SimpleNamespace(remembered=[], remember_fetch=lambda *a: link.remembered.append(a),
                               _supervisor=lambda: SimpleNamespace(fetch_file=lambda *a: "ok"))
        transport = HandoverTransport.__new__(HandoverTransport)
        transport.link = link
        self.assertEqual(transport.fetch_file(WORLD_ID, None, self.SHA, 10, Path("C:/dest")), "ok")
        self.assertEqual(link.remembered, [(WORLD_ID, "*", self.SHA, 10, Path("C:/dest"))])


class ShutdownAfterAutoStopTests(HostingWiringTests):
    """HostingJobs decides "Then shut down this PC" after an idle auto-stop (fake Windows countdown)."""

    def setUp(self):
        from sharever_connect import power
        from sharever_connect.local import Preferences

        self.prefs = Preferences(auto_stop=True, auto_stop_minutes=30, auto_shutdown_pc=True,
                                 idle_world=WORLD_KEY, idle_since=time.time() - 31 * 60)
        self.calls, self.events = [], []
        self.off = power.PowerOff(lambda arguments: self.calls.append(arguments) or 0)
        self.jobs = self.make(preferences=lambda: self.prefs, power_off=self.off)
        self.jobs.shutdown_pending.connect(lambda seconds: self.events.append(("pending", seconds)))
        self.jobs.shutdown_cancelled.connect(lambda: self.events.append("cancelled"))
        self.jobs.engine.save = lambda stop=False: None
        self.jobs._client_now(ClientState.CLOSED)
        self.covered, self.skipped = False, []
        self.jobs.full_screen = lambda: self.covered
        self.jobs.shutdown_skipped.connect(self.skipped.append)
        self.later = []
        self.jobs._later = lambda seconds, callback: self.later.append((seconds, callback))
        self.jobs.game_worker.shutdown(wait=True)
        self.jobs.game_worker = SimpleNamespace(submit=lambda work: work(), shutdown=lambda **how: None)
        self.jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=WORLD_KEY, players=0)

    def stop(self, error=""):
        self.assertTrue(self.jobs.save(stop=True))
        self.jobs.evidence = Evidence(phase=Phase.STOPPED, process_running=False)
        self.jobs.pending, self.jobs.busy = 1, True
        self.jobs._complete((), error, True)

    def test_clean_idle_auto_stop_schedules_windows_countdown(self):
        self.stop()
        self.assertEqual(self.events, [("pending", 60)])
        self.assertTrue(self.jobs.schedule_shutdown(60))     # the UI asking again changes nothing
        self.assertEqual((len(self.events), [seconds for seconds, _ in self.later]), (1, [60]))
        self.assertTrue(self.jobs.cancel_shutdown())
        self.assertEqual(self.events[-1], "cancelled")
        self.assertFalse(self.jobs.schedule_shutdown(60))    # cancelled: not again for that stop
        self.later[0][1]()                                   # the 60 seconds end
        self.assertEqual((self.calls, self.skipped), ([], []))   # Windows never heard of it

    def test_at_the_end_windows_is_asked_and_the_window_goes(self):
        self.stop()
        self.later[0][1]()
        self.assertEqual(self.calls, [["/s", "/t", "0"]])
        self.assertEqual((self.events[-1], self.skipped), ("cancelled", []))
        self.assertGreaterEqual(self.later[1][0], 10)
        self.later[1][1]()                                   # still on: a program asks to save
        self.assertEqual(self.skipped, ["Windows didn’t shut down. A program may be asking to save."])
        self.jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=WORLD_KEY, players=0)
        self.stop()                                          # a second automatic stop counts down again
        self.assertEqual(self.events[-1], ("pending", 60))
        self.later[0][1]()                                   # the first one's end says nothing now
        self.assertEqual(self.jobs.power.state, "pending")
        self.later[2][1]()
        self.assertEqual(len(self.calls), 2)

    def test_everything_is_looked_at_again_at_the_end(self):
        def world_runs():
            self.jobs.evidence = Evidence(phase=Phase.STARTING, process_running=True, world=WORLD_KEY)

        def copy_moves():
            self.jobs.evidence = Evidence(phase=Phase.STOPPED, process_running=False, transfers=({"state": "running"},))

        def broken():
            raise RuntimeError
        for name, change, word in (
                ("ark", lambda: setattr(self.jobs, "ark_client", ClientState.OPEN), "ARK is open"),
                ("full screen", lambda: setattr(self, "covered", True), "full screen"),
                ("world", world_runs, "still running"), ("copy", copy_moves, "still moving"),
                ("step", lambda: setattr(self.jobs, "busy", True), "still downloading or being saved"),
                ("work", lambda: setattr(self.jobs, "still_working", lambda: True), "still downloading"),
                ("unknown", lambda: setattr(self.jobs, "still_working", broken), "still downloading"),
                ("slept", lambda: None, None)):
            with self.subTest(name):
                self.later.clear(), self.skipped.clear()
                self.jobs.ark_client, self.covered, self.jobs.busy = ClientState.CLOSED, False, False
                self.jobs.still_working = lambda: False
                self.jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=WORLD_KEY, players=0)
                self.stop()
                self.assertEqual(self.events[-1], ("pending", 60))
                change()
                now = time.monotonic()
                with patch("sharever_connect.hosting_panel.time.monotonic", lambda: now + (400 if word is None else 60)):
                    self.later[0][1]()
                self.assertEqual((self.calls, self.events[-1]), ([], "cancelled"))
                self.assertIn(word or "slept", self.skipped[0])

    def test_closing_connect_ends_it(self):
        self.stop()
        self.jobs.closed = True
        self.later[0][1]()
        self.jobs.closed = False
        self.assertEqual(self.calls, [])
        self.assertEqual(self.make().power.state, "idle")    # nothing about it is kept

    def test_refused_without_a_clean_idle_auto_stop(self):
        from dataclasses import replace

        self.assertFalse(self.jobs.schedule_shutdown(60))    # nothing stopped yet: never from the UI alone
        self.stop(error="save failed")
        self.assertFalse(self.jobs.schedule_shutdown(60))
        for name, prefs in (("off", replace(self.prefs, auto_shutdown_pc=False)),
                            ("not idle long enough", replace(self.prefs, idle_since=time.time() - 60)),
                            ("other world idle", replace(self.prefs, idle_world="b" * 32)),
                            ("auto-stop off", replace(self.prefs, auto_stop=False))):
            with self.subTest(name):
                self.prefs = prefs
                self.jobs.idle_stopped_at = None
                self.jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=WORLD_KEY, players=0)
                self.stop()
                self.assertEqual(self.calls, [])
        self.assertEqual(self.events, [])

    def test_owner_stop_with_players_does_not_shut_down(self):
        self.jobs.evidence = Evidence(phase=Phase.PLAYING, process_running=True, world=WORLD_KEY, players=2)
        self.stop()
        self.assertEqual(self.calls, [])

    def test_busy_handover_or_copy_keeps_the_pc_on(self):
        self.assertTrue(self.jobs.save(stop=True))
        self.jobs.evidence = Evidence(phase=Phase.STOPPED, process_running=False,
                                      transfers=({"state": "running"},))
        self.jobs.pending, self.jobs.busy = 1, True
        self.jobs._complete((), "", True)
        self.assertEqual(self.calls, [])
        self.assertIn("world copy", self.jobs.shutdown_refused)

    def test_never_while_ark_is_open_here(self):
        for state in (ClientState.OPEN, ClientState.STARTING, None):   # None: the look failed
            with self.subTest(state):
                self.jobs._client_now(state)
                self.jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=WORLD_KEY, players=0)
                self.stop()
                self.assertEqual((self.calls, self.events), ([], []))
                self.assertIn("ARK is open", self.jobs.shutdown_refused)
        self.jobs.ark_client, self.jobs.ark_unsure = None, False           # not looked yet
        self.assertFalse(self.jobs.schedule_shutdown(60))

    def test_another_full_screen_program_keeps_the_pc_on(self):
        """Nobody would see the countdown over it (24 Dec). None: Windows doesn't say."""
        for self.covered in (True, None):
            with self.subTest(self.covered):
                self.skipped.clear()
                self.jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=WORLD_KEY, players=0)
                self.stop()
                self.assertEqual((self.calls, self.events), ([], []))
                self.assertEqual(self.skipped, ["This PC stays on because something was running full screen."])
                self.covered = False
                self.assertFalse(self.jobs.schedule_shutdown(60))          # not later either, for this stop
        self.covered, self.jobs.connect_in_front = True, lambda: True      # Connect itself is full screen
        self.jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=WORLD_KEY, players=0)
        self.stop()
        self.assertEqual(self.events, [("pending", 60)])

    def test_ark_started_during_the_countdown_cancels_it(self):
        self.stop()
        self.jobs._client_now(ClientState.CLOSED)
        self.assertEqual(self.jobs.power.state, "pending")
        self.jobs._client_now(ClientState.STARTING)
        self.assertEqual(self.events[-1], "cancelled")
        self.assertEqual(self.skipped, ["This PC stays on because ARK is open."])
        self.jobs._client_now(ClientState.OPEN)
        self.assertEqual((self.calls, len(self.skipped)), ([], 1))         # said once
        self.assertFalse(self.jobs.schedule_shutdown(60))

    def test_a_friends_pc_counts_as_here_for_two_minutes_unless_it_only_copies_a_save(self):
        from sharever_connect.network_link import NetworkMember, NetworkStatus, WorldNetwork
        peers = []
        self.jobs.network = SimpleNamespace(supervisor=SimpleNamespace(peers_seen=lambda world: peers), guest=False,
                                            close=lambda: None)

        def status(state):
            member = NetworkMember("Friend", state, device_id="d1")
            return NetworkStatus(state="running", worlds=(WorldNetwork(WORLD_ID, "host", (member,)),))
        self.assertFalse(self.jobs.friend_here)
        self.assertFalse(self.jobs._friend_connected(status("searching")))
        peers[:] = [{"deviceId": "d1", "purpose": "sync"}]
        self.assertFalse(self.jobs._friend_connected(status("connected")))
        for said in ([{"deviceId": "d1", "purpose": "play"}], [{"deviceId": "d1"}], []):
            peers[:] = said
            self.assertTrue(self.jobs._friend_connected(status("connected")))
        self.jobs.friend_seen = time.monotonic() - 119
        self.assertTrue(self.jobs.friend_here)
        self.jobs.friend_seen = time.monotonic() - 121
        self.assertFalse(self.jobs.friend_here)

    def test_windows_refusing_is_reported(self):
        self.off.runner = lambda arguments: 1
        self.stop()
        self.later[0][1]()
        self.assertEqual((self.off.state, self.events[-1]), ("failed", "cancelled"))
        self.assertEqual(self.skipped, ["Windows didn’t accept the shutdown, so this PC stays on."])


if __name__ == "__main__":
    unittest.main()
