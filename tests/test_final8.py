"""final8: save transfers that are always truthful, by hand too, with resets for stuck states.

Covers the 0.4.8 field faults (the laptop said "isn't online" 5–20 ms after netd started, netd restarted every
2 minutes, steps showed "Offered ✓" under an unchecked "Packaged"), the three ways a save moves (once at Save
and stop, on request from Start, Send save to…), cancel, failure and Try again, never taking an older save,
two senders, fault injection, Check save, Restore previous save and both resets.
"""

import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect import save_tools, world_handoff, world_saves
from sharever_connect.ark_hosting import Phase
from sharever_connect.ark_worlds import World
from sharever_connect.crew_hosting import (CANCELLED, CrewHosting, NotOffered, NotReachable, ask_send_text,
                                           connecting_text, offline_text)
from sharever_connect.handover import MemoryTransport
from sharever_connect.handover_log import HandoverLog
from sharever_connect.replication import NOT_SENT, OFFER_WAIT, PUSH_WINDOW, ReplicaStore
from sharever_connect.views.handover_panel import plan
from tests.test_handover import KEY, WORLD_ID, write_saves

try:
    from tests import test_handover_e2e   # by its module: a test class imported by name runs again here
    from tests.test_handover_e2e import run_now
except ImportError:   # pragma: no cover
    test_handover_e2e = None


def states(rows):
    return [(row[0], row[2]) for row in rows]


class OrderedStepsTests(unittest.TestCase):
    """A later step done means every earlier one is done: never "Offered ✓" under an unchecked "Packaged"."""

    def test_rotated_out_steps_are_shown_done(self):
        steps = [{"step": "offered", "at": 3.0, "detail": ""}]   # what 0.4.8 kept after 16 retries
        rows = plan(steps, True)
        self.assertEqual(states(rows)[:4], [("saved", "done"), ("packaged", "done"), ("reported", "done"),
                                            ("offered", "done")])
        self.assertEqual(rows[4][2], "current")
        for index, row in enumerate(rows):
            if row[2] == "done":
                self.assertTrue(all(earlier[2] == "done" for earlier in rows[:index]))

    def test_a_failure_marks_no_step_current(self):
        steps = [{"step": "saved", "at": 1.0, "detail": ""}, {"step": "failed", "at": 2.0, "detail": "Why"}]
        rows = plan(steps, True)
        self.assertNotIn("current", [row[2] for row in rows])
        self.assertEqual(rows[-1][:3], ("failed", "Why", "failed"))

    def test_every_order_of_steps_is_shown_in_order(self):
        import itertools
        names = ["saved", "packaged", "reported", "offered", "sent", "confirmed"]
        for count in range(1, 4):
            for picked in itertools.combinations(names, count):
                rows = plan([{"step": name, "at": 1.0, "detail": ""} for name in picked], True)
                marks = [row[2] for row in rows if row[0] in names]
                done = [mark == "done" for mark in marks]
                self.assertEqual(done, sorted(done, reverse=True), picked)   # done ones form a prefix

    def test_each_send_starts_its_own_list_and_reset_forgets_it(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        log = HandoverLog(folder / "log.json")
        for number in range(30):
            log.note(WORLD_ID, "retry" if number % 2 else "offered", f"try {number}", side="host")
        log.begin(WORLD_ID, "host", "a" * 64)
        self.assertEqual(log.steps(WORLD_ID), [])
        log.note(WORLD_ID, "saved", "", side="host")
        self.assertEqual([s["step"] for s in HandoverLog(folder / "log.json").steps(WORLD_ID)], ["saved"])
        log.forget(WORLD_ID)
        self.assertEqual(HandoverLog(folder / "log.json").steps(WORLD_ID), [])


class FakeSupervisor:
    """netd that needs a few looks before it has joined the world (the 0.4.8 race)."""

    def __init__(self, ready_after=3):
        self.looks, self.ready_after = 0, ready_after
        self.started, self.stopped = [], []

    def ready(self, world_id):
        self.looks += 1
        return self.looks > self.ready_after

    def start(self, world, role, ports=(), port_map=None, purpose=None):
        self.started.append(world)

    def stop(self, world=None, wait=False):
        self.stopped.append(world)

    def status(self):
        return {}


class NetworkRaceTests(unittest.TestCase):
    def link(self, supervisor):
        from sharever_connect.network_link import NetworkLink
        link = NetworkLink(lambda refresh: supervisor)
        link.refresh = lambda: None
        return link

    def test_a_copy_waits_until_sharever_network_joined_the_world(self):
        from sharever_connect.network_link import HandoverTransport
        supervisor = FakeSupervisor(ready_after=3)
        transport = HandoverTransport(self.link(supervisor))
        transport.link.supervisor = supervisor
        clock = [0.0]
        answer = transport.wait_ready("w", sleep=lambda s: clock.__setitem__(0, clock[0] + s), now=lambda: clock[0])
        self.assertEqual(answer, "ready")
        self.assertEqual(supervisor.looks, 4)

    def test_it_gives_up_after_a_bounded_wait_and_can_be_cancelled(self):
        from sharever_connect.network_link import READY_WAIT, HandoverTransport
        supervisor = FakeSupervisor(ready_after=10 ** 6)
        transport = HandoverTransport(self.link(supervisor))
        transport.link.supervisor = supervisor
        clock = [0.0]
        tick = dict(sleep=lambda s: clock.__setitem__(0, clock[0] + s), now=lambda: clock[0])
        self.assertEqual(transport.wait_ready("w", **tick), "timeout")
        self.assertGreaterEqual(clock[0], READY_WAIT)
        self.assertEqual(transport.wait_ready("w", cancelled=lambda: True, **tick), "cancelled")

    def test_a_copy_session_stays_joined_for_a_while_after_use(self):
        """0.4.8: netd stopped right after each copy try and started again 2 minutes later, all night."""
        supervisor = FakeSupervisor()
        link = self.link(supervisor)
        link._check_firewall = lambda: None
        self.assertTrue(link.copy_world("w"))
        fired = threading.Event()
        link.end_copy_later("w", 0.05)
        self.assertIn("w", link.copy_sessions)           # not left at once
        self.assertTrue(link.copy_world("w"))             # used again: it stays
        self.assertNotIn("w", link.lingering)
        link.end_copy_later("w", 0.05)
        timer = link.lingering["w"]
        timer.join(2)
        fired.set()
        self.assertNotIn("w", link.copy_sessions)

    def test_leaving_a_world_that_is_gone_does_not_linger(self):
        from sharever_connect.network_link import HandoverTransport
        link = self.link(FakeSupervisor())
        link._check_firewall = lambda: None
        link.copy_world("w")
        link.end_copy_later("w", 60)
        HandoverTransport(link).leave_world("w")
        self.assertEqual((link.copy_sessions, link.lingering), ([], {}))

    def test_a_refused_copy_session_is_no_problem_of_the_network(self):
        """28 Dec, 0.5.9: "Sharever Network needs attention", three minutes after deleting one's own world."""
        from sharever_connect.network_link import PROBLEMS, NetworkStatus, WorldNetwork
        link = self.link(FakeSupervisor())

        def world(name, code, role="guest"):
            text = {"forbidden": PROBLEMS["forbidden"], "unauthorized": PROBLEMS["unauthorized"],
                    "network": PROBLEMS["offline"], None: ""}[code]
            return WorldNetwork(world=name, role=role, problem=text, backend_error=code)

        def marked(*worlds):
            status = link._mark_copies(NetworkStatus(state="running", worlds=worlds, problem=next(
                (item.problem for item in worlds if item.problem), "")))
            return status.problem, [item.problem for item in status.worlds]

        forbidden = PROBLEMS["forbidden"]
        self.assertEqual(marked(world("gone", "forbidden")), ("", [""]))
        self.assertEqual(marked(world("gone", "forbidden"), world("mine", "network", "host")),
                         (PROBLEMS["offline"], ["", PROBLEMS["offline"]]))
        self.assertEqual(marked(world("mine", "forbidden", "host"), world("gone", "forbidden")),
                         (forbidden, [forbidden, ""]))
        for code in ("unauthorized", "network"):   # the whole network's: still said
            self.assertTrue(marked(world("copy", code))[0])
        link.guest_session = ("friend", (), None)   # a visit that is refused is the player's to know
        self.assertEqual(marked(world("friend", "forbidden")), (forbidden, [forbidden]))

    def test_a_lingering_session_makes_room_for_a_new_copy(self):
        from sharever_connect.network_link import MAX_SESSIONS
        link = self.link(FakeSupervisor())
        link._check_firewall = lambda: None
        for number in range(MAX_SESSIONS):
            self.assertTrue(link.copy_world(f"w{number}"))
        link.end_copy_later("w0", 60)
        self.assertTrue(link.copy_world("new"))
        self.assertNotIn("w0", link.copy_sessions)
        for timer in link.lingering.values():
            timer.cancel()


class OnlineWordsTests(unittest.TestCase):
    """"Isn't online" only when sharever.app's heartbeat says so (0.4.8: said while the PC was online)."""

    def crew(self, online):
        crew = CrewHosting.__new__(CrewHosting)
        crew.known = {"w": {"latest": None, "host": "Anna", "saved": True, "online": online, "checked": 0}}
        crew.now = lambda: 10
        return crew

    def test_never_offline_unless_the_site_says_so(self):
        for online in (True, None):
            for failure in (None, NotOffered(), NotReachable()):
                self.assertNotIn("isn’t online", self.crew(online).no_peer_text("w", "Anna", failure))
        self.assertEqual(self.crew(False).no_peer_text("w", "Anna", NotOffered()), offline_text("Anna"))
        self.assertEqual(self.crew(True).no_peer_text("w", "Anna", NotOffered()), ask_send_text("Anna"))
        self.assertEqual(self.crew(True).no_peer_text("w", "Anna", NotReachable()), connecting_text("Anna"))

    def test_every_transfer_error_carries_a_code(self):
        from sharever_connect.replication import NotReady, send_error_text
        texts = [offline_text("A"), connecting_text("A"), ask_send_text("A"), CANCELLED,
                 send_error_text(NotReady()), send_error_text(OSError()), send_error_text(RuntimeError()),
                 send_error_text(world_handoff.HandoffError("Damaged."))]
        for text in texts:
            self.assertRegex(text, r"\(code [A-Z]\d\d\)$")


def _two_pcs():
    return unittest.skipUnless(os.name == "nt" and test_handover_e2e is not None, "the hosting engine is Windows-only")


if test_handover_e2e is not None:
    class _Base(test_handover_e2e.TwoPcHandoverTest):
        pass

    for _name in [n for n in dir(test_handover_e2e.TwoPcHandoverTest) if n.startswith("test_")]:
        setattr(_Base, _name, None)
else:   # pragma: no cover
    _Base = unittest.TestCase


@_two_pcs()
class TransferTests(_Base):
    """The laptop holds the save; the PC (device "peer") gets it."""

    def setUp(self):
        super().setUp()
        self.host_log = HandoverLog(self.root / "laptop" / "log.json")
        self.pc_log = HandoverLog(self.root / "pc" / "log.json")
        self.sender.log = self.host_log
        self.pc_crew.log = self.pc_log

    def held(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.clock[0] += PUSH_WINDOW + 1
        self.sender.seed_tick()
        self.sender.seed_tick()
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "held")
        return latest

    def test_send_save_to_a_chosen_pc_only(self):
        latest = self.held()
        third = self.network.peer("third")
        self.assertEqual(self.sender.send_to(WORLD_ID, ("peer",), ("PC",)), "")
        self.sender.seed_tick()
        self.assertEqual(self.network.shared["to"][WORLD_ID], ["peer"])
        self.assertEqual(third.probe(WORLD_ID, latest["sha256"]), "")           # not for that PC
        self.assertEqual(self.pc_transport.probe(WORLD_ID, latest["sha256"]), "source")
        steps = [step["step"] for step in self.host_log.steps(WORLD_ID)]
        self.assertEqual(steps, ["saved", "packaged", "reported", "offered"])
        self.assertIn("To PC", self.host_log.steps(WORLD_ID)[-1]["detail"])

    def test_one_send_per_world_at_a_time(self):
        self.held()
        self.assertEqual(self.sender.send_to(WORLD_ID, ("peer",)), "")
        self.assertIn("being sent already", self.sender.send_to(WORLD_ID, ("third",)))
        self.sender.seed_tick()
        self.assertIn("being sent already", self.sender.send_to(WORLD_ID, ()))

    def test_cancel_stops_the_send_and_keeps_the_save(self):
        self.held()
        self.sender.send_to(WORLD_ID, ("peer",))
        self.sender.seed_tick()
        package = self.sender.seeds[WORLD_ID].path
        self.assertTrue(self.sender.cancel_send(WORLD_ID))
        self.assertTrue(package.is_file())                                      # the save stays
        self.sender.seed_tick()
        self.assertEqual(self.network.shared["to"][WORLD_ID], [])               # offered to nobody now
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "held")
        self.assertIn("Cancelled", self.host_log.steps(WORLD_ID)[-1]["detail"])

    def test_a_failed_send_says_why_and_try_again_sends_it(self):
        self.held()
        self.sender.send_to(WORLD_ID, ("peer",), ("PC",))
        self.network.fail = True
        self.sender.seed_tick()
        state, error = self.sender.copy_state(WORLD_ID)
        self.assertEqual(state, "failed")
        self.assertIn("(code T14)", error)
        for _ in range(5):
            self.clock[0] += 600
            self.sender.seed_tick()
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "failed")       # nothing retried on a timer
        self.network.fail = False
        self.assertEqual(self.sender.retry_send(WORLD_ID), "")
        self.sender.seed_tick()
        self.assertEqual(self.network.shared["to"][WORLD_ID], ["peer"])         # the same PCs again
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "sent")

    def test_a_send_nobody_takes_ends_with_a_plain_reason(self):
        self.held()
        self.sender.send_to(WORLD_ID, ("peer",))
        self.sender.seed_tick()
        self.clock[0] += OFFER_WAIT + 1
        self.sender.seed_tick()
        state, error = self.sender.copy_state(WORLD_ID)
        self.assertEqual(state, "failed")
        self.assertIn("None of the chosen PCs took the save", error)

    def test_never_stuck_preparing_when_the_network_never_joins(self):
        self.held()
        self.network.not_ready = True
        self.sender.send_to(WORLD_ID, ("peer",))
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "sending")
        self.sender.seed_tick()
        state, error = self.sender.copy_state(WORLD_ID)
        self.assertEqual(state, "failed")
        self.assertIn("(code T11)", error)

    def test_a_damaged_package_is_never_offered(self):
        self.held()
        self.sender.send_to(WORLD_ID, ())
        path = self.sender.seeds[WORLD_ID].path
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 0xFF
        path.write_bytes(bytes(data))
        offers = len(self.network.offers)
        self.sender.seed_tick()
        self.assertEqual(len(self.network.offers), offers)
        self.assertIn("(code T12)", self.sender.copy_state(WORLD_ID)[1])

    def test_receiver_never_takes_an_older_save_over_a_newer_one(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
        self.assertEqual(got, [(None, "fetched")])
        kept = self.pc_store.newest(WORLD_ID)
        # The PC continues the world later (epoch 3) and keeps that save; the old one arrives again.
        older = self.root / "older.bin"
        older.write_bytes(self.network.files[WORLD_ID][0])
        index = json.loads((self.pc_store.folder / WORLD_ID / "replica.json").read_text())
        index["copies"][0]["hostEpoch"] = 3
        (self.pc_store.folder / WORLD_ID / "replica.json").write_text(json.dumps(index))
        with self.assertRaises(world_handoff.StaleHandoff):
            self.pc_store.accept(WORLD_ID, older, latest["sha256"], latest["sizeBytes"])
        self.assertEqual(self.pc_store.newest(WORLD_ID)["sha256"], kept["sha256"])

    def test_two_senders_of_the_same_save_never_collide(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        other = self.network.peer("other-holder")
        other.offer_file(WORLD_ID, self.sender.seeds[WORLD_ID].path)      # a second PC with the same package
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
        self.assertEqual(got, [(None, "fetched")])
        self.assertEqual(len(self.pc_store.copies(WORLD_ID)), 1)              # kept once

    def test_cancel_in_the_middle_leaves_this_pc_as_it_was(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        crew = self.pc_crew

        class Slow:
            def __init__(self, inner):
                self.inner = inner

            def __getattr__(self, name):
                return getattr(self.inner, name)

            def fetch_file(self, world_id, peer, sha256, size, dest_dir):
                crew.cancel(world_id)               # the player presses Cancel while it arrives
                return Path(dest_dir) / sha256

            def status(self):
                return {"transfers": []}

        crew.transport = Slow(self.pc_transport)
        got = []
        crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
        self.assertEqual(got, [(CANCELLED, "cancelled")])
        self.assertIsNone(self.pc_store.newest(WORLD_ID))
        self.assertIsNone(crew.starting)
        self.assertEqual(crew.cancelled, set())

    def damaging(self, times, *, by_netd=False, why="checksum mismatch; the partial file was discarded"):
        """The PC's transport: the first ``times`` copies arrive damaged. ``by_netd``: netd itself finds the
        mismatch, throws the part away and reports the transfer failed (as runFetch does)."""
        inner, fetched = self.pc_transport, []

        class Damaging:
            transfers = []

            def __getattr__(self, name):
                return getattr(inner, name)

            def fetch_file(self, world_id, peer, sha256, size, dest_dir):
                fetched.append(sha256)
                if len(fetched) <= times:
                    if by_netd:
                        Damaging.transfers = [{"sha256": sha256, "worldId": world_id, "direction": "receive",
                                               "bytes": 0, "size": size, "state": "failed",
                                               "error": why}]
                        return Path(dest_dir) / sha256
                    inner.corrupt = True
                try:
                    return inner.fetch_file(world_id, peer, sha256, size, dest_dir)
                finally:
                    inner.corrupt = False
                    if len(fetched) > times:
                        Damaging.transfers = []

            def status(self):
                return {"transfers": list(Damaging.transfers) or inner.status()["transfers"]}

        self.pc_crew.transport = Damaging()
        return fetched

    def store_files(self):
        folder = self.pc_store.folder
        return sorted((p.name, p.stat().st_size) for p in folder.rglob("*") if p.is_file()) if folder.exists() else []

    def test_a_damaged_copy_is_fetched_once_more_from_the_start(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        for by_netd in (False, True):
            with self.subTest(by_netd=by_netd):
                fetched = self.damaging(1, by_netd=by_netd)
                got = []
                self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
                self.assertEqual(got, [(None, "fetched")])
                self.assertEqual(len(fetched), 2)                                   # once more, from byte 0
                self.assertEqual(self.pc_store.newest(WORLD_ID)["sha256"], latest["sha256"])
                steps = [s["step"] for s in self.pc_log.steps(WORLD_ID)]
                self.assertIn("retry", steps)
                self.assertEqual([p.name for p in (self.root / "pc" / "crew" / "pull").iterdir()], [])
                for item in self.pc_store.copies(WORLD_ID):                         # start again from nothing
                    (self.pc_store.folder / WORLD_ID / item["file"]).unlink()
                (self.pc_store.folder / WORLD_ID / "replica.json").unlink()

    def test_a_full_drive_is_said_as_this_pcs_own_and_changes_nothing(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        before = self.store_files()
        self.damaging(5, by_netd=True, why="disk write failed: There is not enough space on the disk.")
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
        self.assertIn("this PC’s drive. Check free space", got[0][0])   # it said the other PC didn't answer
        self.assertEqual(self.store_files(), before)

    def test_damaged_twice_stops_with_a_plain_reason_and_keeps_the_old_save(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        before = self.store_files()
        fetched = self.damaging(5)
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
        self.assertEqual(len(fetched), 2)                                           # never a third time
        self.assertIn("(code R24)", got[0][0])
        self.assertIn("Nothing changed on this PC", got[0][0])
        self.assertEqual(self.store_files(), before)                                # the old save untouched
        self.assertEqual([p.name for p in (self.root / "pc" / "crew" / "pull").iterdir()], [])
        self.assertIsNone(self.pc_crew.starting)

    def test_disk_full_while_keeping_it_says_so_and_keeps_the_old_save(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)

        def full(*args, **kwargs):
            raise OSError(28, "No space left on device")

        self.pc_store.accept = full
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
        self.assertIn("Check free space", got[0][0])
        self.assertIn("(code R25)", self.pc_log.steps(WORLD_ID)[-1]["detail"])
        self.assertEqual([item.name for item in (self.root / "pc" / "crew" / "pull").iterdir()], [])

    def test_a_background_look_with_nothing_sent_raises_no_alarm(self):
        latest = self.held()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a), request=False, quiet=True)
        self.assertEqual(got, [(None, "not_sent")])
        self.assertEqual(self.pc_crew.failed, {})
        self.assertEqual(self.pc_log.steps(WORLD_ID), [])
        self.assertEqual(self.network.shared["requests"], [])       # a background look never asks

    def test_a_save_nobody_offers_is_logged_once_and_then_hourly(self):
        latest = self.held()
        crew = self.pc_crew
        crew.remember(WORLD_ID, latest, "Laptop", online=True)
        now = [0.0]
        crew.now = lambda: now[0]
        with self.assertLogs("sharever_connect.crew_hosting", "INFO") as said:
            for moment in range(0, 2 * 60 * 60 + 1, 120):   # two hours of looks, one every two minutes
                now[0] = float(moment)
                crew.fetch_latest(WORLD_ID, latest, lambda *a: None, request=False, quiet=True)
        self.assertEqual(len([line for line in said.output if "code K10" in line]), 3)

    def test_the_send_at_save_and_stop_is_taken_by_a_pc_online_then(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a), request=False, quiet=True)
        self.assertEqual(got, [(None, "fetched")])
        self.assertEqual([s["step"] for s in self.pc_log.steps(WORLD_ID)],
                         ["receiving", "received", "verified", "ready"])


@_two_pcs()
class OnlineIsNoVerdictTests(_Base):
    """final8 two-PC test: both PCs were online, yet each said the other isn't. sharever.app's hostOnline is
    False also when that player appears offline, and an answer read minutes ago is old: neither stops a copy."""

    def setUp(self):
        super().setUp()
        self.pc_log = HandoverLog(self.root / "pc" / "log.json")
        self.pc_crew.log = self.pc_log

    def test_a_pc_shown_offline_that_sends_the_save_is_used_anyway(self):
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=False)   # e.g. the laptop's player appears offline
        self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1][1:], (None, None))              # claimed and started
        self.assertEqual(self.pc_store.newest(WORLD_ID)["sha256"], latest["sha256"])
        self.assertEqual(self.pc_crew.waiting, {})                        # "can't confirm…" cleared after the try

    def test_a_start_with_an_old_offline_answer_logs_and_fetches(self):
        """The laptop's case: Start here needs the PC's copy; sharever.app said offline minutes ago."""
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=False)
        later = self.pc_crew.now() + 600
        self.pc_crew.now = lambda: later                                      # that answer is 10 minutes old
        with self.assertLogs("sharever_connect", "INFO") as logs:
            self.pc_crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False,
                                    latest=latest)
        text = "\n".join(logs.output)
        self.assertIn("Start here: copy on this PC no", text)
        self.assertIn("online per sharever.app: False (600 s ago)", text)
        self.assertIn("trying over Sharever Network anyway", text)
        self.assertIn("Receive save ended: kept", text)
        self.assertIn("Start here ended: sharever.app accepted the start", text)
        self.assertEqual(self.answers[-1][1:], (None, None))
        self.assertEqual(self.pc_store.newest(WORLD_ID)["sha256"], latest["sha256"])

    def test_a_failed_start_card_always_has_a_reason_and_a_code(self):
        from sharever_connect.views.web_worlds import coded
        self.assertEqual(coded("", "copy"), "Connect couldn’t finish this start. (code S05)")
        self.assertEqual(coded("Disk full.", "weird"), "Disk full. (code S09)")
        self.assertEqual(coded("x (code R20)", "host_offline"), "x (code R20)")

    def test_while_it_tries_it_says_it_cant_confirm_and_tries_anyway(self):
        from sharever_connect.crew_hosting import unconfirmed_text
        latest = self.stop_with_final_save()
        self.sender.seed_tick()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=False)
        seen = []
        probe = self.pc_crew.transport.probe

        def looking(*args, **kwargs):
            seen.append(self.pc_crew.status(WORLD_ID))
            return probe(*args, **kwargs)

        self.pc_crew.transport.probe = looking
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
        self.assertEqual(seen[0], unconfirmed_text("Laptop"))
        self.assertEqual(got, [(None, "fetched")])

    def test_an_old_answer_counts_as_unknown(self):
        latest = self.stop_with_final_save()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=False)
        self.assertIs(self.pc_crew.online(WORLD_ID), False)
        from sharever_connect.crew_hosting import ONLINE_FRESH
        later = self.pc_crew.now() + ONLINE_FRESH + 1
        self.pc_crew.now = lambda: later
        self.assertIsNone(self.pc_crew.online(WORLD_ID))
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=True)
        self.assertIs(self.pc_crew.online(WORLD_ID), True)
        self.pc_crew.remember(WORLD_ID, latest, "Laptop")                  # missing (older site): unknown
        self.assertIsNone(self.pc_crew.online(WORLD_ID))

    def test_isnt_online_only_after_the_site_and_the_network_both_failed(self):
        latest = self.stop_with_final_save()
        self.network.files.clear()
        self.pc_crew.remember(WORLD_ID, latest, "Laptop", online=None)    # unknown and nobody sends it
        got = []
        self.pc_crew.fetch_latest(WORLD_ID, latest, lambda *a: got.append(a))
        self.assertNotIn("isn’t online", got[0][0])
        self.assertNotIn("(code R20)", got[0][0])

    def test_a_failure_from_before_a_restart_is_history_not_news(self):
        from sharever_connect.views.handover_panel import HandoverDialog
        old = HandoverLog(self.root / "pc" / "old.json", clock=lambda: 1000.0)
        old.note(WORLD_ID, "receiving", "From the laptop", side="crew")
        old.note(WORLD_ID, "failed", "The newest save is on the laptop, which isn’t online right now.")
        reopened = HandoverLog(self.root / "pc" / "old.json", clock=lambda: 5000.0)   # Connect started again
        self.assertTrue(reopened.earlier(WORLD_ID))
        reopened.note(WORLD_ID, "receiving", "From the laptop")
        self.assertFalse(reopened.earlier(WORLD_ID))


class CheckRestoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.store = ReplicaStore(self.root / "replicas")
        self.packages = []
        for epoch, content in ((4, b"older"), (5, b"newer")):
            source = World(KEY, "TheIsland", "Crew Island", str(self.root / f"h{epoch}"), has_verified_save=True,
                           studio=True, managed_epoch=epoch, session_name="Crew Island")
            write_saves(source, content)
            package = world_handoff.export_package(source, world_saves.take(source, "autosave")[0],
                                                   self.root / f"out{epoch}", world_id=WORLD_ID, host_epoch=epoch)
            self.packages.append(package)
            copy = self.root / f"copy{epoch}"
            shutil.copy(package.path, copy)
            self.store.accept(WORLD_ID, copy, package.sha256, package.size)
        self.crew = SimpleNamespace(store=self.store, sender=None, copy_for=self.store.newest,
                                    engine=SimpleNamespace(run=None))

    def latest(self, package):
        return {"sha256": package.sha256, "sizeBytes": package.size}

    def test_up_to_date_older_damaged_missing(self):
        older, newer = self.packages
        self.assertEqual(save_tools.check_save(self.crew, WORLD_ID, self.latest(newer)).state, "up_to_date")
        later = dict(self.latest(newer), sha256="f" * 64)
        self.assertEqual(save_tools.check_save(self.crew, WORLD_ID, later).state, "older")
        path = self.store.newest(WORLD_ID)["path"]
        data = bytearray(path.read_bytes())
        data[-10] ^= 0xFF
        path.write_bytes(bytes(data))
        verdict = save_tools.check_save(self.crew, WORLD_ID, self.latest(newer))
        self.assertEqual((verdict.state, verdict.code), ("damaged", "C04"))
        empty = SimpleNamespace(store=ReplicaStore(self.root / "none"), sender=None,
                                copy_for=ReplicaStore(self.root / "none").newest)
        self.assertEqual(save_tools.check_save(empty, WORLD_ID, self.latest(newer)).state, "missing")
        self.assertEqual(save_tools.check_save(self.crew, WORLD_ID, None).state, "unknown")

    def test_restore_only_a_kept_copy_that_is_the_latest_save(self):
        older, newer = self.packages
        self.assertIsNone(save_tools.restorable(self.crew, WORLD_ID, self.latest(newer)))   # newest is it already
        self.assertIsNone(save_tools.restorable(self.crew, WORLD_ID, None))
        item = save_tools.restorable(self.crew, WORLD_ID, self.latest(older))
        self.assertEqual(item["sha256"], older.sha256)
        before = sorted(p.name for p in (self.store.folder / WORLD_ID).iterdir())
        ok, text, code = save_tools.restore(self.crew, WORLD_ID, self.latest(older))
        self.assertEqual((ok, code), (True, "C12"))
        self.assertEqual(self.store.newest(WORLD_ID)["sha256"], older.sha256)
        after = sorted(p.name for p in (self.store.folder / WORLD_ID).iterdir())
        self.assertEqual(before, after)                     # nothing deleted

    def test_a_damaged_copy_is_never_restored(self):
        older, newer = self.packages
        path = self.store.folder / WORLD_ID / self.store.copies(WORLD_ID)[1]["file"]
        data = bytearray(path.read_bytes())
        data[-10] ^= 0xFF
        path.write_bytes(bytes(data))
        ok, text, code = save_tools.restore(self.crew, WORLD_ID, self.latest(older))
        self.assertEqual((ok, code), (False, "C11"))
        self.assertEqual(self.store.newest(WORLD_ID)["sha256"], newer.sha256)


@_two_pcs()
class ResetTests(_Base):
    def setUp(self):
        super().setUp()
        self.host_log = HandoverLog(self.root / "laptop" / "log.json")
        self.sender.log = self.host_log
        self.host_crew.log = self.host_log

    def files(self):
        return sorted((p.relative_to(self.root), p.stat().st_size) for p in self.root.rglob("*")
                      if p.is_file() and p.suffix != ".json")

    def test_reset_status_refuses_a_running_world(self):
        self.host_engine.run = SimpleNamespace(world=KEY)
        ok, text, code = save_tools.reset_world(self.host_crew, WORLD_ID)
        self.assertEqual((ok, code), (False, "X01"))
        self.assertIn("Save and stop it first", text)
        ok, text, code = save_tools.reset_all(self.host_crew)
        self.assertEqual((ok, code), (False, "X11"))

    def test_reset_status_clears_stuck_state_and_touches_no_save(self):
        latest = self.stop_with_final_save()
        self.sender.send_to(WORLD_ID, ("peer",))
        self.network.fail = True
        self.sender.seed_tick()
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "held")   # the send at stop: calm (F1)
        self.assertEqual(self.sender.send_to(WORLD_ID, ("peer",)), "")
        self.sender.seed_tick()
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "failed")
        self.host_crew.failed[WORLD_ID] = "stale words"
        self.host_crew.waiting[WORLD_ID] = "Waiting…"
        before = self.files()
        refreshed = []
        worker = SimpleNamespace(not_before={"commands/reconcile": 10 ** 9}, pending=0)
        ok, text, code = save_tools.reset_world(self.host_crew, WORLD_ID, worker=worker,
                                                refresh=lambda: refreshed.append(True))
        self.assertEqual((ok, code), (True, "X00"))
        self.assertEqual(self.host_crew.failed, {})
        self.assertEqual(self.host_crew.waiting, {})
        self.assertEqual(self.host_log.steps(WORLD_ID), [])
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "held")          # still held, not failed
        self.assertEqual(self.sender.latest[WORLD_ID]["sha256"], latest["sha256"])
        self.assertEqual(self.files(), before)                                  # no save, backup or package touched
        self.assertNotIn("commands/reconcile", worker.not_before)              # sharever.app is asked now
        self.assertEqual(refreshed, [True])                                     # read again

    def test_reset_connect_state_resets_every_world_and_restarts_the_network(self):
        self.stop_with_final_save()
        self.sender.seed_tick()
        self.host_crew.failed["other"] = "stale"
        restarted = []
        link = SimpleNamespace(copy_sessions=[WORLD_ID], end_copy=lambda world: link.copy_sessions.remove(world)
                               if world in link.copy_sessions else None, restart=lambda: restarted.append(True))
        before = self.files()
        ok, text, code = save_tools.reset_all(self.host_crew, link=link)
        self.assertEqual((ok, code), (True, "X10"))
        self.assertEqual(restarted, [True])
        self.assertEqual(self.host_crew.failed, {})
        self.assertEqual(self.files(), before)


class MenuTests(unittest.TestCase):
    """Worlds → More shows only what fits on this PC, and nothing that would collide with a copy under way."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def crew(self, *, holds=False, starting=None, sending=None):
        sender = SimpleNamespace(latest={WORLD_ID: {"sha256": "a" * 64}} if holds else {},
                                 package_for=lambda w, sha: Path(__file__) if holds else None,
                                 _gone=lambda w: False, sending=lambda w: sending)
        return SimpleNamespace(sender=sender, starting=starting, known={}, engine=SimpleNamespace(run=None),
                               has_save=lambda w, sha: False, store=SimpleNamespace(copies=lambda w: []))

    def menu(self, crew, can_get=True):
        from PySide6.QtWidgets import QMenu
        from sharever_connect.views.save_menu import add_save_actions
        page = SimpleNamespace(ctx=SimpleNamespace(crew=crew), web=SimpleNamespace(can_get_latest=lambda w: can_get))
        menu = QMenu()
        add_save_actions(menu, page, {"worldId": WORLD_ID, "crewName": "Crew"}, "Crew Island")
        return {a.text(): a.isEnabled() for a in menu.actions() if a.text()}

    def test_the_pc_with_the_save_sends_and_the_others_get(self):
        self.assertEqual(self.menu(self.crew(holds=True)),
                         {"Send save to…": True, "Check save": True, "Reset status…": True})
        self.assertEqual(self.menu(self.crew()),
                         {"Get newest save": True, "Check save": True, "Reset status…": True})

    def test_while_a_copy_runs_only_cancel_and_reset_are_offered(self):
        items = self.menu(self.crew(starting=WORLD_ID))
        self.assertEqual(items, {"Cancel the copy": True, "Get newest save": False, "Check save": False,
                                 "Reset status…": True})
        items = self.menu(self.crew(holds=True, sending="sending"))
        self.assertFalse(items["Send save to…"])
        self.assertIn("Cancel the copy", items)

    def test_send_save_lists_connected_pcs_that_may_host(self):
        from sharever_connect.views.send_save import choices
        members = [{"deviceId": "b", "name": "zed", "connected": True},
                   {"deviceId": "a", "name": "Anna", "connected": True, "mayHost": True},
                   {"deviceId": "c", "name": "Off", "connected": False},
                   {"deviceId": "d", "name": "Guest", "connected": True, "mayHost": False}]
        self.assertEqual([m["deviceId"] for m in choices(members)], ["a", "b"])


class EventLogTests(unittest.TestCase):
    def test_every_send_step_is_logged_with_one_correlation_id(self):
        import logging
        from sharever_connect import event_log
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        records = []
        handler = logging.Handler()
        handler.emit = lambda record: records.append((record.getMessage(), event_log.current().get("corr")))
        logger = logging.getLogger("sharever_connect")
        logger.addHandler(handler)
        old = logger.level
        logger.setLevel(logging.INFO)
        self.addCleanup(lambda: (logger.removeHandler(handler), logger.setLevel(old)))
        from sharever_connect.replication import ReplicaSender
        path = folder / "w.sharever-world"
        path.write_bytes(b"save")
        digest, size = world_handoff.file_digest(path)
        transport = MemoryTransport()
        engine = SimpleNamespace(run=None, worlds={}, _epoch_retired=lambda *a: False, web_deleted=lambda w: False)
        sender = ReplicaSender(engine, transport, folder / "out", lambda work, done: done(*_run(work)))
        sender.latest[WORLD_ID] = {"sha256": digest, "sizeBytes": size, "hostEpoch": 2, "savedAt": None}
        sender.package_for = lambda world_id, sha: path
        self.assertEqual(sender.send_to(WORLD_ID, ("peer",)), "")
        sender.seed_tick()
        lines = [(m, c) for m, c in records if "Send save" in m or "offered" in m]
        self.assertGreaterEqual(len(lines), 3)
        corrs = {c for _, c in lines}
        self.assertEqual(len(corrs), 1)
        self.assertIsNotNone(corrs.pop())


def _run(work):
    try:
        return work(), None
    except Exception as error:   # noqa: BLE001
        return None, error


if __name__ == "__main__":
    unittest.main()


class NetworkRowTests(unittest.TestCase):
    """Diagnostics: one Sharever Network row from the engine itself, with a code when it isn't right."""

    def ctx(self, supervisor):
        from types import SimpleNamespace as NS
        link = NS(supervisor=supervisor)
        return NS(crew=NS(sender=NS(transport=NS(link=link))))

    def sup(self, state, status=None, error=None, recoveries=()):
        from types import SimpleNamespace as NS
        return NS(state=state, error=error, recoveries=list(recoveries), status=lambda: status or {})

    def test_rows(self):
        from sharever_connect.views.diagnostics import network_check
        self.assertIn("Not running now", network_check(self.ctx(None))[1])
        row = network_check(self.ctx(self.sup("running", {"version": "0.4.8", "api": 3})))
        self.assertEqual(row, ("Sharever Network", "Running · 0.4.8", "success"))
        row = network_check(self.ctx(self.sup("running", {"version": "0.4.8", "api": 2})))
        self.assertIn("(code N03)", row[1])
        self.assertEqual(row[2], "warning")
        row = network_check(self.ctx(self.sup("error", error="sharever-netd stopped at start (exit code 2): "
                                                            "Error: transfer folder X: denied (code N01)")))
        self.assertIn("exit code 2", row[1])
        self.assertEqual(row[1].count("(code N01)"), 1)
        row = network_check(self.ctx(self.sup("running", {"version": "0.4.8", "api": 3},
                                              recoveries=["Replaced an older Sharever Network (code N02)"])))
        self.assertIn("code N02", row[1])
        self.assertIsNone(network_check(object()))


class ListNeverStopsTests(unittest.TestCase):
    """A worlds/list answer that never comes must not stop the list (and who is online) for good."""

    def test_a_lost_answer_is_given_up_after_the_deadline(self):
        from unittest import mock
        from types import SimpleNamespace as NS
        from sharever_connect.views import web_worlds as ww
        calls = []
        model = ww.WebWorlds.__new__(ww.WebWorlds)
        model.ctx = NS(social=NS(available=True, parity=True,
                                 call=lambda path, body, done, what: calls.append(done) or True))
        model.loading, model.loaded_at, model.worlds, model.starting = False, 0.0, [], set()
        model.changed, model.learned, model.made = NS(emit=lambda: None), {}, {}
        now = [1000.0]
        with mock.patch.object(ww.time, "monotonic", lambda: now[0]):
            self.assertTrue(model.load())
            self.assertFalse(model.load())             # still waiting: no second read
            now[0] += ww.LOAD_DEADLINE + 1
            with self.assertLogs("sharever_connect", "WARNING"):
                model.refresh(load=True)
            self.assertEqual(len(calls), 2)            # read again
            calls[0]({"worlds": []}, None, None)       # the lost answer turns up late: ignored
            self.assertTrue(model.loading)


class SelfCheckTests(unittest.TestCase):
    """Nothing stays stuck: the self-check runs every 30 s and sets right what it finds, logged with a code."""

    def test_rounds_recoveries_and_the_diagnostics_line(self):
        from sharever_connect import watchdog as wd
        now = [100.0]
        dog = wd.Watchdog(clock=lambda: 1_700_000_000.0, monotonic=lambda: now[0])
        dog.add("broken", lambda: 1 / 0)                     # a broken check never stops the others
        dog.add("fixer", lambda: [("W99", "Fixed a thing")])
        self.assertEqual(dog.line()[2], "success")
        with self.assertLogs("sharever_connect", "WARNING") as logs:
            found = dog.tick()
        self.assertEqual([r.code for r in found], ["W99"])
        self.assertIn("Fixed a thing (code W99)", "\n".join(logs.output))
        self.assertEqual(dog.tick(), [])                     # not due yet
        now[0] += wd.INTERVAL
        with self.assertLogs("sharever_connect", "WARNING"):
            self.assertEqual(len(dog.tick()), 1)
        self.assertIn("(code W99)", dog.line()[1])

    def test_a_copy_with_no_progress_is_ended_and_progress_keeps_it(self):
        from types import SimpleNamespace as NS
        from sharever_connect import watchdog as wd
        now = [0.0]
        ended = []
        crew = NS(starting="w1", pulling=("w1", 0.1), waiting={}, cancel=lambda w: ended.append(w) or True)
        check = wd.crew_check(lambda: crew, monotonic=lambda: now[0])
        self.assertEqual(list(check()), [])
        now[0] += wd.COPY_STALL - 1
        crew.pulling = ("w1", 0.5)                            # progress: the clock starts again
        self.assertEqual(list(check()), [])
        now[0] += wd.COPY_STALL - 1
        self.assertEqual(list(check()), [])
        now[0] += 2
        self.assertEqual(list(check()), [])                    # asked to stop (F4: "Ended" once it has)
        self.assertEqual(ended, ["w1"])
        crew.starting = None
        self.assertEqual([c for c, _ in check()], ["W02"])

    def test_an_older_netd_answering_is_replaced(self):
        from types import SimpleNamespace as NS
        from sharever_connect import watchdog as wd
        restarts = []
        link = NS(supervisor=NS(state="running", _last_status={"version": "0.4.8", "api": 2}),
                  restart=lambda: restarts.append(1))
        self.assertEqual([c for c, _ in wd.network_check(lambda: link)()], ["W01"])
        link.supervisor._last_status = {"version": "0.4.8", "api": 3}
        self.assertEqual(list(wd.network_check(lambda: link)()), [])
        self.assertEqual(restarts, [1])

    def test_a_setup_that_never_ends_is_given_up(self):
        import inspect
        from sharever_connect import preparation_io
        source = inspect.getsource(preparation_io.run_setup)
        self.assertNotIn("0xFFFFFFFF", source)               # no infinite wait on an elevated process
        self.assertIn("(code P01)", source)


class TruthfulResetTests(unittest.TestCase):
    """Reset says exactly what it did; Recent activity speaks plainly; a reset never hides a real offer."""

    def crew(self):
        from types import SimpleNamespace as NS
        return NS(engine=NS(run=None), sender=NS(seeds={}), failed={}, waiting={}, log=None, starting=None)

    def link(self, state, wanted):
        from types import SimpleNamespace as NS
        calls = []
        return NS(supervisor=NS(state=state) if state else None, copy_sessions=[], _wanted=lambda: wanted,
                  restart=lambda: calls.append("restart"), end_copy=lambda w: None, calls=calls)

    def test_it_says_whether_the_network_runs(self):
        from sharever_connect import save_tools
        ok, text, code = save_tools.reset_all(self.crew(), link=self.link(None, {}))
        self.assertEqual(code, "X10")
        self.assertIn("wasn’t running; it starts when", text)
        self.assertNotIn("started anew", text)
        ok, text, _ = save_tools.reset_all(self.crew(), link=self.link("running", {}))
        self.assertIn("was stopped; it starts again when", text)
        ok, text, _ = save_tools.reset_all(self.crew(), link=self.link("running", {"w": 1}))
        self.assertIn("was stopped and is starting again", text)
        self.assertIn("No copy state needed clearing", text)

    def test_recent_activity_is_plain_and_collapses_repeats(self):
        import json, tempfile
        from pathlib import Path
        from sharever_connect.views.diagnostics import recent_events
        lines = [{"at": "2026-12-11T08:39:00+00:00", "event": "network_backend", "code": "network"}] * 4 + [
            {"at": "2026-12-11T08:40:00+00:00", "event": "network_backend", "code": "ok"},
            {"at": "2026-12-11T09:13:00+00:00", "event": "connect_reset", "code": "X10"},
            {"at": "2026-12-11T09:14:00+00:00", "event": "something_new"}]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "connect.jsonl"
            path.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
            texts = [text for _, text, _ in recent_events(path, 20)]
        self.assertEqual(texts[0], "Connect noted something (details in the logs folder)")
        self.assertEqual(texts[1], "Reset Connect: done (code X10)")
        self.assertEqual(texts[2], "Sharever Network: connected to Sharever")
        self.assertEqual(texts[3], "Sharever Network: couldn’t reach Sharever (code network) ×4")
        self.assertFalse(any("_" in text for text in texts))

    def test_a_reset_records_itself(self):
        import tempfile
        from pathlib import Path
        from sharever_connect.local import Diagnostics, Event
        from sharever_connect.views.diagnostics import recent_events
        with tempfile.TemporaryDirectory() as folder:
            log = Diagnostics(Path(folder) / "connect.jsonl")
            log.record(Event.RESET, code="X10")
            log.sink.flush()
            texts = [text for _, text, _ in recent_events(Path(log.sink.baseFilename))]
            log.sink.close()
        self.assertEqual(texts, ["Reset Connect: done (code X10)"])

    def test_after_a_reset_an_offered_save_still_shows(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace as NS
        from sharever_connect.views.diagnostics import handover_check
        with tempfile.TemporaryDirectory() as folder:
            log = HandoverLog(Path(folder) / "log.json")
            log.note("w5", "offered", "To the crew", side="host", title="test5")
            log.forget("w5")                                  # what Reset does to the steps
            crew = NS(available=True, log=log, reports=None, sender=NS(seeds={"w5": NS(state="sent")}))
            self.assertEqual(handover_check(NS(crew=crew)),
                             ("Save copies", "test5 – offered, waiting for a crew PC to take it", "neutral"))


class CopyIsNotAVisitTests(unittest.TestCase):
    """final9 PC: a save offer's network session showed on Home as "Visiting a friend's world", and
    Leave world did nothing. A copy session is never a visit; Leave always does something and says so."""

    def link(self):
        from sharever_connect.network_link import NetworkLink
        published = []
        link = NetworkLink(lambda refresh: None, publish=published.append)
        link._apply = lambda: None
        self.addCleanup(lambda: link.reader.shutdown(wait=True))
        return link, published

    def test_a_copy_session_is_not_a_visit(self):
        from sharever_connect.network_link import NetworkStatus, WorldNetwork
        link, _ = self.link()
        status = NetworkStatus(state="running", worlds=(WorldNetwork(world="w5", role="guest"),))
        marked = link._mark_copies(status)
        self.assertIsNone(marked.guest)                      # nothing on Home
        self.assertTrue(marked.worlds[0].copy)
        link.guest_session = ("w9", (7777,), None)           # a real visit next to the copy
        both = link._mark_copies(NetworkStatus(state="running", worlds=(
            WorldNetwork(world="w5", role="guest"), WorldNetwork(world="w9", role="guest"))))
        self.assertEqual(both.guest.world, "w9")

    def test_leave_always_ends_the_visit_and_the_card(self):
        from sharever_connect.network_link import NetworkStatus, WorldNetwork
        link, published = self.link()
        link.guest_session = ("w9", (7777,), None)
        link.status = NetworkStatus(state="running", worlds=(WorldNetwork(world="w9", role="guest"),))
        self.assertTrue(link.leave())
        self.assertIsNone(published[-1].guest)
        self.assertFalse(link.leave())                       # nothing to leave: says so (V01), no error

    def test_the_self_check_clears_a_visit_card_with_no_visit(self):
        from sharever_connect import watchdog as wd
        from sharever_connect.network_link import NetworkStatus, WorldNetwork
        link, published = self.link()
        shown = NetworkStatus(state="running", worlds=(WorldNetwork(world="w5", role="guest"),))
        self.assertEqual([c for c, _ in wd.visit_check(lambda: link, lambda: shown)()], ["W03"])
        self.assertIsNone(published[-1].guest)
        self.assertEqual(list(wd.visit_check(lambda: link, lambda: published[-1])()), [])


class DiagnosticsHeaderTests(unittest.TestCase):
    """final9 PC: "9 of 11 checks look good" read like two failures; they were information rows."""

    def test_information_rows_are_not_checks(self):
        from sharever_connect.views.diagnostics import MARKS, summary_text
        rows = [("Sign-in", "OK", "success"), ("Private world", "Off", "neutral"), ("Save copies", "x", "neutral")]
        self.assertEqual(summary_text(rows), "All checks look good.")
        self.assertEqual(MARKS["neutral"], "i")
        rows.append(("Sharever Network", "Not running", "warning"))
        self.assertEqual(summary_text(rows), "1 needs attention: Sharever Network.")

    def test_every_offered_world_is_named_on_its_own_line(self):
        from types import SimpleNamespace as NS
        from sharever_connect.views.diagnostics import handover_check
        log = NS(worlds={}, live={}, title=lambda w: {"w5": "test5"}.get(w), last=lambda w: None)
        engine = NS(worlds={"00000000000000000000000000000003": NS(title="Test3")})
        crew = NS(available=True, log=log, reports=None, engine=engine,
                  store=NS(newest=lambda w: None),
                  sender=NS(seeds={"w5": NS(state="held"), "00000000-0000-0000-0000-000000000003": NS(state="held")}))
        title, detail, tone = handover_check(NS(crew=crew))
        self.assertEqual(detail.splitlines(), ["Test3 – newest save is on this PC; sent when a crew PC asks",
                                               "test5 – newest save is on this PC; sent when a crew PC asks"])
        self.assertNotIn("more)", detail)
        self.assertEqual(tone, "neutral")


class RefreshFeedbackTests(unittest.TestCase):
    """A Refresh click shows that it works: Refreshing… (at least 400 ms), then Updated just now or why not."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make(self):
        from PySide6.QtWidgets import QPushButton
        from sharever_connect.views.refresh_feedback import RefreshFeedback
        self.now = [0.0]
        self.button = QPushButton("Refresh")
        feedback = RefreshFeedback(self.button, clock=lambda: self.now[0])
        self.addCleanup(feedback.timer.stop)
        self.addCleanup(self.button.deleteLater)
        return feedback

    def test_busy_then_updated_then_normal(self):
        feedback = self.make()
        self.assertTrue(feedback.start(lambda: True))
        self.assertEqual(self.button.text(), "Refreshing…")
        self.assertFalse(self.button.isEnabled())
        self.assertFalse(feedback.start(lambda: True))            # a second click does nothing
        feedback.finish(None)                                      # answered at once: stays ≥400 ms
        self.assertEqual(self.button.text(), "Refreshing…")
        self.assertTrue(0 < feedback.timer.remainingTime() <= 400)
        feedback._step()
        self.assertEqual(self.button.text(), "Updated just now")
        self.assertTrue(self.button.isEnabled())
        feedback._step()
        self.assertEqual(self.button.text(), "Refresh")

    def test_a_failure_says_why_with_a_code(self):
        feedback = self.make()
        feedback.start(lambda: True)
        self.now[0] = 1.0
        feedback.finish("Couldn’t reach Sharever.")
        self.assertEqual(self.button.text(), "Couldn’t refresh: Couldn’t reach Sharever (code L01)")

    def test_no_answer_ends_with_a_reason(self):
        feedback = self.make()
        feedback.start(lambda: True)
        self.now[0] = 61.0
        feedback._step()                                            # the 60 s limit
        self.assertIn("didn’t answer in time (code L01)", self.button.text())
        self.assertTrue(self.button.isEnabled())

    def test_finished_inside_the_click(self):
        feedback = self.make()
        feedback.start(lambda: feedback.finish(None) or True)
        self.assertTrue(0 < feedback.timer.remainingTime() <= 400)   # not overwritten by the 60 s limit


class HeldSavesShareSlotsTests(unittest.TestCase):
    """K1 (0.4.9 review): every stopped world's held save kept a Sharever Network slot for good; with four
    of them nothing else fit (hosting, a copy, a fifth world's send)."""

    def link(self):
        from sharever_connect.network_link import NetworkLink
        link = NetworkLink(lambda refresh: None)
        link._apply = lambda: None
        self.addCleanup(lambda: link.reader.shutdown(wait=True))
        return link

    def test_six_held_saves_never_block_hosting_or_a_copy(self):
        from unittest import mock
        from sharever_connect import network_link as nl
        link = self.link()
        with mock.patch.object(nl.time, "monotonic", lambda: 0.0):
            for n in range(6):
                link.copy_world(f"held{n}", held=True)
            self.assertEqual(len(link._wanted()), nl.MAX_SESSIONS)   # four held at a time
            link.host_session = ("mine", (7777, 7778, 27015))
            self.assertTrue(link.copy_world("incoming"))               # a real copy still fits
            wanted = link._wanted()
            self.assertIn("mine", wanted)
            self.assertIn("incoming", wanted)
            self.assertEqual(len(wanted), nl.MAX_SESSIONS)
            self.assertEqual(sum(w.startswith("held") for w in wanted), 2)

    def test_every_held_save_gets_its_turn(self):
        from unittest import mock
        from sharever_connect import network_link as nl
        link = self.link()
        now = [0.0]
        seen = set()
        with mock.patch.object(nl.time, "monotonic", lambda: now[0]):
            for n in range(6):
                link.copy_world(f"held{n}", held=True)
            for _ in range(3):
                seen |= set(link._wanted())
                now[0] += nl.HOLD_TURN
        self.assertEqual(seen, {f"held{n}" for n in range(6)})
        from sharever_connect.crew_hosting import REQUEST_WAIT
        self.assertGreaterEqual(REQUEST_WAIT, 3 * nl.HOLD_TURN)      # a request outlasts the turns

    def test_a_held_save_asked_for_becomes_a_real_copy(self):
        link = self.link()
        link.copy_world("w5", held=True)
        self.assertIn("w5", link.held)
        link.copy_world("w5")
        self.assertNotIn("w5", link.held)
        link.end_copy("w5")
        self.assertEqual(link.copy_sessions, [])


class ReceiverLooksEveryRoundTests(unittest.TestCase):
    """K2 (0.4.9 review): a "Send save to…" only arrived when the save was under 12 minutes old and the
    sender showed online. Each round now asks whether a PC sends the save here, nothing more."""

    def run_round(self, saved_at, online):
        from types import SimpleNamespace as NS
        from sharever_connect.views.web_worlds import WebWorlds
        calls = []

        class Social:
            available = parity = True

            def call(self, path, body, callback, action):
                callback({"snapshots": [{"snapshotId": "1", "role": "source", "sha256": "ab" * 32,
                                         "sizeBytes": 5, "hostEpoch": 2, "createdAt": saved_at}]}, None, None)
                return True

        class Crew:
            available = can_pull = True
            starting = None

            def has_save(self, world_id, sha256):
                return False

            def fetch_latest(self, world_id, latest, done, **how):
                calls.append((world_id, how))
                done(None, "no_peer")
                return True

        ctx = NS(social=Social(), crew=Crew(), hosting=None, preparation=None)
        from PySide6.QtWidgets import QApplication, QWidget
        self.app = QApplication.instance() or QApplication([])
        host = QWidget()
        self.addCleanup(host.deleteLater)
        web = WebWorlds(ctx, host)
        web.worlds = [{"worldId": "w1", "status": "stopped", "crewName": "Crew", "hostDeviceId": "d",
                       "role": "player", "hostOnline": online}]
        web.sync_copies()
        return calls

    def test_an_old_save_from_a_pc_shown_offline_is_still_looked_for(self):
        calls = self.run_round("2026-12-01T10:00:00+00:00", False)
        self.assertEqual(calls, [("w1", {"request": False, "quiet": True})])   # asks nobody, alarms nobody

    def test_a_look_never_takes_a_slot_from_anything_else(self):
        import inspect
        from sharever_connect import crew_hosting
        source = inspect.getsource(crew_hosting.CrewHosting._pull_steps)
        self.assertIn("held=True) if not request", source)


class TruthfulStopTests(unittest.TestCase):
    """F4 (0.4.9 review): a stop that was only asked for is never reported as done."""

    def test_w02_says_ended_only_once_the_copy_ended(self):
        from types import SimpleNamespace as NS
        from sharever_connect.watchdog import COPY_STALL, crew_check
        now = [0.0]
        crew = NS(starting="w1", pulling=None, waiting={}, cancelled=set())
        crew.cancel = lambda world: crew.cancelled.add(world) or True
        check = crew_check(lambda: crew, monotonic=lambda: now[0])
        self.assertEqual(list(check()), [])
        now[0] += COPY_STALL + 1
        self.assertEqual(list(check()), [])          # asked to stop: not "Ended" yet
        self.assertEqual(crew.cancelled, {"w1"})
        self.assertEqual(list(check()), [])          # still stopping
        crew.starting = None
        self.assertEqual([code for code, _ in check()], ["W02"])

    def test_a_copy_that_never_stops_says_so(self):
        from types import SimpleNamespace as NS
        from sharever_connect.watchdog import COPY_STALL, crew_check
        now = [0.0]
        crew = NS(starting="w1", pulling=None, waiting={}, cancel=lambda world: True)
        check = crew_check(lambda: crew, monotonic=lambda: now[0])
        list(check())
        now[0] += COPY_STALL + 1
        list(check())
        now[0] += COPY_STALL + 1
        self.assertEqual([code for code, _ in check()], ["W04"])

    def test_stuck_busy_flags_are_freed(self):
        from types import SimpleNamespace as NS
        from sharever_connect.watchdog import BUSY_STALL, busy_check
        now = [0.0]
        sender, reports = NS(busy=True), NS(sending=True)
        drawn = []
        web = NS(starting={"w1"}, ctx=NS(crew=NS(starting=None)), draw=lambda: drawn.append(1))
        check = busy_check(lambda: sender, lambda: reports, lambda: web, monotonic=lambda: now[0])
        self.assertEqual(list(check()), [])
        now[0] += BUSY_STALL + 1
        self.assertEqual([code for code, _ in check()], ["W05", "W06", "W07"])
        self.assertEqual((sender.busy, reports.sending, web.starting, drawn), (False, False, set(), [1]))

    def test_a_start_still_running_is_left_alone(self):
        from types import SimpleNamespace as NS
        from sharever_connect.watchdog import BUSY_STALL, busy_check
        now = [0.0]
        web = NS(starting={"w1"}, ctx=NS(crew=NS(starting="w1")), draw=lambda: None)
        check = busy_check(lambda: None, lambda: None, lambda: web, monotonic=lambda: now[0])
        list(check())
        now[0] += BUSY_STALL + 1
        self.assertEqual(list(check()), [])
        self.assertEqual(web.starting, {"w1"})


class MemoryPrecheckTests(unittest.TestCase):
    """0.4.9 laptop (8 GB, 1.2 GB free): Start asks first, calmly, with the numbers."""

    def test_little_free_memory_asks_with_numbers(self):
        from types import SimpleNamespace as NS
        from sharever_connect.ark_hosting import memory_precheck
        gib = 2 ** 30
        title, words = memory_precheck(NS(total=8 * gib, available=int(1.2 * gib)))
        self.assertEqual(title, "Little free memory for ARK")
        self.assertIn("1.2 GB of memory free (of 8 GB)", words)
        self.assertIn("about 6 GB", words)
        self.assertIsNone(memory_precheck(NS(total=32 * gib, available=20 * gib)))

    def test_start_here_waits_when_the_player_says_so(self):
        from unittest import mock
        from tests.test_social import QtCase  # noqa: F401  (a QApplication)
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        from sharever_connect.views import web_worlds
        web = mock.MagicMock()
        web.social = object()
        web.starting = set()
        world = {"worldId": "w1", "name": "Test"}
        with mock.patch.object(web_worlds, "start_plan", return_value=("here", "")), \
                mock.patch("sharever_connect.ark_hosting.memory_precheck", return_value=("t", "w")), \
                mock.patch.object(web_worlds, "confirm", return_value=False) as asked:
            web_worlds.WebWorlds.start(web, world)
        asked.assert_called_once()
        self.assertEqual(asked.call_args.args[3], "Start anyway")
        self.assertEqual(web.starting, set())                 # nothing started

    def test_loading_logs_free_memory_every_minute(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        from sharever_connect import ark_hosting
        host = NS(_memory_logged=None)
        run = NS(started=100.0)
        now = [1000.0]
        with mock.patch.object(ark_hosting.time, "monotonic", lambda: now[0]), \
                mock.patch.object(ark_hosting, "memory_gib", return_value=(8.0, 1.2)), \
                self.assertLogs("sharever_connect.ark_hosting", "INFO") as logs:
            for step in (0, 30, 61):
                now[0] = 1000.0 + step
                ark_hosting.ArkHosting._log_memory(host, run)
        self.assertEqual(len(logs.output), 2)
        self.assertIn("1.2 GB of 8 GB memory free", logs.output[0])


class SlowLoadNeverEndedTests(unittest.TestCase):
    """0.4.9 laptop: a start that is slow but still loading is never ended, and every end is logged."""

    def make(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        from sharever_connect.ark_hosting import ArkHosting, Ports, Run
        from sharever_connect.ark_worlds import World
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        world = World("a" * 32, "TheIsland", "The Island", str(root / "install"))
        host = ArkHosting(root / "host.json", lambda *_: None)
        host.worlds[world.key] = world
        run = Run(world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0,
                  log=False, ready=False)
        host._write(run=run)
        process = Mock(pid=481)
        process.cpu_times.return_value = (10.0, 2.0)
        process.memory_info.return_value = NS(rss=200 * 2 ** 20, num_page_faults=1000)
        process.io_counters.return_value = NS(read_bytes=0, write_bytes=0, other_bytes=0)
        return host, run, world, process

    def test_disk_reads_or_paging_count_as_progress(self):
        from types import SimpleNamespace as NS
        from sharever_connect.ark_hosting import STALL_SECONDS
        host, run, world, process = self.make()
        self.assertFalse(host._stalled(run, world, process, now=0))
        process.io_counters.return_value = NS(read_bytes=200 * 2 ** 20, write_bytes=0, other_bytes=0)
        self.assertFalse(host._stalled(run, world, process, now=STALL_SECONDS))     # read from disk: progress
        process.memory_info.return_value = NS(rss=200 * 2 ** 20, num_page_faults=900_000)
        self.assertFalse(host._stalled(run, world, process, now=2 * STALL_SECONDS))  # paging: progress
        self.assertTrue(host._stalled(run, world, process, now=3 * STALL_SECONDS + 1))  # nothing at all

    def test_the_start_wait_sees_progress(self):
        from sharever_connect.command_execution import loading_progress
        from sharever_connect.ark_hosting import STALL_SECONDS
        host, run, world, process = self.make()
        host._stalled(run, world, process, now=100)
        self.assertTrue(loading_progress(host, now=100 + STALL_SECONDS - 1))
        self.assertFalse(loading_progress(host, now=100 + STALL_SECONDS))

    def test_every_end_is_logged_with_a_code(self):
        from sharever_connect.ark_hosting import STALLED
        host, run, world, process = self.make()
        with self.assertLogs("sharever_connect.ark_hosting", "WARNING") as logs:
            host._stop_loading(world, run, process, STALLED)
        self.assertIn("code H01", logs.output[0])


class FailedStartBadgeTests(unittest.TestCase):
    """0.4.9: a world whose last start failed on another PC isn't a red "Needs attention" with no reason."""

    def test_a_failed_start_with_nothing_running_is_a_calm_stopped_that_says_why(self):
        from sharever_connect.views.web_worlds import STATUS_TONES, effective, pill_text
        world = effective({"worldId": "w", "status": "error",
                           "lastStartFailure": {"name": "Laptop", "step": "world.start"}})
        self.assertEqual(world["status"], "stopped")
        self.assertEqual(pill_text(world), "Stopped")
        self.assertEqual(STATUS_TONES.get(world["status"], "neutral"), "neutral")
        self.assertEqual(world["statusNote"], "Last start didn’t finish on Laptop (starting the server). Nothing "
                                              "is running now; press Start to try again.")
        plain = effective({"worldId": "w", "status": "needs_attention"})
        self.assertIn("press Start to try again", plain["statusNote"])

    def test_it_clears_itself_and_a_held_start_stays_a_held_start(self):
        from sharever_connect.views.web_worlds import effective
        self.assertNotIn("statusNote", effective({"worldId": "w", "status": "stopped"}))   # condition gone
        held = effective({"worldId": "w", "status": "error", "startLock": {"reason": "unfinished_start"}})
        self.assertEqual(held["status"], "error")                                         # not hidden


class JoinNeverDeadTests(unittest.TestCase):
    """0.4.9 two-PC test: Join was off with no reason while this PC was already in the world."""

    def setUp(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])

    def make(self, guest_world=None, joining=False, crew=None, ark_open=False, stage=None):
        from types import SimpleNamespace as NS
        from unittest import mock
        from sharever_connect.views import web_worlds
        web = web_worlds.WebWorlds.__new__(web_worlds.WebWorlds)
        web.ctx = NS(hosting=NS(joining=joining, join_stage=stage, join_target=None, ark_client_open=ark_open,
                                network=NS(guest_world=guest_world)),
                     crew_worlds=None)
        self.enterContext(mock.patch.object(web_worlds, "joinable", return_value=crew))
        self.enterContext(mock.patch.object(web_worlds, "appearing_offline", return_value=False))
        return web

    def test_in_this_world_or_joining_it_the_button_is_leave(self):
        """25 Dec: "why could I press Join once more?" A try that failed, or ARK closed, brings Join back."""
        from types import SimpleNamespace as NS
        from unittest import mock
        from sharever_connect.ark_join import JoinStage
        crew = NS(target=lambda: object(), world_id="W1", name="test5")
        world = {"worldId": "w1", "name": "test5", "role": "owner", "status": "running"}
        for held, words in (
                (dict(guest_world="W1", joining=True), "Leave"),
                (dict(guest_world="W1", ark_open=True, stage=JoinStage.CONNECTED), "Leave"),
                (dict(guest_world="W1", ark_open=True, stage=JoinStage.IN_OPEN_ARK), "Leave"),
                (dict(guest_world="W1", stage=JoinStage.CONNECTED), "Join"),                  # ARK was closed
                (dict(guest_world="W1", ark_open=True, stage=JoinStage.CANCELLED), "Join"),
                (dict(guest_world="W1", ark_open=True), "Join"),
                (dict(guest_world="W2", joining=True), "Join"),
                (dict(), "Join")):
            with self.subTest(held={k: str(v) for k, v in held.items()}):
                web = self.make(crew=crew, **held)
                action = web.join_button(world)
                self.assertEqual((action.text(), web.can_join(world)),
                                 (words, words == "Join" and action.isEnabled()))
                self.assertTrue(action.isEnabled() or held.get("guest_world") == "W2")
                self.doCleanups()
        web = self.make(crew=crew, joining=True)       # not reached yet: Leave ends the join
        web.window = lambda: None
        web.ctx.hosting.network, web.ctx.network = None, NS(guest=None)
        web.ctx.hosting.join_target = NS(remote=True, world="w1")
        web.ctx.hosting.cancel_join = mock.Mock()
        web.join_button(world).click()
        web.ctx.hosting.cancel_join.assert_called_once_with()

    def test_join_again_reuses_the_network_session_and_runs_the_same_steps(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        from sharever_connect.hosting_panel import HostingJobs
        jobs = HostingJobs.__new__(HostingJobs)
        joins = []
        jobs.network = NS(guest_world="W1", join=lambda *a: joins.append(a))
        jobs.closed, jobs.join_stage = False, None
        from sharever_connect.ark_join import JoinStage
        jobs.join_stage = JoinStage.IN_GAME            # already joining/in this world
        jobs._join_status = lambda stage: setattr(jobs, "join_stage", stage)
        jobs.game_worker = NS(submit=lambda fn: None)
        target = NS(remote=True, world="w1")
        with self.assertLogs("sharever_connect", "INFO") as logs:
            self.assertTrue(HostingJobs.request_join_friend(jobs, target))
        self.assertTrue(jobs.join_again)
        self.assertIs(jobs.join_stage, JoinStage.CHECKING)            # the same steps from the start
        self.assertTrue(any("J07" in line for line in logs.output))
        other = NS(remote=True, world="w2")
        jobs.join_stage = JoinStage.IN_GAME
        self.assertFalse(HostingJobs.request_join_friend(jobs, other))  # another world: never two at once

    def test_join_stays_on_while_ark_is_open(self):
        """0.5.2: a friend with ARK open couldn't press Join, so ARK never found the world."""
        from types import SimpleNamespace as NS
        crew = NS(target=lambda: object(), world_id="W1", name="test5")
        world = {"worldId": "w1", "name": "test5", "role": "owner", "status": "running"}
        with self.assertLogs("sharever_connect.worlds", "INFO") as logs:   # connected, but ARK never got in
            here = self.make(guest_world="W1", crew=crew, ark_open=True).join_button(world)
        self.assertEqual(here.text(), "Join")
        self.assertTrue(here.isEnabled())
        self.assertIn("J08", logs.output[0])
        self.doCleanups()
        fresh = self.make(crew=crew, ark_open=True).join_button(world)
        self.assertTrue(fresh.isEnabled())
        self.assertIn("already open and stays open", fresh.toolTip())
        self.doCleanups()
        self.assertTrue(self.make(crew=crew).join_button(world).isEnabled())
        self.doCleanups()
        # Another world's visit isn't cut under an open game; with ARK closed Join switches worlds as before.
        other = self.make(guest_world="W2", crew=crew, ark_open=True).join_button(world)
        self.assertFalse(other.isEnabled())
        self.assertIn("Leave it first", other.property("why"))
        self.doCleanups()
        self.assertTrue(self.make(guest_world="W2", crew=crew).join_button(world).isEnabled())
        self.doCleanups()
        self.assertFalse(self.make(crew=None, ark_open=True).join_button(world).isEnabled())   # no ports yet

    def test_the_poll_follows_ark_opening_and_closing(self):
        from sharever_connect.ark_join import ClientState
        from sharever_connect.hosting_panel import HostingJobs
        jobs = HostingJobs.__new__(HostingJobs)
        jobs.closed, flips = False, []
        from types import SimpleNamespace as NS
        jobs.__dict__["changed"] = NS(emit=lambda: flips.append(1))
        self.assertFalse(jobs.ark_client_open)
        # Each change is told at once here, not after a motion another test left running (when_idle).
        from unittest.mock import patch
        with patch("sharever_connect.frame_clock.when_idle", lambda key, work: work()):
            jobs._client_now(ClientState.OPEN)
            self.assertTrue(jobs.ark_client_open)
            jobs._client_now(ClientState.OPEN)
            jobs._client_now(ClientState.CLOSED)
        self.assertFalse(jobs.ark_client_open)
        self.assertEqual(len(flips), 2)

    def test_a_blocked_join_says_why_on_the_row_and_logs_it(self):
        web = self.make()
        with self.assertLogs("sharever_connect.worlds", "INFO") as logs:
            action = web.join_button({"worldId": "w1", "name": "test5", "role": "owner", "status": "running",
                                      "canJoin": False})
        self.assertFalse(action.isEnabled())
        self.assertIn("isn’t reachable yet", action.property("why"))
        self.assertIn("J05", logs.output[0])

    def test_the_save_line_says_which_save_while_another_pc_runs_it(self):
        from sharever_connect.views.worlds import elsewhere_save_text
        self.assertEqual(elsewhere_save_text("Saved 14 h ago · crew has a copy ✓", "Laptop"),
                         "Last Save and stop here 14 h ago · now running on Laptop")
        self.assertEqual(elsewhere_save_text("Latest save on this PC ✓", "Laptop"), "Latest save on this PC ✓")


class FreshModListTests(unittest.TestCase):
    """0.4.9: a mod added on sharever.app showed on a crew PC only up to 5 minutes later."""

    def make(self):
        from types import SimpleNamespace as NS
        from sharever_connect.client_mods_qt import ClientModsModel
        calls, clock = [], [1000.0]
        social = NS(parity=True, call=lambda name, body, done, what: calls.append(body["worldId"]))
        model = ClientModsModel(social, "tools", now=lambda: clock[0])
        model.check = lambda *a, **k: None
        self.addCleanup(lambda: (model.quick.shutdown(wait=False), model.slow.shutdown(wait=False)))
        return model, calls, clock

    def test_a_change_in_the_list_reads_the_mods_again_at_once(self):
        model, calls, clock = self.make()
        model.track([("w1", "test5", (3, 1, "a"))])
        model._listed("w1", {"mods": [{"workshopId": "731604991"}]}, None)
        clock[0] += 11
        model.track([("w1", "test5", (3, 1, "a"))])
        self.assertEqual(calls, ["w1"])                       # nothing changed: no new read
        clock[0] += 11
        with self.assertLogs("sharever_connect.client_mods_qt", "INFO") as logs:
            model.track([("w1", "test5", (4, 2, "b"))])       # the next worlds/list cycle
        self.assertEqual(calls, ["w1", "w1"])
        self.assertIn("M10", logs.output[0])

    def test_refresh_reads_them_again_and_the_age_limit_is_a_minute(self):
        model, calls, clock = self.make()
        model.track([("w1", "test5")])
        model._listed("w1", {"mods": []}, None)
        model.forget()
        model.track([("w1", "test5")])
        self.assertEqual(len(calls), 2)
        self.assertEqual(model.count("w1"), 0)
        clock[0] += 61
        model.track([("w1", "test5")])
        self.assertEqual(len(calls), 3)


class FreshBeforeDownloadTests(unittest.TestCase):
    """0.4.9: Download and Join go by the newest mod list, and the progress line doesn't jump."""

    def make(self):
        from types import SimpleNamespace as NS
        from sharever_connect.client_mods_qt import ClientModsModel
        calls, clock, started = [], [1000.0], []
        social = NS(parity=True, call=lambda name, body, done, what: calls.append(done))
        model = ClientModsModel(social, "tools", now=lambda: clock[0])
        model.check = lambda refresh_details=False, then=None: then and then()
        def mods(world, kind):
            needed = [NS(id=n) for n in model.lists[world][0]]
            return NS(needed=needed, not_in_steam=needed)
        model._mods = mods
        model.engine = object()
        model.steam.start = lambda world, numbers: started.append(tuple(numbers))   # 0.5.0: Steam's pages
        model._start = lambda world, numbers, kind="game": started.append(numbers)
        self.addCleanup(lambda: (model.quick.shutdown(wait=False), model.slow.shutdown(wait=False)))
        return model, calls, clock, started

    def test_an_old_list_is_read_again_and_the_download_uses_the_new_one(self):
        model, calls, clock, started = self.make()
        model.lists["w1"] = (("111111",), clock[0])
        clock[0] += 120
        self.assertTrue(model.download("w1"))
        self.assertEqual(started, [])                                  # asked sharever.app first
        calls[0]({"mods": [{"id": "111111", "enabled": True}, {"id": "222222", "enabled": True}]}, None, 200)
        self.assertEqual(started, [("111111", "222222")])

    def test_no_answer_downloads_by_the_list_it_has(self):
        model, calls, clock, started = self.make()
        model.lists["w1"] = (("111111",), clock[0])
        clock[0] += 120
        model.download("w1")
        calls[0](None, "offline", None)
        self.assertEqual(started, [("111111",)])

    def test_a_fresh_list_downloads_at_once(self):
        model, calls, clock, started = self.make()
        model.lists["w1"] = (("111111",), clock[0])
        model.download("w1")
        self.assertEqual((calls, started), ([], [("111111",)]))

    def test_the_progress_line_keeps_its_height_while_busy(self):
        from PySide6.QtWidgets import QApplication, QLabel
        QApplication.instance() or QApplication([])
        from sharever_connect.views.mods import hold_height
        words = QLabel("Downloading 1 of 2 · 120 MB of 1.1 GB · about 3 minutes left on this PC")
        words.setWordWrap(True)
        words.resize(160, 20)
        hold_height(words, True)
        tall = words.minimumHeight()
        words.setText("Downloading")
        hold_height(words, True)
        self.assertEqual(words.minimumHeight(), tall)                   # never shrinks mid-download
        hold_height(words, False)
        self.assertEqual(words.minimumHeight(), 0)


class ModsPanelTests(unittest.TestCase):
    """0.4.9: a world's Mods section shows every mod of the live list, its state here, and updates in place."""

    def setUp(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])

    def make(self, states, job=None, error="", inventory=()):
        from types import SimpleNamespace as NS
        from PySide6.QtCore import QObject, Signal
        from sharever_connect.client_mods_qt import Job, WorldMods
        from sharever_connect.views.mods import ModsPanel

        class Model(QObject):
            changed = Signal()

        model = Model()
        model.lists = {"w1": (tuple(s.id for s in states), 0.0)}
        model.checked_wall = {"w1": 1_700_000_000.0}
        model.inventory = list(inventory)
        model.mods = WorldMods(tuple(states), job, error)
        model.world = lambda world: model.mods
        model.server = lambda world: None
        model.is_fresh = lambda world: True
        model.available = lambda: True
        model.calls = []
        model.check_now = lambda world: model.calls.append(("check", world))
        model.download_mod = lambda world, number, kind: model.calls.append(("again", number))
        panel = ModsPanel(NS(client_mods=model), "w1", "test5")
        return panel, model, Job

    def test_header_and_states_of_the_worlds_own_mods_only(self):
        from sharever_connect.client_mods import ModState
        panel, model, _ = self.make((ModState("111111", "Structures+", 2**20, "ready"),
                                     ModState("222222", "Dino Storage", None, "missing")),
                                    inventory=[("333333", 5 * 2**20, "connect")])
        self.assertEqual(panel.header.text(), "1 of 2 mods ready on this PC")
        self.assertEqual(panel.rows["111111"][1].text(), "Installed and up to date")
        self.assertEqual(panel.rows["222222"][1].text(), "Needs download")
        self.assertTrue(panel.rows["222222"][3].isVisibleTo(panel))
        self.assertFalse(panel.rows["111111"][3].isVisibleTo(panel))
        self.assertEqual(list(panel.rows), ["111111", "222222"], "in load order, and no other mod on this PC")
        self.assertIn("Last checked", panel.checked.text())
        panel.rows["222222"][3].click()
        panel.check.click()
        self.assertEqual(model.calls, [("again", "222222"), ("check", "w1")])

    def test_progress_updates_in_place_and_a_failure_says_why(self):
        from sharever_connect.client_mods import ModState
        from sharever_connect.client_mods_qt import WorldMods
        states = (ModState("222222", "Dino Storage", 100, "missing"),)
        panel, model, Job = self.make(states)
        widgets = panel.rows["222222"]
        job = Job("w1", ("222222",), total=100)
        job.done = 40
        model.mods = WorldMods(states, job)
        model.changed.emit()
        self.assertIs(panel.rows["222222"], widgets)             # same widgets: no rebuild, no flicker
        self.assertEqual(widgets[1].text(), "Downloading 40%")
        model.mods = WorldMods(states, None, "Steam couldn’t download mod 222222.")
        model.changed.emit()
        self.assertEqual(widgets[1].text(), "Failed (code M20) – Steam couldn’t download mod 222222.")
        self.assertIs(panel.rows["222222"], widgets)

    def test_download_again_opens_the_mod_in_steam(self):
        from types import SimpleNamespace as NS
        from sharever_connect.client_mods_qt import ClientModsModel
        model = ClientModsModel(NS(parity=True, call=lambda *a: None), "tools")
        self.addCleanup(lambda: (model.quick.shutdown(wait=False), model.slow.shutdown(wait=False)))
        model.lists = {"w1": (("111111",), 0.0)}
        started = []
        model.engine = object()
        model._start = lambda world, numbers, kind="game": started.append(numbers)
        opened = []
        model.steam.open_page = lambda number: opened.append(number) or True
        self.assertTrue(model.download_mod("w1", "111111"))
        self.assertEqual((opened, started), (["111111"], []))   # 0.5.0: its page in Steam, no download of ours
        model.steam.stop()


class MapAccessTests(unittest.TestCase):
    """0.4.9: before Join (or Start when this PC also plays), say when this PC's ARK lacks the world's map."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.root, True)
        content = self.root / "ShooterGame" / "Content" / "Maps" / "ScorchedEarth"
        content.mkdir(parents=True)
        (content / "ScorchedEarth_P.umap").write_bytes(b"x")

    def test_states_from_the_map_files_and_steam_manifest(self):
        from sharever_connect.map_access import HAS, MISSING, UNKNOWN, client_map
        full = {"stateflags": "4"}
        self.assertEqual(client_map("ScorchedEarth_P", self.root, full), HAS)
        self.assertEqual(client_map("Extinction", self.root, full), MISSING)
        self.assertEqual(client_map("Extinction", self.root, {"stateflags": "1026"}), UNKNOWN)  # updating
        self.assertEqual(client_map("Extinction", None, full), UNKNOWN)                       # no ARK found
        self.assertEqual(client_map("SomeModMap", self.root, full), UNKNOWN)

    def test_words_and_log_codes(self):
        from sharever_connect.map_access import check_map
        with self.assertLogs("sharever_connect.map_access", "INFO") as logs:
            state, words = check_map("Extinction", "test5", (self.root, {"stateflags": "4"}))
        self.assertEqual(words, "test5 uses Extinction, a paid ARK map this PC doesn’t have. Buy it on Steam to "
                                "join. Hosting works without it.")
        self.assertIn("M31", logs.output[0])
        state, words = check_map("Ragnarok", "test5", (self.root, {"stateflags": "4"}))
        self.assertIn("free ARK map", words)
        with self.assertLogs("sharever_connect.map_access", "INFO") as logs:
            self.assertEqual(check_map("Extinction", "test5"), ("unknown", ""))    # can't check: says nothing
        self.assertIn("M32", logs.output[0])

    def test_every_offered_map_has_a_server_map_name(self):
        from sharever_connect.ark_worlds import MAPS
        for map_id in ("TheIsland", "TheCenter", "Ragnarok", "Valguero_P", "CrystalIsles", "LostIsland", "Fjordur",
                       "ScorchedEarth_P", "Aberration_P", "Extinction", "Genesis", "Gen2"):
            self.assertIn(map_id, MAPS)


class WelcomeCardTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])

    def test_text_copy_close_and_back_after_an_update(self):
        from types import SimpleNamespace as NS
        from sharever_connect.views import welcome
        ui = NS(holiday_dismissed=())
        ui.set = lambda **changes: ui.__dict__.update(changes)
        from PySide6.QtWidgets import QWidget
        holder = QWidget()
        card = welcome.WelcomeCard(NS(ui=ui), discord="someone")
        card.setParent(holder)
        card.refresh()
        self.assertIn("message me on Discord (someone)", card.text.text())
        self.assertFalse(card.isHidden())
        self.assertFalse(hasattr(card, "copy"))   # Mossort review: just the × (the words stay selectable)
        self.assertEqual(card.close_button.accessibleName(), "Close the welcome message")
        card.close_button.click()
        self.assertEqual(ui.holiday_dismissed, (welcome.welcome_key(),))
        self.assertTrue(welcome.WelcomeCard(NS(ui=ui)).isHidden())
        self.assertNotEqual(welcome.welcome_key("0.4.10"), welcome.welcome_key())   # an update shows it again
        self.assertNotIn("Discord", welcome.welcome_text(""))

    def test_the_key_fits_the_stored_setting(self):
        from sharever_connect.local import valid_preference
        from sharever_connect.views.welcome import welcome_key
        self.assertTrue(valid_preference("holiday_dismissed", ("christmas-2026", welcome_key())))

    def test_report_copies_only_the_note_and_versions(self):
        from sharever_connect.views.welcome import ReportDialog, report_text
        dialog = ReportDialog(None, save_diagnostics=lambda: None, discord="")
        dialog.note.setPlainText("Join didn't work")
        dialog.copy()
        from PySide6.QtGui import QGuiApplication
        self.assertTrue(QGuiApplication.clipboard().text().startswith("Join didn't work\n\n— Sharever Connect "))
        self.assertIn("(no description)", report_text("  "))


class SaveRoomTests(unittest.TestCase):
    """0.4.9: save copies can't fill the disk; leftovers go; the room they take is shown."""

    @staticmethod
    def snap(seq, reason, hours_ago, size=8 * 1024**2):
        from datetime import datetime, timedelta, timezone
        from pathlib import Path
        from sharever_connect.world_saves import Snapshot
        at = (datetime(2026, 12, 11, 12, tzinfo=timezone.utc) - timedelta(hours=hours_ago)).isoformat()
        return Snapshot(seq, None, at.replace("+00:00", "Z"), reason, "TheIsland", None, size, (), Path("."))

    def now(self):
        from datetime import datetime, timezone
        return datetime(2026, 12, 11, 12, tzinfo=timezone.utc)

    def test_pre_stop_copies_are_capped_but_the_newest_of_each_kind_stays(self):
        from sharever_connect.world_saves import KEEP_OTHER, keep
        items = [self.snap(1, "pre-delete", 2000)] + [self.snap(seq, "pre-stop", 1000 - seq) for seq in range(2, 60)]
        items.append(self.snap(60, "pre-stop", 1))
        kept = keep(items, self.now())
        self.assertIn(1, kept)                                   # the only pre-delete copy
        self.assertIn(60, kept)                                  # the newest
        self.assertLessEqual(len(kept), KEEP_OTHER + 2)
        self.assertNotIn(2, kept)

    def test_the_disk_cap_follows_the_save_size(self):
        from sharever_connect.world_saves import keep
        big = 400 * 1024**2                                      # 400 MB saves: 8 copies = 3.2 GB
        items = [self.snap(seq, "pre-stop", 300 - seq, big) for seq in range(1, 13)]
        kept = keep(items, self.now())
        self.assertLessEqual(sum(item.size_bytes for item in items if item.seq in kept), 8 * big)
        self.assertIn(12, kept)

    def test_clean_up_keeps_the_newest_and_one_of_each_kind(self):
        from sharever_connect.world_saves import keep
        items = ([self.snap(seq, "automatic", 100 - seq) for seq in range(1, 9)]
                 + [self.snap(9, "pre-import", 5), self.snap(10, "pre-stop", 3), self.snap(11, "pre-stop", 1)])
        self.assertEqual(keep(items, self.now(), tidy=True), {6, 7, 8, 9, 11})

    def test_website_backups_and_leftovers(self):
        import os
        import shutil
        import tempfile
        import time
        from pathlib import Path
        from sharever_connect.save_storage import prune_backup_zips, sweep_orphans, usage
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        folder = root / "studio" / "backups" / "w1"
        folder.mkdir(parents=True)
        for index in range(7):
            item = folder / f"{index}.zip"
            item.write_bytes(b"z" * 10)
            os.utime(item, (1000 + index, 1000 + index))
        self.assertEqual(prune_backup_zips(folder), 0)           # under 20 GB every backup stays
        self.assertEqual(prune_backup_zips(folder, cap=30), 20)  # over the limit: never under the newest five
        self.assertEqual(sorted(item.name for item in folder.iterdir()), [f"{i}.zip" for i in range(2, 7)])
        old, new = root / "crew" / "x.zip.part", root / "crew" / "y.zip.part"
        old.parent.mkdir()
        old.write_bytes(b"p" * 5)
        new.write_bytes(b"p")
        os.utime(old, (time.time() - 2 * 86400,) * 2)
        self.assertEqual(sweep_orphans([root / "crew"]), (1, 5))
        self.assertTrue(new.exists())                            # a fetch still under way stays
        self.assertEqual(usage((), root / "crew", root)["total"], 1 + 50)

    def test_diagnostics_line(self):
        from types import SimpleNamespace as NS
        from unittest import mock
        from sharever_connect.views import diagnostics
        ctx = NS(hosting=NS(engine=NS(worlds={})), crew=None, preparation=None)
        with mock.patch("sharever_connect.save_storage.usage",
                        return_value={"snapshots": 100 * 1024**2, "backups": 10 * 1024**2, "crew": 100 * 1024**2,
                                      "total": 210 * 1024**2}):
            title, words, tone = diagnostics.storage_line(ctx)
        self.assertEqual(title, "Saves and backups")
        self.assertTrue(words.startswith("210 MB in total"), words)
        self.assertEqual(tone, "success")
