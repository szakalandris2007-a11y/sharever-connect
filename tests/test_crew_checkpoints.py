"""Crew checkpoints (contract 2.14, docs/server-change-crew-checkpoints.md).

While a web world runs here with Crash protection on, its newest good save goes to the crew PCs every 30 minutes as
a checkpoint, only when sharever.app takes them. Never a final save, never a change to the stop. Crew PCs keep it
apart and Clear and start here may continue from it. Without a 2.14 site everything is exactly as before.
"""

import json
import os
import shutil
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jsonschema import Draft202012Validator

from sharever_connect import crew_checkpoints, world_handoff, world_saves
from sharever_connect.ark_worlds import World
from sharever_connect.device_protocol import CHECKPOINT_SITE_MINOR, ProtocolError, Reply, encode_request
from sharever_connect.parity import V28
from sharever_connect.replication import (CHECKPOINT_DIR, CHECKPOINT_SECONDS, ReplicaSender, ReplicaStore,
                                          reported_replicas)
from sharever_connect.save_reports import CHECKPOINT_FIELDS, SaveReports
from tests.test_handover import KEY, WORLD_ID, Device, write_saves

ROOT = Path(__file__).resolve().parents[1]
SITE = json.loads((ROOT / "contracts" / "connect-contract.v2.json").read_text(encoding="utf-8"))
MINUTE = 60


def run_now(work, done):
    try:
        result, error = work(), None
    except Exception as failure:   # noqa: BLE001
        result, error = None, failure
    done(result, error)
    return True


def evidence(running, phase):
    return SimpleNamespace(process_running=running, phase=SimpleNamespace(name=phase))


class Offers:
    """The world's network: records every file offered, with its kind."""

    def __init__(self):
        self.offered = []   # (seq, kind, to)

    def offer_file(self, world_id, path, to=None):
        package = world_handoff.read_package(Path(path))
        self.offered.append((package.seq, package.kind, to))
        return {"sha256": package.sha256, "size": package.size}

    def open_world(self, world_id, held=False):
        return True

    def status(self):
        return {"transfers": []}

    def checkpoints(self):
        return [item for item in self.offered if item[1] == "checkpoint"]


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


# The host PC ------------------------------------------------------------------------------------------------------

@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class HostTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.gate, self.protect, self.saves = False, True, 0
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "here"), has_verified_save=True,
                           studio=True, managed_epoch=4, session_name="Crew Island")
        self.save()
        self.engine = SimpleNamespace(run=SimpleNamespace(world=KEY), worlds={KEY: self.world},
                                      _epoch_retired=lambda world_id, epoch: False, web_deleted=lambda world: False,
                                      crash_protection=lambda key: self.protect)
        self.clock = [0.0]
        self.offers = Offers()
        self.device = Device("a")
        self.reports = SaveReports(self.device)
        self.reports.checkpoints = lambda: self.gate
        self.sender = ReplicaSender(self.engine, self.offers, self.root / "sent", run_now, now=lambda: self.clock[0])
        self.sender.recovered = True
        self.sender.reports = self.reports
        self.sender.checkpoints = lambda: self.gate

    def save(self, reason="autosave", held=None):
        """A timed save while people play: same sizes, new bytes."""
        self.saves += 1
        write_saves(self.world, b"s%04d" % self.saves)
        snapshot, _ = world_saves.take(self.world, reason, held=held)
        return snapshot

    def play(self, minutes, *, save_every=5):
        """Ticks every 30 s for ``minutes``, a save every ``save_every`` minutes (0: none)."""
        for step in range(int(minutes * 2)):
            self.clock[0] += 30
            if save_every and step % (save_every * 2) == save_every * 2 - 1:
                self.save()
            self.sender.tick(evidence(True, "PLAYING"))
            self.reports.tick()

    def stop(self):
        """Save and stop: the pre-stop save, then the world is stopped."""
        final = self.save("pre-stop")
        self.engine.run = None
        for _ in range(4):
            self.clock[0] += 5
            self.sender.tick(evidence(False, "STOPPED"))
            self.sender.seed_tick(None)
            self.reports.tick()
        return final

    def checkpoint_files(self):
        folder = self.root / "sent" / WORLD_ID / CHECKPOINT_DIR
        return sorted(folder.glob("*" + world_handoff.SUFFIX)) if folder.is_dir() else []

    # Gate off: nothing changes ------------------------------------------------------------------------------------

    def test_gate_off_nothing_is_packed_sent_or_reported_while_it_runs(self):
        with self.assertLogs("sharever_connect.replication", "INFO") as caught:
            self.play(150)
        self.assertEqual(self.offers.offered, [])
        self.assertEqual(self.device.reports, [])
        self.assertEqual(self.checkpoint_files(), [])
        self.assertEqual(self.sender.latest, {})
        self.assertEqual(self.sender.packed, {})
        self.assertEqual(self.sender.checkpoint_seq, {})
        self.assertIn(WORLD_ID, self.sender.finals)               # its stop still waits for the final save
        self.assertFalse(self.sender.final_ready(WORLD_ID, 4))
        lines = [record.getMessage() for record in caught.records]
        self.assertEqual(lines, ["Crew checkpoints: off (sharever.app doesn't take them yet)"])   # said once

    def test_gate_off_a_whole_session_and_stop_is_exactly_as_before(self):
        self.play(95)
        final = self.stop()
        self.assertEqual(self.offers.offered, [(final.seq, None, None)])   # the one push at Save and stop
        self.assertTrue(self.sender.final_ready(WORLD_ID, 4))
        self.assertEqual(self.sender.packed[WORLD_ID], (4, final.seq))
        self.assertEqual(len(self.device.reports), 1)
        self.assertEqual(set(self.device.reports[0]),
                         {"contract", "worldId", "hostEpoch", "role", "sha256", "sizeBytes"})   # no 2.14 field
        self.assertEqual(self.checkpoint_files(), [])

    # Gate on --------------------------------------------------------------------------------------------------

    def test_a_checkpoint_every_30_minutes_while_it_runs(self):
        self.gate = True
        with self.assertLogs("sharever_connect.replication", "INFO") as caught:
            self.play(29)
            self.assertEqual(self.offers.offered, [])
            self.play(1.5)
        self.assertEqual(len(self.offers.checkpoints()), 1)
        seq, kind, to = self.offers.offered[0]
        self.assertEqual((kind, to), ("checkpoint", None))       # to every crew PC that may host, as a stopped copy
        self.assertEqual(seq, world_saves.snapshots(self.world)[-1].seq)
        package = world_handoff.read_package(self.checkpoint_files()[0])
        self.assertEqual((package.kind, package.seq, package.host_epoch), ("checkpoint", seq, 4))
        lines = [record.getMessage() for record in caught.records]
        self.assertIn("Crew checkpoints: on", lines)
        sent = [line for line in lines if line.startswith("Crew checkpoint sent")]
        self.assertEqual(len(sent), 1)
        self.assertRegex(sent[0], r"^Crew checkpoint sent to the crew PCs \(\d+ MB\)$")
        for secret in (WORLD_ID, WORLD_ID[:8], "Crew Island", str(self.root), package.sha256[:12]):
            self.assertNotIn(secret, " ".join(lines))
        self.play(60)
        self.assertEqual(len(self.offers.checkpoints()), 3)        # at 60 and 90 minutes
        self.assertEqual(len(self.checkpoint_files()), 1)          # the newest only

    def test_the_report_says_checkpoint_with_its_seq_and_fits_the_contract(self):
        self.gate = True
        self.play(31)
        report, = self.device.reports                              # Device checks it with encode_request
        package = world_handoff.read_package(self.checkpoint_files()[0])
        self.assertEqual(report, {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 4, "role": "source",
                                  "sha256": package.sha256, "sizeBytes": package.size, "kind": "checkpoint",
                                  "seq": package.seq, "savedAt": package.created_at})
        errors = [e.message for e in Draft202012Validator(SITE["schemas"]["SnapshotReport"]).iter_errors(report)]
        self.assertEqual(errors, [], "the pinned 2.13 site takes it too (it ignores the extra keys)")

    def test_the_same_save_is_never_sent_twice(self):
        self.gate = True
        self.play(31)
        self.play(90, save_every=0)                                # nothing saved since
        self.assertEqual(len(self.offers.checkpoints()), 1)
        self.assertEqual(len(self.device.reports), 1)
        self.save()
        self.play(30, save_every=0)
        self.assertEqual(len(self.offers.checkpoints()), 2)

    def test_a_checkpoint_is_never_the_final_save_and_never_touches_the_stop(self):
        self.gate = True
        self.play(65)
        self.assertEqual(len(self.offers.checkpoints()), 2)
        self.assertEqual(self.sender.latest, {})                   # the heartbeat's latestSave stays as it was
        self.assertEqual(self.sender.packed, {})
        self.assertEqual(self.sender.final_marks, {})
        self.assertIn(WORLD_ID, self.sender.finals)               # "stopping" until the real final save is packed
        self.assertFalse(self.sender.final_ready(WORLD_ID, 4))
        self.engine.run = None                                     # a crash: no pre-stop save
        self.clock[0] += 5
        self.sender.tick(evidence(False, "CRASHED"))
        self.assertFalse(self.sender.final_ready(WORLD_ID, 4))     # still never finalSave

    def test_a_held_newest_save_is_skipped_and_nothing_older_goes_instead(self):
        self.gate = True
        self.play(31)
        self.assertEqual(len(self.offers.checkpoints()), 1)
        held = self.save(held=True)
        self.assertTrue(held.held)
        with self.assertLogs("sharever_connect.replication", "WARNING") as caught:
            self.play(31, save_every=0)
        self.assertEqual(len(self.offers.checkpoints()), 1)        # no fallback to the good one before it
        self.assertEqual(len(self.device.reports), 1)
        self.assertIn("Crew checkpoint skipped: the newest save looks damaged and is held (code D8)",
                      [record.getMessage() for record in caught.records])
        self.assertNotEqual(self.sender.checkpoint_seq[WORLD_ID], held.seq)

    def test_crash_protection_off_sends_none(self):
        self.gate, self.protect = True, False
        self.play(130)
        self.assertEqual(self.offers.offered, [])
        self.assertEqual(self.device.reports, [])
        self.assertEqual(self.checkpoint_files(), [])

    def test_a_stopped_worlds_send_goes_first(self):
        self.gate = True
        self.play(25)
        self.sender.seeds["other"] = SimpleNamespace(state="sending")
        self.play(10, save_every=0)
        self.assertEqual(self.offers.offered, [])
        self.sender.seeds.clear()
        self.play(1, save_every=0)
        self.assertEqual(len(self.offers.checkpoints()), 1)

    def test_the_stop_flow_is_identical_with_the_gate_on(self):
        """Save and stop after a session with checkpoints: the same push, the same final save, finalSave as before."""
        self.gate = True
        self.play(95)
        before = list(self.offers.offered)
        final = self.stop()
        self.assertEqual(self.offers.offered[len(before):], [(final.seq, None, None)])   # the final save, not "checkpoint"
        self.assertTrue(self.sender.final_ready(WORLD_ID, 4))
        self.assertEqual(self.sender.packed[WORLD_ID], (4, final.seq))
        self.assertNotIn(WORLD_ID, self.sender.finals)
        final_report = self.device.reports[-1]
        self.assertNotIn("kind", final_report)                     # a final save's report as always
        self.assertEqual(final_report["seq"], final.seq)          # plus its seq, for a 2.14 site
        stripped = {k: v for k, v in final_report.items() if k not in CHECKPOINT_FIELDS}
        self.assertEqual(set(stripped), {"contract", "worldId", "hostEpoch", "role", "sha256", "sizeBytes"})
        # The next run counts its 30 minutes from its own start.
        self.assertEqual(self.sender.checkpoint_at, {})

    # As built on the site (2.14) --------------------------------------------------------------------------------

    def session_with_a_final_save_then_a_newer_checkpoint(self):
        self.gate = True
        self.play(35)
        final = self.stop()
        self.engine.run = SimpleNamespace(world=KEY)               # started again
        self.play(35)
        checkpoint = world_handoff.read_package(self.checkpoint_files()[0])
        self.assertGreater(checkpoint.seq, final.seq)
        return final, checkpoint

    def test_the_heartbeat_never_names_a_checkpoint_also_after_a_restart(self):
        """Rule 1: worlds[].latestSave and replicas keep naming the final copy, never the checkpoint."""
        final, checkpoint = self.session_with_a_final_save_then_a_newer_checkpoint()
        final_sha = self.sender.latest[WORLD_ID]["sha256"]
        self.assertNotEqual(final_sha, checkpoint.sha256)
        restarted = ReplicaSender(self.engine, self.offers, self.root / "sent", run_now, now=lambda: self.clock[0])
        restarted.checkpoints = lambda: True
        restarted.recover()                                        # reads the folder back, checkpoint folder and all
        store = ReplicaStore(self.root / "none")
        site = FakeSite()
        for sender in (self.sender, restarted):
            latest = sender.latest_save(WORLD_ID, 4)               # what command_qt puts in worlds[].latestSave
            self.assertEqual(latest["sha256"], final_sha)
            replicas = reported_replicas(store, sender)
            self.assertEqual([item["sha256"] for item in replicas.values()], [final_sha])
            self.assertEqual(sender.packed[WORLD_ID], (4, final.seq))
            reported = {"worlds": {WORLD_ID: {"latestSave": latest}}, "replicas": replicas}
            self.assertNotIn(checkpoint.sha256, json.dumps(reported))
            self.assertEqual(site.heartbeat("host-pc", reported)[0], 200)
        self.assertEqual(restarted.checkpoint_latest, {})

    def test_with_only_a_checkpoint_on_disk_a_restart_reports_no_save_at_all(self):
        self.gate = True
        self.play(35)
        self.assertEqual(len(self.checkpoint_files()), 1)
        restarted = ReplicaSender(self.engine, self.offers, self.root / "sent", run_now, now=lambda: self.clock[0])
        restarted.recover()
        self.assertEqual(restarted.latest, {})
        self.assertIsNone(restarted.latest_save(WORLD_ID, 4))
        self.assertEqual(reported_replicas(ReplicaStore(self.root / "none"), restarted), {})

    def test_even_a_checkpoint_that_got_into_latest_is_left_out_of_the_heartbeat(self):
        """Belt and braces: the builders skip the checkpoint package by its fingerprint."""
        self.gate = True
        self.play(35)
        mark = self.sender.checkpoint_latest[WORLD_ID]
        self.sender.latest[WORLD_ID] = {key: mark[key] for key in ("sha256", "sizeBytes", "hostEpoch", "savedAt")}
        self.assertIsNone(self.sender.latest_save(WORLD_ID, 4))
        self.assertEqual(reported_replicas(ReplicaStore(self.root / "none"), self.sender), {})

    def test_the_switch_follows_the_sites_minor_mid_run(self):
        """contractMinor 13 -> 14 -> 13 -> 14 while the world runs: checkpoints only while the site says 14."""
        device = SimpleNamespace(crew_checkpoints=False, site_minor=13)

        def beat(minor):                                           # what device_session does with each answer
            device.site_minor, device.crew_checkpoints = minor, minor >= CHECKPOINT_SITE_MINOR

        self.sender.checkpoints = self.reports.checkpoints = lambda: crew_checkpoints.enabled(device)
        self.play(65)
        self.assertEqual((self.offers.offered, self.device.reports), ([], []))
        beat(14)
        self.play(29)
        self.assertEqual(self.offers.offered, [])                  # 30 minutes from the moment it switched on
        self.play(2)
        self.assertEqual(len(self.offers.checkpoints()), 1)
        self.assertEqual([item.get("kind") for item in self.device.reports], ["checkpoint"])
        beat(13)
        self.play(65)
        self.assertEqual(len(self.offers.checkpoints()), 1)        # none while the site is back on 2.13
        self.assertEqual(len(self.device.reports), 1)
        beat(14)
        self.play(6)
        self.assertEqual(len(self.offers.checkpoints()), 2)
        self.assertEqual([item.get("kind") for item in self.device.reports], ["checkpoint", "checkpoint"])
        beat(13)
        final = self.stop()
        self.assertEqual(self.offers.offered[-1], (final.seq, None, None))
        self.assertEqual(set(self.device.reports[-1]),
                         {"contract", "worldId", "hostEpoch", "role", "sha256", "sizeBytes"})   # as a 2.13 site got it

    def test_going_back_to_an_earlier_save_sends_nothing_special(self):
        """Rule 4: a restored backup (Go back to this save, reason "go-back") is invisible to sharever.app."""
        self.gate = True
        self.play(35)
        self.stop()
        earlier = world_saves.snapshots(self.world)[0]
        sent, offered = len(self.device.reports), len(self.offers.offered)
        world_saves.restore(self.world, earlier.seq)               # ArkHosting.go_back: restore, then keep it again
        gone_back, _ = world_saves.take(self.world, "go-back", held=False)
        for _ in range(8):
            self.clock[0] += 5
            self.sender.tick(evidence(False, "STOPPED"))
            self.sender.seed_tick(None)
            self.reports.tick()
        self.assertEqual((len(self.device.reports), len(self.offers.offered)), (sent, offered))   # not a word
        self.engine.run = SimpleNamespace(world=KEY)               # started again from it, then Save and stop
        self.play(3, save_every=0)
        final = self.stop()
        self.assertGreater(final.seq, gone_back.seq)
        new = self.device.reports[sent:]
        self.assertEqual(len(new), 1)                              # the usual final save report, nothing else
        plain = {"contract", "worldId", "hostEpoch", "role", "sha256", "sizeBytes", "seq", "savedAt"}
        for report in self.device.reports:
            self.assertLessEqual(set(report) - {"kind"}, plain)
            text = json.dumps(report).lower()
            self.assertNotIn("rollback", text)
            self.assertNotIn("go-back", text)
        self.assertNotIn("kind", new[0])
        self.assertEqual(new[0]["role"], "source")


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class StopFlowComparisonTests(unittest.TestCase):
    """The same session with the gate off and on ends in the same stop: one push, the final save, finalSave."""

    def outcome(self, gate):
        test = HostTests("test_gate_off_nothing_is_packed_sent_or_reported_while_it_runs")
        test.setUp()
        try:
            test.gate = gate
            test.play(65)
            final = test.stop()
            sender = test.sender
            pushes = [item for item in test.offers.offered if item[1] is None]
            seed = sender.seeds.get(WORLD_ID)
            return {"pushes": [(seq == final.seq, to) for seq, _, to in pushes],
                    "final_ready": sender.final_ready(WORLD_ID, 4), "packed": sender.packed[WORLD_ID][1] == final.seq,
                    "finals": dict(sender.finals), "marks": {k: v[1] == final.seq for k, v in sender.final_marks.items()},
                    "seed": (seed.mode, seed.state) if seed else None,
                    "final_reports": [{k: v for k, v in item.items() if k not in CHECKPOINT_FIELDS and k != "sha256"
                                       and k != "sizeBytes"}
                                      for item in test.device.reports if item.get("kind") != "checkpoint"]}
        finally:
            test.doCleanups()

    def test_identical(self):
        off, on = self.outcome(False), self.outcome(True)
        self.assertEqual(off, on)
        self.assertEqual(off["pushes"], [(True, None)])


# Reports -----------------------------------------------------------------------------------------------------------

class ReportTests(unittest.TestCase):
    FP = {"sha256": "c" * 64, "sizeBytes": 1000, "hostEpoch": 4, "savedAt": "2026-12-23T14:30:00Z"}

    def reports(self, gate):
        device = Device("a")
        reports = SaveReports(device)
        reports.checkpoints = lambda: gate[0]
        return device, reports

    def test_without_support_a_checkpoint_is_never_queued_and_finals_carry_nothing_new(self):
        gate = [False]
        device, reports = self.reports(gate)
        self.assertFalse(reports.source(WORLD_ID, self.FP, kind="checkpoint", seq=9))
        self.assertTrue(reports.source(WORLD_ID, {**self.FP, "sha256": "d" * 64}, final=True, seq=9))
        reports.tick()
        self.assertEqual(set(device.reports[0]), {"contract", "worldId", "hostEpoch", "role", "sha256", "sizeBytes"})

    def test_a_queued_checkpoint_is_dropped_when_support_goes_away(self):
        gate = [True]
        device, reports = self.reports(gate)
        device.report_snapshot = lambda payload, callback: False   # offline for now
        self.assertTrue(reports.source(WORLD_ID, self.FP, kind="checkpoint", seq=9))
        reports.tick()
        gate[0] = False
        del device.report_snapshot
        reports.next_try = 0
        reports.tick()
        self.assertEqual(device.reports, [])                       # an older site would list it as the newest save
        self.assertEqual(reports.queue, [])

    def test_a_checkpoint_never_replaces_a_queued_final_report(self):
        gate = [True]
        device, reports = self.reports(gate)
        self.assertTrue(reports.source(WORLD_ID, {**self.FP, "sha256": "d" * 64}, final=True, seq=8))
        self.assertTrue(reports.source(WORLD_ID, self.FP, kind="checkpoint", seq=9))
        self.assertEqual([item.get("kind") for item in reports.queue], [None, "checkpoint"])
        self.assertTrue(reports.source(WORLD_ID, {**self.FP, "sha256": "e" * 64}, kind="checkpoint", seq=10))
        self.assertEqual([item.get("seq") for item in reports.queue], [8, 10])   # a newer checkpoint replaces the old
        self.assertTrue(reports.source(WORLD_ID, {**self.FP, "sha256": "f" * 64}, final=True, seq=11))
        self.assertEqual([item.get("seq") for item in reports.queue], [11])     # a final save replaces both

    def test_the_wire_check_refuses_a_bad_checkpoint_report(self):
        good = {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 4, "role": "source", "sha256": "c" * 64,
                "sizeBytes": 10, "kind": "checkpoint", "seq": 3, "savedAt": "2026-12-23T14:30:00Z"}
        encode_request("snapshots/report", good)
        for bad in ({"kind": "partial"}, {"seq": 0}, {"seq": "3"}, {"savedAt": ""}, {"savedAt": "x" * 41}):
            with self.subTest(bad=bad), self.assertRaises(ProtocolError):
                encode_request("snapshots/report", {**good, **bad})


# The gate --------------------------------------------------------------------------------------------------------

class GateTests(unittest.TestCase):
    def test_on_only_for_a_2_14_site_that_the_heartbeat_offered_them_to(self):
        self.assertEqual(CHECKPOINT_SITE_MINOR, 14)
        enabled = crew_checkpoints.enabled
        self.assertTrue(enabled(SimpleNamespace(crew_checkpoints=True, site_minor=14)))
        self.assertTrue(enabled(SimpleNamespace(crew_checkpoints=True, site_minor=15)))
        for device in (SimpleNamespace(crew_checkpoints=True, site_minor=13), SimpleNamespace(site_minor=14),
                       SimpleNamespace(crew_checkpoints=False, site_minor=14), None,
                       SimpleNamespace(crew_checkpoints=True, site_minor="14")):
            self.assertFalse(enabled(device), device)

    def test_the_heartbeat_offers_crew_checkpoints_only_to_a_2_14_site(self):
        from sharever_connect.device_protocol import validate
        from sharever_connect.device_store import Credential
        from tests.test_device import ID, OLD, SCOPES, TIME, Fixture, stamp, wire

        fixture = Fixture()
        session = fixture.session()
        session.command_worker_enabled = True
        fixture.credential = Credential(ID, OLD, stamp(TIME + 90 * 86400), SCOPES, "0.2.0", False)
        session.start()

        def beat(minor):
            request = fixture.requests[-1]
            request[3](wire("heartbeat", 200, {
                "serverTime": stamp(TIME + fixture.tick), "pendingCommands": 0, "nextHeartbeatSec": 5,
                "credentialExpiresAt": stamp(TIME + 90 * 86400), "uncertainCommands": [], "supersededWorlds": [],
                "contractMinor": minor, "handovers": []}))
            fixture.advance(5)
            fixture.advance(5)
            return fixture.requests[-1][1]

        sent = beat(13)
        sent = beat(13)
        self.assertIn("appParity", sent["reported"]["capabilities"]["features"])
        self.assertNotIn("crewCheckpoints", sent["reported"]["capabilities"]["features"])
        self.assertFalse(session.crew_checkpoints)
        self.assertFalse(crew_checkpoints.enabled(session))
        self.assertEqual(sent["reported"]["capabilities"]["contractMinor"], 13)
        sent = beat(14)
        self.assertIn("crewCheckpoints", sent["reported"]["capabilities"]["features"])
        self.assertEqual(sent["reported"]["capabilities"]["contractMinor"], 13)   # Connect's own minor stays
        self.assertTrue(crew_checkpoints.enabled(session))
        validate("Heartbeat", sent)
        errors = [e.message for e in Draft202012Validator(SITE["schemas"]["Heartbeat"]).iter_errors(sent)]
        self.assertEqual(errors, [])
        sent = beat(13)                                            # the site went back: off again
        self.assertNotIn("crewCheckpoints", sent["reported"]["capabilities"]["features"])
        self.assertFalse(crew_checkpoints.enabled(session))
        sent = beat(14)                                            # published again: on again
        self.assertIn("crewCheckpoints", sent["reported"]["capabilities"]["features"])
        self.assertTrue(crew_checkpoints.enabled(session))


# Crew PCs --------------------------------------------------------------------------------------------------------

@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class CrewStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.source = World(KEY, "TheIsland", "Crew Island", str(self.root / "host"), has_verified_save=True,
                            studio=True, managed_epoch=4, session_name="Crew Island")
        self.store = ReplicaStore(self.root / "replicas")
        self.count = 0

    def package(self, kind=None, content=None):
        self.count += 1
        write_saves(self.source, content or b"c%04d" % self.count)
        snapshot, _ = world_saves.take(self.source, "autosave")
        return world_handoff.export_package(self.source, snapshot, self.root / f"out{self.count}", world_id=WORLD_ID,
                                            host_epoch=4, kind=kind)

    def accept(self, package):
        return self.store.accept(WORLD_ID, package.path, package.sha256, package.size)

    def test_a_checkpoint_is_kept_apart_and_never_reported_as_a_crew_copy(self):
        final = self.package()
        self.accept(final)
        checkpoint = self.package("checkpoint")
        self.accept(checkpoint)
        self.assertEqual(self.store.newest(WORLD_ID)["sha256"], final.sha256)   # the final save stays the copy
        self.assertEqual(self.store.fingerprints()[WORLD_ID]["sha256"], final.sha256)
        self.assertEqual([item["sha256"] for item in self.store.copies(WORLD_ID)], [final.sha256])
        held = self.store.checkpoint(WORLD_ID)
        self.assertEqual((held["sha256"], held["seq"], held["hostEpoch"]), (checkpoint.sha256, checkpoint.seq, 4))
        self.assertEqual(world_handoff.read_package(held["path"]).kind, "checkpoint")

    def test_only_a_newer_checkpoint_is_kept_and_a_newer_final_save_clears_it(self):
        first = self.package("checkpoint")
        second = self.package("checkpoint")
        spare = Path(shutil.copy(second.path, self.root / ("spare" + world_handoff.SUFFIX)))
        self.accept(second)
        with self.assertRaises(world_handoff.StaleHandoff):
            self.accept(first)                                     # older than the kept checkpoint
        self.assertEqual(self.store.checkpoint(WORLD_ID)["sha256"], second.sha256)
        final = self.package()
        self.accept(final)
        self.assertIsNone(self.store.checkpoint(WORLD_ID))
        self.assertIsNone(self.store.checkpoint(WORLD_ID, any_age=True))
        with self.assertRaises(world_handoff.StaleHandoff):
            self.store.accept(WORLD_ID, spare, second.sha256, second.size)   # not newer than the final save
        self.assertFalse(first.path.exists() or spare.exists())   # refused files are removed

    def test_after_a_restart_the_checkpoint_folder_is_never_reported(self):
        """Rule 1, crew side: the folder is read again, replicas still names the final copy only."""
        final = self.package()
        self.accept(final)
        checkpoint = self.package("checkpoint")
        self.accept(checkpoint)
        again = ReplicaStore(self.root / "replicas")
        expected = {WORLD_ID: {"sha256": final.sha256, "sizeBytes": final.size, "hostEpoch": 4,
                               "savedAt": final.created_at}}
        self.assertEqual(again.fingerprints(), expected)
        self.assertEqual(reported_replicas(again), expected)
        self.assertEqual(again.checkpoint(WORLD_ID)["sha256"], checkpoint.sha256)   # kept, apart
        self.assertNotIn(checkpoint.sha256, json.dumps(reported_replicas(again)))
        only = ReplicaStore(self.root / "only")
        lone = self.package("checkpoint")
        only.accept(WORLD_ID, lone.path, lone.sha256, lone.size)
        only = ReplicaStore(self.root / "only")
        self.assertEqual((only.worlds(), only.fingerprints(), reported_replicas(only)), ((), {}, {}))
        self.assertEqual(only.checkpoint(WORLD_ID)["sha256"], lone.sha256)

    def test_forgetting_the_checkpoint_removes_only_it(self):
        final = self.package()
        self.accept(final)
        self.accept(self.package("checkpoint"))
        self.store.forget_checkpoint(WORLD_ID)
        self.assertIsNone(self.store.checkpoint(WORLD_ID, any_age=True))
        self.assertFalse((self.root / "replicas" / WORLD_ID / CHECKPOINT_DIR).exists())
        self.assertEqual(self.store.newest(WORLD_ID)["sha256"], final.sha256)

    def test_an_older_connect_reads_a_checkpoint_package_as_a_plain_save(self):
        checkpoint = self.package("checkpoint")
        with zipfile_open(checkpoint.path) as archive:
            metadata = json.loads(archive.read(world_handoff.METADATA))
        self.assertEqual(metadata["kind"], "checkpoint")           # a top-level key, which older versions ignore
        final = self.package()
        with zipfile_open(final.path) as archive:
            self.assertNotIn("kind", json.loads(archive.read(world_handoff.METADATA)))


def zipfile_open(path):
    import zipfile
    return zipfile.ZipFile(path)


class FakeCrewSocial:
    available = True
    crew = True

    def __init__(self, engine):
        self.engine, self.calls, self.holds = engine, [], None

    def claim_host(self, world_id, continue_from_last, callback, **extra):
        self.holds = extra.get("holds")
        self.calls.append((world_id, continue_from_last))
        callback(5, None, None)
        return True


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class ClearAndStartTests(unittest.TestCase):
    """Clear and start here continues from the newest checkpoint this PC holds when it is newer than its last
    final save, and only with sharever.app's checkpoint info."""

    def setUp(self):
        from sharever_connect.ark_hosting import ArkHosting
        from sharever_connect.crew_hosting import CrewHosting
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        source = World(KEY, "TheIsland", "Crew Island", str(self.root / "host"), has_verified_save=True, studio=True,
                       managed_epoch=4, session_name="Crew Island")
        write_saves(source, b"final-sv")
        final = world_handoff.export_package(source, world_saves.take(source, "pre-stop")[0], self.root / "o1",
                                             world_id=WORLD_ID, host_epoch=4)
        write_saves(source, b"checkpnt")
        self.checkpoint = world_handoff.export_package(source, world_saves.take(source, "autosave")[0],
                                                       self.root / "o2", world_id=WORLD_ID, host_epoch=4,
                                                       kind="checkpoint")
        self.final = final
        self.store = ReplicaStore(self.root / "replicas")
        self.store.accept(WORLD_ID, final.path, final.sha256, final.size)
        self.store.accept(WORLD_ID, self.checkpoint.path, self.checkpoint.sha256, self.checkpoint.size)
        self.install = self.root / "here"
        (self.install / "server").mkdir(parents=True)
        (self.root / "state").mkdir()
        self.engine = ArkHosting(self.root / "state" / "ark-local-worlds.json", lambda evidence: None)
        self.social = FakeCrewSocial(self.engine)
        self.crew = CrewHosting(self.engine, self.store, lambda: self.install, run_now, self.social)
        self.answers = []

    def map_bytes(self):
        return (self.engine.worlds[KEY].directory / "TheIsland.ark").read_bytes()[:8]

    def test_it_continues_from_the_newer_checkpoint(self):
        self.crew.use_checkpoint(WORLD_ID, {"seq": self.checkpoint.seq, "savedAt": 0.0})
        self.assertTrue(self.crew.start_here(WORLD_ID, lambda *a: self.answers.append(a), continue_from_last=True,
                                             need_copy=False))
        self.assertEqual(self.answers, [(5, None, None)])
        self.assertEqual(self.social.holds, {"sha256": self.checkpoint.sha256, "sizeBytes": self.checkpoint.size})
        self.assertEqual(self.map_bytes(), b"checkpnt")

    def test_without_the_servers_checkpoint_info_it_continues_from_the_final_save(self):
        self.crew.use_checkpoint(WORLD_ID, None)
        self.crew.start_here(WORLD_ID, lambda *a: self.answers.append(a), continue_from_last=True, need_copy=False)
        self.assertEqual(self.social.holds["sha256"], self.final.sha256)
        self.assertEqual(self.map_bytes(), b"final-sv")

    def test_a_checkpoint_newer_than_the_server_knows_isnt_used(self):
        self.crew.use_checkpoint(WORLD_ID, {"seq": self.checkpoint.seq - 1, "savedAt": 0.0})
        self.crew.start_here(WORLD_ID, lambda *a: self.answers.append(a), continue_from_last=True, need_copy=False)
        self.assertEqual(self.social.holds["sha256"], self.final.sha256)

    def test_a_plain_start_never_uses_a_checkpoint(self):
        self.crew.use_checkpoint(WORLD_ID, {"seq": self.checkpoint.seq, "savedAt": 0.0})
        self.crew.start_here(WORLD_ID, lambda *a: self.answers.append(a), need_copy=False)
        self.assertEqual(self.social.holds["sha256"], self.final.sha256)

    # With the fake sharever.app 2.14 ----------------------------------------------------------------------------

    def site(self):
        """The host reported its final save, then the checkpoint; this PC ("crew") asks through the site."""
        site = FakeSite()
        saved = "2026-12-23T14:30:00+00:00"
        report = {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 4, "role": "source", "savedAt": saved}
        self.final_id = site.report("host-pc", {**report, "sha256": self.final.sha256, "sizeBytes": self.final.size,
                                                "seq": self.final.seq})[1]["snapshotId"]
        self.checkpoint_id = site.report("host-pc", {
            **report, "sha256": self.checkpoint.sha256, "sizeBytes": self.checkpoint.size, "kind": "checkpoint",
            "seq": self.checkpoint.seq})[1]["snapshotId"]
        self.crew.social = self.social = SiteSocial(site, "crew")
        return site

    def listed(self, site):
        """The world as worlds/get lists it to this PC, stuck and clearable."""
        return {**site.get("crew", WORLD_ID)[1], "worldId": WORLD_ID, "name": "Crew Island",
                "startLock": {"reason": "stuck", "clearable": True}}

    def clear_and_start(self, site, gate=True):
        """The real Clear and start here of the Worlds page, with this PC's CrewHosting behind it."""
        from sharever_connect.views import web_worlds
        view = SimpleNamespace(checkpoints_on=lambda: gate, window=lambda: None, ctx=SimpleNamespace(crew=self.crew))
        view.start = lambda world, continue_from_last=False: self.crew.start_here(
            WORLD_ID, lambda *a: self.answers.append(a), continue_from_last=continue_from_last, need_copy=False)
        with mock.patch.object(web_worlds, "confirm", return_value=True):
            web_worlds.WebWorlds.clear_and_start(view, self.listed(site))

    def state(self, site):
        """Everything a refused claim must leave alone: every file, this PC's world list, the site."""
        import copy
        return (tree(self.root), dict(self.engine.worlds), copy.deepcopy(site.worlds))

    def test_the_claim_from_the_checkpoint_is_one_step(self):
        site = self.site()
        self.clear_and_start(site)
        self.assertEqual(self.answers, [(5, None, None)])
        self.assertEqual(self.social.claims, [({"worldId": WORLD_ID, "continueFromLastSave": True, "holds": {
            "sha256": self.checkpoint.sha256, "sizeBytes": self.checkpoint.size}}, 200)])   # one request, no more
        world = site.worlds[WORLD_ID]
        self.assertEqual((world["epoch"], world["host"], world["checkpoint"], world["rollback"]),
                         (5, "crew", None, None))
        self.assertEqual(world["latest"]["sha256"], self.checkpoint.sha256)
        self.assertEqual(self.map_bytes(), b"checkpnt")
        self.assertIsNone(self.store.checkpoint(WORLD_ID, any_age=True))   # this PC's save now, no checkpoint left
        self.assertEqual(self.store.newest(WORLD_ID)["sha256"], self.final.sha256)
        self.assertEqual(self.crew.checkpoint_info, {})

    def test_nothing_is_brought_in_before_sharever_app_says_yes(self):
        site = self.site()
        seen = []
        real, start = site.claim, self.state(site)

        def claim(*args, **kwargs):
            seen.append(self.state(site) == start)
            return real(*args, **kwargs)

        site.claim = claim
        self.clear_and_start(site)
        self.assertEqual(seen, [True])                             # the claim went out with this PC untouched
        self.assertEqual(self.map_bytes(), b"checkpnt")

    def test_a_refused_claim_leaves_this_pc_exactly_as_it_was(self):
        from sharever_connect.social_qt import CONFLICT_REASONS
        site = self.site()
        site.worlds[WORLD_ID]["lock"] = "active"                   # its host is alive after all
        for prepared in (False, True):
            if prepared:   # this PC holds the world already, from its last final save
                self.crew.social = FakeCrewSocial(self.engine)
                self.crew.start_here(WORLD_ID, lambda *a: None, need_copy=False)
                self.assertEqual(self.map_bytes(), b"final-sv")
                self.crew.social = self.social
            before = self.state(site)
            self.answers.clear()
            with self.subTest(prepared=prepared):
                self.clear_and_start(site)
                self.assertEqual(self.answers, [(None, CONFLICT_REASONS["active"], "running_elsewhere")])
                self.assertEqual(self.social.claims[-1][1], 409)
                self.assertEqual(self.social.claims[-1][0]["holds"]["sha256"], self.checkpoint.sha256)
                self.assertEqual(self.state(site), before)
                self.assertEqual(self.store.checkpoint(WORLD_ID)["sha256"], self.checkpoint.sha256)   # still kept
                self.assertIsNone(self.crew.starting)
                self.assertEqual(self.crew.checkpoint_info, {})    # listed for that one try only
        self.assertEqual(self.map_bytes(), b"final-sv")
        # It can still be continued from the checkpoint once sharever.app allows it.
        site.worlds[WORLD_ID]["lock"] = None
        self.answers.clear()
        self.clear_and_start(site)
        self.assertEqual(self.answers, [(5, None, None)])
        self.assertEqual(self.map_bytes(), b"checkpnt")

    def test_every_refusal_of_a_checkpoint_claim_is_handled_like_a_normal_claims(self):
        """conflict (active, busy, final_save_pending, stuck), fenced, forbidden, needs_latest_save, rate_limited:
        the same words and codes as any refused claim, one request, and this PC untouched each time."""
        from sharever_connect.social_qt import CLAIM_ERRORS, CONFLICT_REASONS
        newest = {"sha256": "a" * 64, "sizeBytes": 10, "hostEpoch": 4, "savedAt": "2026-12-23T15:00:00Z"}
        cases = (
            ({"lock": "active"}, 409, "running_elsewhere", CONFLICT_REASONS["active"]),
            ({"lock": "busy"}, 409, "starting_elsewhere", CONFLICT_REASONS["busy"]),
            ({"lock": "final_save_pending"}, 409, "final_save_pending",
             "Waiting for the PC that hosted it to finish saving…"),
            ({"lock": "stuck"}, 409, "fenced", CONFLICT_REASONS["stuck"]),
            ({"lock": "fenced"}, 409, "fenced", CLAIM_ERRORS["fenced"]),
            ({"viewers": {"crew"}}, 403, "forbidden", CLAIM_ERRORS["forbidden"]),
            ("needs_latest_save", 409, "needs_latest_save", CLAIM_ERRORS["needs_latest_save"]),
            ("rate_limited", 429, "rate_limited", CLAIM_ERRORS["rate_limited"]),
        )
        for how, status, code, text in cases:
            site = self.site()
            if how == "needs_latest_save":
                real = site.claim
                site.claim = lambda *a, **k: (real(*a, **k) and None) or (409, {"error": "needs_latest_save",
                                                                               "latest": newest})
                site.worlds[WORLD_ID]["lock"] = "busy"             # the real call refuses too: nothing changes
            elif how == "rate_limited":
                site.claims["crew"] = 20                           # the 21st this minute
            else:
                site.worlds[WORLD_ID].update(how)
            before = self.state(site)
            self.answers.clear()
            with self.subTest(code=code, how=how):
                self.clear_and_start(site)
                self.assertEqual(self.answers, [(None, text, code)])
                body, answered = self.social.claims[-1]
                self.assertEqual((answered, len(self.social.claims)), (status, 1))   # asked once, no retry
                self.assertEqual(body["holds"]["sha256"], self.checkpoint.sha256)
                self.assertEqual(self.state(site), before)
                self.assertEqual(self.store.checkpoint(WORLD_ID)["sha256"], self.checkpoint.sha256)
                self.assertEqual((self.crew.starting, self.crew.waiting, self.crew.checkpoint_info), (None, {}, {}))

    def test_after_a_checkpoint_start_the_new_host_reports_it_as_a_final_save_and_it_is_listed(self):
        """2c: the claim gives it no world_snapshots row; this PC's ordinary final report does."""
        site = self.site()
        device = SiteDevice(site, "crew")
        reports = SaveReports(device)
        reports.checkpoints = lambda: True
        self.crew.reports = reports
        self.clear_and_start(site)
        self.assertEqual(self.answers, [(5, None, None)])
        listed = [item["sha256"] for item in site.snapshots("crew", WORLD_ID)[1]["snapshots"]]
        self.assertEqual(listed, [self.final.sha256])              # not yet: the claim alone lists nothing
        self.assertEqual(site.worlds[WORLD_ID]["copies"], {self.checkpoint.sha256})   # the claimer's replica row
        reports.tick()
        (sent, status), = device.sent
        self.assertEqual(status, 200)
        self.assertEqual(sent, {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 5, "role": "source",
                                "sha256": self.checkpoint.sha256, "sizeBytes": self.checkpoint.size,
                                "seq": self.checkpoint.seq, "savedAt": self.checkpoint.created_at})   # no kind
        listed = site.snapshots("crew", WORLD_ID)[1]["snapshots"]
        self.assertEqual([item["sha256"] for item in listed], [self.checkpoint.sha256, self.final.sha256])
        self.assertEqual(listed[0]["role"], "source")
        self.assertTrue(reports.reported(self.checkpoint.sha256))
        for _ in range(3):
            reports.tick()
        self.assertEqual(len(device.sent), 1)                      # once
        # A refused claim reports nothing.
        site = self.site()
        device = SiteDevice(site, "crew")
        self.crew.reports = reports = SaveReports(device)
        reports.checkpoints = lambda: True
        site.worlds[WORLD_ID]["lock"] = "active"
        self.clear_and_start(site)
        reports.tick()
        self.assertEqual((reports.queue, device.sent), ([], []))

    def test_to_a_2_13_site_the_report_after_a_start_from_the_named_latest_save_has_no_new_field(self):
        site = self.site()
        self.clear_and_start(site)                                 # (no reports wired: nothing queued)
        again = SaveReports(SiteDevice(site, "crew"))              # the gate is off by default
        self.assertTrue(again.source(WORLD_ID, {"sha256": "b" * 64, "sizeBytes": 9, "hostEpoch": 5,
                                                "savedAt": "2026-12-23T15:00:00Z"}, final=True, seq=3))
        again.tick()
        self.assertEqual(set(again.device.sent[0][0]), {"contract", "worldId", "hostEpoch", "role", "sha256",
                                                        "sizeBytes"})

    def test_a_stale_checkpoint_kept_here_is_never_offered(self):
        """The listing names the package (sha256, hostEpoch): another package, a lower seq or an older epoch here
        means Clear and start here continues from the final save, as if no checkpoint existed."""
        mine = {"seq": self.checkpoint.seq, "savedAt": 0.0, "sha256": self.checkpoint.sha256, "hostEpoch": 4}
        for stale in ({"sha256": "9" * 64}, {"hostEpoch": 5}, {"seq": self.checkpoint.seq + 1},
                      {"seq": self.checkpoint.seq + 1, "sha256": None}, {"seq": self.checkpoint.seq + 1, "hostEpoch": None},
                      {"sha256": "9" * 64, "hostEpoch": None}, {"hostEpoch": 5, "sha256": None}):
            info = {key: value for key, value in {**mine, **stale}.items() if value is not None}
            self.crew.use_checkpoint(WORLD_ID, info)
            self.assertIsNone(self.crew.newer_checkpoint(WORLD_ID, None), info)
        for same in (mine, {**mine, "sizeBytes": self.checkpoint.size}):
            self.crew.use_checkpoint(WORLD_ID, same)
            self.assertEqual(self.crew.newer_checkpoint(WORLD_ID, None)["sha256"], self.checkpoint.sha256)
        # Without the two fields: as before, an older checkpoint kept here may still be the one to continue from.
        self.crew.use_checkpoint(WORLD_ID, {"seq": self.checkpoint.seq + 1, "savedAt": 0.0})
        self.assertEqual(self.crew.newer_checkpoint(WORLD_ID, None)["sha256"], self.checkpoint.sha256)

    def test_with_a_stale_checkpoint_clear_and_start_here_continues_from_the_final_save(self):
        site = self.site()
        newer = {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 4, "role": "source", "sha256": "9" * 64,
                 "sizeBytes": 123, "kind": "checkpoint", "seq": self.checkpoint.seq + 1,
                 "savedAt": "2026-12-23T15:00:00+00:00"}
        self.assertEqual(site.report("host-pc", newer)[0], 200)    # a checkpoint this PC never received
        listed = self.listed(site)["checkpoint"]
        self.assertEqual((listed["sha256"], listed["hostEpoch"]), ("9" * 64, 4))
        self.clear_and_start(site)
        self.assertEqual(self.answers, [(5, None, None)])
        self.assertEqual(self.social.claims[-1][0]["holds"]["sha256"], self.final.sha256)
        self.assertEqual(self.map_bytes(), b"final-sv")
        self.assertEqual(self.store.checkpoint(WORLD_ID)["sha256"], self.checkpoint.sha256)   # untouched
        # An older site listing (no sha256, no hostEpoch): today's behaviour.
        site = self.site()
        site.identify = False
        self.assertEqual(site.report("host-pc", newer)[0], 200)
        self.assertNotIn("sha256", self.listed(site)["checkpoint"])
        self.answers.clear()
        self.setUp_again()
        self.crew.social = self.social
        self.clear_and_start(site)
        self.assertEqual(self.social.claims[-1][0]["holds"]["sha256"], self.checkpoint.sha256)

    def setUp_again(self):
        """A fresh PC with the same two packages kept (the first start above brought the final save in)."""
        from sharever_connect.ark_hosting import ArkHosting
        from sharever_connect.crew_hosting import CrewHosting
        self.install = self.root / "here2"
        (self.install / "server").mkdir(parents=True)
        (self.root / "state2").mkdir()
        self.engine = ArkHosting(self.root / "state2" / "ark-local-worlds.json", lambda evidence: None)
        self.crew = CrewHosting(self.engine, self.store, lambda: self.install, run_now, self.social)

    def test_a_checkpoint_that_cant_be_brought_in_after_the_yes_is_said_and_the_next_start_uses_it(self):
        from sharever_connect.crew_hosting import CHECKPOINT_NOT_PLACED
        site = self.site()
        with mock.patch.object(self.engine, "import_handover", side_effect=OSError(28, "No space left on device")), \
                self.assertLogs("sharever_connect.crew_hosting", "WARNING"):
            self.clear_and_start(site)
        self.assertEqual(self.answers, [(None, CHECKPOINT_NOT_PLACED + " Check free space and try again.", "copy")])
        self.assertEqual(site.worlds[WORLD_ID]["host"], "crew")
        self.assertEqual(self.engine.worlds, {})
        held = self.store.checkpoint(WORLD_ID, any_age=True)
        self.assertEqual(held["sha256"], self.checkpoint.sha256)   # kept for the next try
        # sharever.app names it the world's latest save now: Start brings exactly it in.
        self.answers.clear()
        latest = {"sha256": self.checkpoint.sha256, "sizeBytes": self.checkpoint.size}
        self.assertIsNone(site.get("crew", WORLD_ID)[1]["checkpoint"])
        self.crew.start_here(WORLD_ID, lambda *a: self.answers.append(a), need_copy=False, latest=latest)
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertEqual(self.social.claims[-1][0]["holds"]["sha256"], self.checkpoint.sha256)
        self.assertEqual(self.map_bytes(), b"checkpnt")
        self.assertIsNone(site.worlds[WORLD_ID]["rollback"])

    def test_once_the_listing_drops_the_checkpoint_it_is_no_longer_offered(self):
        """Rule 3, this PC's side: the card line goes, and Clear and start here continues from the final save."""
        from sharever_connect.views.web_worlds import WebWorlds
        site = self.site()
        view = SimpleNamespace(checkpoints_on=lambda: True)
        lock = {"reason": "stuck", "clearable": True}
        self.assertIn("Last checkpoint:", WebWorlds.checkpoint_line(view, self.listed(site), lock))
        self.assertIsNotNone(crew_checkpoints.read(self.listed(site)))
        # The host came back and sent a newer finalSave heartbeat: the site clears the checkpoint.
        newer = {"sha256": self.final.sha256, "sizeBytes": self.final.size, "hostEpoch": 4,
                 "savedAt": "2026-12-23T15:00:00+00:00"}
        site.heartbeat("host-pc", {"worlds": {WORLD_ID: {"latestSave": newer, "finalSave": True}}})
        self.assertIsNone(site.get("crew", WORLD_ID)[1]["checkpoint"])
        self.assertEqual(WebWorlds.checkpoint_line(view, self.listed(site), lock), "")
        self.crew.use_checkpoint(WORLD_ID, {"seq": self.checkpoint.seq, "savedAt": 0.0})   # what an older look left
        self.clear_and_start(site)
        self.assertEqual(self.answers, [(5, None, None)])
        holds = self.social.claims[-1][0]["holds"]
        self.assertEqual(holds["sha256"], self.final.sha256)       # the checkpoint on disk is not used
        self.assertEqual(self.map_bytes(), b"final-sv")
        self.assertIsNone(site.worlds[WORLD_ID]["rollback"])

    def test_the_listed_checkpoint_is_for_one_clear_and_start_here_only(self):
        self.crew.use_checkpoint(WORLD_ID, {"seq": self.checkpoint.seq, "savedAt": 0.0})
        self.crew.start_here(WORLD_ID, lambda *a: self.answers.append(a), need_copy=False)   # a plain Start ends
        self.assertEqual(self.crew.checkpoint_info, {})
        self.crew.start_here(WORLD_ID, lambda *a: self.answers.append(a), continue_from_last=True, need_copy=False)
        self.assertEqual(self.social.holds["sha256"], self.final.sha256)   # a later continue never uses old news

    def test_another_package_with_the_listed_number_isnt_the_checkpoint(self):
        info = {"seq": self.checkpoint.seq, "savedAt": 0.0, "sizeBytes": self.checkpoint.size + 1}
        self.crew.use_checkpoint(WORLD_ID, info)
        self.assertIsNone(self.crew.newer_checkpoint(WORLD_ID, None))
        self.crew.use_checkpoint(WORLD_ID, {**info, "sizeBytes": self.checkpoint.size})
        self.assertEqual(self.crew.newer_checkpoint(WORLD_ID, None)["sha256"], self.checkpoint.sha256)

    def test_a_checkpoint_is_never_reported_as_a_crew_copy_and_a_404_is_dropped_for_good(self):
        """Rule 2, this PC's side."""
        from sharever_connect.save_reports import _valid
        site = self.site()
        device = SiteDevice(site, "crew")
        reports = SaveReports(device)
        reports.checkpoints = lambda: True
        self.crew.reports = reports
        named = {"snapshotId": self.checkpoint_id, "sha256": self.checkpoint.sha256, "sizeBytes": self.checkpoint.size,
                 "hostEpoch": 4}
        self.assertFalse(self.crew.copied(WORLD_ID, named))        # never queued
        self.assertFalse(reports.crew_copy(WORLD_ID, {**named, "kind": "checkpoint"}, self.checkpoint_id))
        self.assertEqual((reports.queue, device.sent), ([], []))
        # If one ever went out all the same: 404, dropped, never sent again.
        self.assertTrue(reports.crew_copy(WORLD_ID, named, self.checkpoint_id))
        with self.assertLogs("sharever_connect.save_reports", "INFO"):
            reports.tick()
        self.assertEqual([status for _, status in device.sent], [404])
        self.assertEqual((reports.queue, reports.failures, reports.next_try), ([], 0, 0.0))
        self.assertFalse(reports.reported(self.checkpoint.sha256))
        for _ in range(5):
            reports.tick()
        self.assertEqual(len(device.sent), 1)
        self.assertEqual(site.worlds[WORLD_ID]["copies"], set())
        # A real crew copy (the final save) still goes through.
        final = {"snapshotId": self.final_id, "sha256": self.final.sha256, "sizeBytes": self.final.size, "hostEpoch": 4}
        self.assertTrue(self.crew.copied(WORLD_ID, final))
        reports.tick()
        self.assertEqual(device.sent[-1][1], 200)
        self.assertEqual(site.worlds[WORLD_ID]["copies"], {self.final.sha256})
        # A crew copy that names a kind never comes back from disk either.
        self.assertTrue(_valid(device.sent[-1][0]))
        self.assertFalse(_valid({**device.sent[-1][0], "kind": "checkpoint"}))


class ChoiceCardTests(unittest.TestCase):
    """The Clear and start here card adds one line, only with what sharever.app sent, only with the gate on."""

    SAVED = datetime(2026, 12, 23, 14, 30, tzinfo=timezone.utc)

    def world(self, **checkpoint):
        return {"worldId": WORLD_ID, "name": "Crew Island", "checkpoint": checkpoint} if checkpoint else \
            {"worldId": WORLD_ID, "name": "Crew Island"}

    def view(self, gate=True):
        from sharever_connect.views.web_worlds import WebWorlds
        fake = SimpleNamespace(checkpoints_on=lambda: gate, blocks=[], started=[])
        fake.checkpoint_line = lambda world, lock=None: WebWorlds.checkpoint_line(fake, world, lock)
        fake.block = lambda world, title, text, actions=(): fake.blocks.append(text)
        return fake

    def local(self, when):
        return when.astimezone().strftime("%H:%M")

    def test_the_line_with_both_times(self):
        world = self.world(seq=7, savedAt=self.SAVED.isoformat(),
                           hostLastSeenAt=(self.SAVED + timedelta(minutes=25)).isoformat().replace("+00:00", "Z"))
        line = crew_checkpoints.line(crew_checkpoints.read(world))
        self.assertEqual(line, f"Last checkpoint: {self.local(self.SAVED)}, 25 minutes before the host went quiet.")

    def test_what_isnt_known_is_left_out(self):
        line = crew_checkpoints.line(crew_checkpoints.read(self.world(seq=7, savedAt=self.SAVED.isoformat())))
        self.assertEqual(line, f"Last checkpoint: {self.local(self.SAVED)}.")
        for bad in ({"seq": 0, "savedAt": self.SAVED.isoformat()}, {"seq": 7}, {"seq": "7", "savedAt": "x"},
                    {"seq": 7, "savedAt": "2026-12-23T14:30:00"}, {"savedAt": self.SAVED.isoformat()}):
            self.assertIsNone(crew_checkpoints.read(self.world(**bad)), bad)
        self.assertIsNone(crew_checkpoints.read(self.world()))
        self.assertIsNone(crew_checkpoints.read({"checkpoint": None}))
        weird = crew_checkpoints.read(self.world(seq=7, savedAt=self.SAVED.isoformat(), hostLastSeenAt="soon",
                                                 sizeBytes=-1, hostDeviceId=5))
        self.assertEqual(set(weird), {"seq", "savedAt"})

    def test_the_card_shows_it_only_with_the_servers_field_and_the_gate_on(self):
        from sharever_connect.views.web_worlds import WebWorlds
        lock = {"reason": "stuck", "clearable": True, "detail": "final_save_unconfirmed", "deviceName": "Anna"}
        with_field = self.world(seq=7, savedAt=self.SAVED.isoformat())
        view = self.view()
        WebWorlds.block_stuck(view, with_field, "Crew Island", lock)
        self.assertTrue(view.blocks[-1].endswith(f" Last checkpoint: {self.local(self.SAVED)}."))
        WebWorlds.block_stuck(view, self.world(), "Crew Island", lock)
        self.assertNotIn("checkpoint", view.blocks[-1].lower())
        off = self.view(gate=False)
        WebWorlds.block_stuck(off, with_field, "Crew Island", lock)
        self.assertNotIn("checkpoint", off.blocks[-1].lower())
        WebWorlds.block_stuck(view, with_field, "Crew Island", {**lock, "clearable": False})
        self.assertNotIn("checkpoint", view.blocks[-1].lower())   # no Clear and start here: no line

    def test_clear_and_start_hands_the_servers_checkpoint_to_the_start(self):
        from sharever_connect.views import web_worlds
        crew = SimpleNamespace(given=[], use_checkpoint=lambda world_id, info: crew.given.append((world_id, info)))
        for gate, field, expect in ((True, True, 7), (True, False, None), (False, True, None)):
            view = self.view(gate)
            view.ctx = SimpleNamespace(crew=crew)
            view.window = lambda: None
            view.start = lambda world, continue_from_last=False: view.started.append(continue_from_last)
            world = self.world(seq=7, savedAt=self.SAVED.isoformat()) if field else self.world()
            world["startLock"] = {"reason": "stuck", "clearable": True}
            with mock.patch.object(web_worlds, "confirm", return_value=True):
                web_worlds.WebWorlds.clear_and_start(view, world)
            info = crew.given[-1][1]
            self.assertEqual(info["seq"] if info else None, expect)
            self.assertEqual(view.started, [True])


# The server side, as the fake sharever.app 2.14 does it (docs/server-change-crew-checkpoints.md) ------------------

class FakeSite:
    """snapshots/report, heartbeat, worlds/get and worlds/claimHost as sharever.app 2.14 built them
    (docs/server-change-crew-checkpoints.md, "As built on the site"). ``minor`` 13: an old site.
    Devices and users share one name here ("host-pc", "crew", "owner")."""

    def __init__(self, minor=14):
        self.minor = minor
        self.features = {"host-pc": {"crewCheckpoints"}}   # device -> what its latest heartbeat advertised
        self.seen = {}                                      # device -> the time of its last heartbeat (ISO)
        self.size = True                                    # False: worlds/get leaves the optional sizeBytes out
        self.identify = True                                # False: no sha256/hostEpoch in the listing (optional)
        self.claims = {}                                    # device -> claims this minute (20 allowed)
        # None: a site that doesn't say who has a save now. Else SHA-256 -> the devices that have it: each row names
        # its PC (deviceId, ownedByYou, available), and latestSaveHeld says whether any PC has the newest save.
        self.have = None
        # "lock": None (its holder is gone: the world may be claimed) or the conflict reason a claim answers with:
        # "active" (a live host), "busy", "final_save_pending", "stuck"; or "fenced". "viewers" can't host.
        self.worlds = {WORLD_ID: {"epoch": 4, "host": "host-pc", "owner": "owner", "members": {"owner", "crew"},
                                  "final": None, "latest": None, "checkpoint": None, "sources": [],
                                  "snapshots": {}, "copies": set(), "rollback": None, "lock": None, "rows": [],
                                  "viewers": set()}}

    def heartbeat(self, device, reported, at=None):
        """(status, body) for a heartbeat. A latestSave or replicas entry naming the stored checkpoint is ignored;
        a newer finalSave clears the checkpoint."""
        if at is not None:
            self.seen[device] = at
        self.features[device] = set((reported.get("capabilities") or {}).get("features") or ())
        if self.minor >= 14:
            for world_id, entry in (reported.get("worlds") or {}).items():
                world, save = self.worlds.get(world_id), entry.get("latestSave")
                if world is None or not save or device != world["host"]:
                    continue
                checkpoint = world["checkpoint"]
                if checkpoint and save["sha256"] == checkpoint["sha256"]:
                    continue                                       # a checkpoint is never the latest save
                if entry.get("finalSave") is True:
                    world["latest"] = {key: save[key] for key in ("sha256", "sizeBytes", "savedAt")}
                    # Cleared when it is from an epoch before the world's own (not latestSave.hostEpoch), or when
                    # this final save is as new as it or newer.
                    if checkpoint and (checkpoint["epoch"] < world["epoch"] or crew_checkpoints._when(
                            save["savedAt"]) >= crew_checkpoints._when(checkpoint["savedAt"])):
                        world["checkpoint"] = None
            for world_id, copy in (reported.get("replicas") or {}).items():
                world = self.worlds.get(world_id)
                if world is None or (world["checkpoint"] and copy["sha256"] == world["checkpoint"]["sha256"]):
                    continue                                       # never a crew copy of the latest save
                world["copies"].add(copy["sha256"])
        return 200, {"contractMinor": self.minor}

    def report(self, device, payload):
        """(status, body) for POST snapshots/report from ``device``."""
        try:
            encode_request("snapshots/report", payload)
        except ProtocolError:
            return 400, {"error": "invalid_request"}
        world = self.worlds.get(payload["worldId"])
        if world is None:
            return 404, {"error": "not_found"}
        snapshot_id = str(uuid.uuid4())
        if payload["role"] == "crew_replica":
            if "kind" in payload:
                return 400, {"error": "invalid_request"}
            if world["snapshots"].get(payload.get("sourceSnapshotId")) != payload["sha256"]:
                return 404, {"error": "not_found"}                 # a checkpoint isn't in world_snapshots
            world["copies"].add(payload["sha256"])
            self._row(world, device, snapshot_id, payload)
            return 200, {"snapshotId": snapshot_id}
        if device != world["host"]:
            return 403, {"error": "forbidden"}
        if payload["hostEpoch"] < world["epoch"]:
            return 409, {"error": "conflict"}
        if self.minor < 14 or payload.get("kind") != "checkpoint":
            world["sources"].append(payload["sha256"])            # an old site: every source report is a save
            world["snapshots"][snapshot_id] = payload["sha256"]
            self._row(world, device, snapshot_id, payload)
            world["latest"] = {"sha256": payload["sha256"], "sizeBytes": payload["sizeBytes"],
                               "savedAt": payload.get("savedAt")}
            if self.minor >= 14:
                seq = payload.get("seq")
                if seq is not None:
                    world["final"] = {"seq": seq, "epoch": payload["hostEpoch"]}
                checkpoint = world["checkpoint"]
                # Cleared by a final save of a newer epoch, one with seq >= the checkpoint's, or one without seq.
                if checkpoint and (payload["hostEpoch"] > checkpoint["epoch"] or seq is None
                                   or seq >= checkpoint["seq"]):
                    world["checkpoint"] = None
            return 200, {"snapshotId": snapshot_id}
        if "crewCheckpoints" not in self.features.get(device, ()):
            return 400, {"error": "invalid_request"}
        if "seq" not in payload or "savedAt" not in payload:
            return 400, {"error": "invalid_request"}
        final = world["final"]
        if final and final["epoch"] == payload["hostEpoch"] and payload["seq"] <= final["seq"]:
            return 409, {"error": "conflict"}
        current = world["checkpoint"]
        if current and (current["epoch"], current["seq"]) >= (payload["hostEpoch"], payload["seq"]):
            if current["sha256"] == payload["sha256"]:
                return 200, {"snapshotId": current["id"]}          # the same report again
            return 409, {"error": "conflict"}
        world["checkpoint"] = {"id": snapshot_id, "seq": payload["seq"], "epoch": payload["hostEpoch"],
                               "savedAt": payload["savedAt"], "sha256": payload["sha256"],
                               "sizeBytes": payload["sizeBytes"], "hostDeviceId": device}
        return 200, {"snapshotId": snapshot_id}

    @staticmethod
    def _row(world, device, snapshot_id, payload):
        world["rows"].append({"snapshotId": snapshot_id, "createdAt": payload.get("savedAt") or "2026-12-23T14:00:00Z",
                              "deviceId": device, **{key: payload[key] for key in ("role", "sha256", "sizeBytes",
                                                                                 "hostEpoch")}})

    def held(self, world):
        """latestSaveHeld: some PC still in the world has its newest save."""
        return any(device in world["members"] for device in self.have.get(world["latest"]["sha256"], ()))

    def claim(self, device, world_id, continue_from_last=False, holds=None, at="2026-12-23T15:10:00Z"):
        """(status, body) for POST worlds/claimHost. A claim from the checkpoint is refused with exactly what any
        claim is refused with, and a refused claim changes nothing (the swap is undone)."""
        world = self.worlds.get(world_id)
        if world is None or device not in world["members"]:
            return 404, {"error": "not_found"}
        self.claims[device] = self.claims.get(device, 0) + 1
        if self.claims[device] > 20:
            return 429, {"error": "rate_limited"}
        if device in world["viewers"]:
            return 403, {"error": "forbidden"}
        if world["lock"] == "fenced":
            return 409, {"error": "fenced"}
        if world["lock"] is not None:
            return 409, {"error": "conflict", "reason": world["lock"]}
        checkpoint, latest, final = world["checkpoint"], world["latest"], world["final"]
        sha = (holds or {}).get("sha256")
        from_latest = latest is not None and sha == latest["sha256"]
        from_checkpoint = (self.minor >= 14 and checkpoint is not None and sha == checkpoint["sha256"]
                           and holds.get("sizeBytes") == checkpoint["sizeBytes"]
                           and not (final and (final["epoch"], final["seq"]) > (checkpoint["epoch"],
                                                                               checkpoint["seq"])))
        refused = self.have is not None and continue_from_last and latest is not None and not (
            from_latest or from_checkpoint or not self.held(world) and device in (world["owner"], *world.get("admins", ())))
        if refused or not continue_from_last and latest is not None and not from_latest:
            return 409, {"error": "needs_latest_save", "latest": {
                "sha256": latest["sha256"], "sizeBytes": latest["sizeBytes"], "hostEpoch": world["epoch"],
                **({"savedAt": latest["savedAt"]} if latest["savedAt"] else {})}}
        world["epoch"] += 1
        world["host"] = device
        if continue_from_last and from_checkpoint:                # one step: it is the world's latest save now
            # The manifest and the claimer's replica row, but no world_snapshots row: worlds/snapshots lists it
            # only once the new host reports it as a final save.
            world["latest"] = {key: checkpoint[key] for key in ("sha256", "sizeBytes", "savedAt")}
            world["final"] = {"seq": checkpoint["seq"], "epoch": world["epoch"]}
            world["copies"].add(checkpoint["sha256"])
            world["checkpoint"] = None
        elif continue_from_last and latest is not None and not from_latest and self.minor >= 14:
            # Neither the latest save nor the checkpoint: the only thing that records lastRollback.
            world["rollback"] = {"type": "rollback", "at": at, "byUserId": device, "byName": "Alex",
                                 "toSavedAt": None}
        return 200, {"ok": True, "hostEpoch": world["epoch"]}

    def snapshots(self, device, world_id):
        """(status, body) for POST worlds/snapshots: the world_snapshots rows, newest first. Never a checkpoint."""
        world = self.worlds.get(world_id)
        if world is None or (device not in world["members"] and device != world["host"]):
            return 404, {"error": "not_found"}
        if self.have is not None:   # every report is its own row, newest first; none is ever left out
            return 200, {"latestSaveHeld": self.held(world), "snapshots": [
                {**row, "ownedByYou": row["deviceId"] == device, "available": row["deviceId"] in world["members"]
                 and row["deviceId"] in self.have.get(row["sha256"], ())} for row in reversed(world["rows"])]}
        return 200, {"snapshots": [{"snapshotId": key, "role": "source", "sha256": sha}
                                   for key, sha in reversed(list(world["snapshots"].items()))]}

    def get(self, device, world_id, host_seen=None):
        from tests.test_parity import EDITABLE
        world = self.worlds[world_id]
        if device not in world["members"] and device != world["host"]:
            return 404, {"error": "not_found"}
        body = dict(EDITABLE)
        checkpoint = world["checkpoint"]
        if self.minor >= 14:
            # hostDeviceId and hostLastSeenAt always come; sizeBytes, sha256 and hostEpoch are optional.
            body["checkpoint"] = None if checkpoint is None else {
                "seq": checkpoint["seq"], "savedAt": checkpoint["savedAt"], "hostDeviceId": checkpoint["hostDeviceId"],
                "hostLastSeenAt": host_seen or self.seen.get(checkpoint["hostDeviceId"]) or checkpoint["savedAt"],
                **({"sizeBytes": checkpoint["sizeBytes"]} if self.size else {}),
                **({"sha256": checkpoint["sha256"], "hostEpoch": checkpoint["epoch"]} if self.identify else {})}
            body["lastRollback"] = world["rollback"]
        return 200, body


class SiteDevice:
    """A PC's link to the fake sharever.app: every snapshots/report goes through FakeSite.report."""

    def __init__(self, site, name):
        self.site, self.name, self.sent = site, name, []   # sent: (payload, status)

    def report_snapshot(self, payload, callback):
        encode_request("snapshots/report", payload)
        status, body = self.site.report(self.name, payload)
        self.sent.append((payload, status))
        callback(Reply(status, body, "") if status == 200 else Reply(status, None, body["error"]))
        return True


class SiteSocial:
    """CrewHosting's claim through FakeSite.claim: the real SocialClient posts it and reads the answer, and a
    refusal becomes the words and the code the app's own claim handling gives it (social_qt.claim_host)."""
    available = True
    crew = True

    def __init__(self, site, name):
        self.site, self.name, self.claims = site, name, []   # claims: (body, status)

    def claim_host(self, world_id, continue_from_last, callback, **extra):
        from sharever_connect.social import SocialError
        from sharever_connect.social_qt import CLAIM_ERRORS, NO_LATEST, start_code, start_error
        from tests.test_social import client
        holds = extra.get("holds")
        status, answer = self.site.claim(self.name, world_id, continue_from_last, holds)
        social, opener = client({"worlds/claimHost": answer if status == 200 else (status, answer)})
        try:
            epoch = social.claim_host(world_id, "k" * 32, continue_from_last, holds)
        except SocialError as error:
            text = start_error(error, "start that world here", CLAIM_ERRORS)
            if error.code == "needs_latest_save" and error.latest is None:
                text = NO_LATEST
            result = (None, text, start_code(error), error.latest)
        else:
            result = (epoch, None, None, None)
        body = dict(opener.requests[-1][1])
        body.pop("idempotencyKey")
        self.claims.append((body, status))
        callback(*result)
        return True


def tree(folder):
    """Every file under ``folder``: {relative path: (size, sha256)}."""
    import hashlib
    return {str(item.relative_to(folder)): (item.stat().st_size, hashlib.sha256(item.read_bytes()).hexdigest())
            for item in sorted(Path(folder).rglob("*")) if item.is_file()}


class FakeSiteTests(unittest.TestCase):
    CP = {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 4, "role": "source", "sha256": "c" * 64,
          "sizeBytes": 5 * 2**20, "kind": "checkpoint", "seq": 12, "savedAt": "2026-12-23T14:30:00+00:00"}

    def test_it_takes_a_checkpoint_and_worlds_get_returns_it_through_connects_check(self):
        from tests.test_social import client
        site = FakeSite()
        self.assertEqual(site.report("host-pc", self.CP)[0], 200)
        status, body = site.get("crew", WORLD_ID, host_seen="2026-12-23T14:55:00Z")
        self.assertEqual(status, 200)
        self.assertTrue(Draft202012Validator(V28["worlds/get"][1]).is_valid(body))
        social, _ = client({"worlds/get": body})
        read = social.parity("worlds/get", {"worldId": WORLD_ID})
        info = crew_checkpoints.read(read)
        self.assertEqual((info["seq"], info["sizeBytes"], info["hostDeviceId"]), (12, 5 * 2**20, "host-pc"))
        self.assertEqual(info["hostLastSeenAt"] - info["savedAt"], 25 * MINUTE)

    def test_newest_only_never_a_final_save_and_cleared_by_a_newer_final_save(self):
        site = FakeSite()
        world = site.worlds[WORLD_ID]
        self.assertEqual(site.report("host-pc", self.CP)[0], 200)
        self.assertEqual(world["sources"], [])                     # never the world's save list
        self.assertEqual(site.report("host-pc", {**self.CP, "sha256": "d" * 64, "seq": 11})[0], 409)   # older
        self.assertEqual(site.report("host-pc", self.CP)[0], 200)  # the same one again
        self.assertEqual(site.report("host-pc", {**self.CP, "sha256": "e" * 64, "seq": 13})[0], 200)
        self.assertEqual(world["checkpoint"]["seq"], 13)
        final = {k: v for k, v in self.CP.items() if k not in ("kind",)} | {"sha256": "f" * 64, "seq": 14}
        self.assertEqual(site.report("host-pc", final)[0], 200)
        self.assertIsNone(world["checkpoint"])
        self.assertEqual(site.get("crew", WORLD_ID)[1]["checkpoint"], None)
        self.assertEqual(site.report("host-pc", {**self.CP, "sha256": "a" * 64, "seq": 14})[0], 409)   # not above final

    def test_a_rollback_is_recorded_only_by_a_continue_claim_from_an_older_save_and_connect_reads_it(self):
        """Rule 4. (Before the site built 2.14 this test had the owner's restore recorded; a restore is invisible
        to sharever.app now.)"""
        from tests.test_social import client
        final = {k: v for k, v in self.CP.items() if k != "kind"} | {"sha256": "f" * 64, "seq": 9}
        for holds, recorded in (({"sha256": "f" * 64, "sizeBytes": final["sizeBytes"]}, False),          # latest save
                                ({"sha256": "c" * 64, "sizeBytes": self.CP["sizeBytes"]}, False),         # checkpoint
                                ({"sha256": "9" * 64, "sizeBytes": 77}, True)):                          # neither
            site = FakeSite()
            self.assertEqual(site.report("host-pc", final)[0], 200)
            self.assertEqual(site.report("host-pc", self.CP)[0], 200)
            self.assertIsNone(site.get("crew", WORLD_ID)[1]["lastRollback"])
            self.assertEqual(site.claim("crew", WORLD_ID, True, holds), (200, {"ok": True, "hostEpoch": 5}))
            body = site.get("crew", WORLD_ID)[1]
            self.assertEqual(body["lastRollback"] is not None, recorded, holds)
        self.assertEqual(set(body["lastRollback"]), {"type", "at", "byUserId", "byName", "toSavedAt"})
        social, _ = client({"worlds/get": body})
        read = social.parity("worlds/get", {"worldId": WORLD_ID})["lastRollback"]
        self.assertEqual((read["type"], read["byUserId"]), ("rollback", "crew"))
        self.assertFalse(Draft202012Validator(V28["worlds/get"][1]).is_valid({**body, "lastRollback": "yesterday"}))
        # A later save report (what a restored backup looks like from outside) records nothing.
        site = FakeSite()
        self.assertEqual(site.report("host-pc", final)[0], 200)
        self.assertEqual(site.report("host-pc", {**final, "sha256": "a" * 64, "seq": 10})[0], 200)
        self.assertIsNone(site.get("crew", WORLD_ID)[1]["lastRollback"])
        self.assertFalse(hasattr(site, "roll_back"))               # no call exists for it

    def test_connect_has_nothing_to_send_about_a_rollback(self):
        """Rule 4: no request Connect can make names a rollback; the claim carries only the usual four keys."""
        from sharever_connect import social as social_module
        from tests.test_social import client
        wire = json.loads((ROOT / "contracts" / "connect-wire.v2.json").read_text(encoding="utf-8"))
        requests = [item.get("request") for item in wire["parity"]["endpoints"].values()]
        requests += [schema for name, schema in SITE["schemas"].items() if not name.endswith("Response")]
        self.assertNotIn("rollback", json.dumps(requests).lower())
        social, opener = client({"worlds/claimHost": {"ok": True, "hostEpoch": 5}})
        social.claim_host(WORLD_ID, "k" * 32, True, {"sha256": "c" * 64, "sizeBytes": 10})
        path, body, _ = opener.requests[-1]
        self.assertEqual(path, "worlds/claimHost")
        self.assertEqual(body, {"worldId": WORLD_ID, "idempotencyKey": "k" * 32, "continueFromLastSave": True,
                                "holds": {"sha256": "c" * 64, "sizeBytes": 10}})
        self.assertFalse([name for name in dir(social_module.SocialClient) if "rollback" in name.lower()])

    def test_the_checkpoint_shape_the_site_sends(self):
        """hostDeviceId and hostLastSeenAt always, sizeBytes optional: exactly this, with and without the size."""
        from tests.test_parity import EDITABLE
        from tests.test_social import client
        exact = {"seq": 57, "savedAt": "2026-12-23T14:30:02Z", "hostDeviceId": "51a2315e-1400-4b79-9caa-3d68b48fe620",
                 "hostLastSeenAt": "2026-12-23T14:55:10Z"}
        when = datetime(2026, 12, 23, 14, 30, 2, tzinfo=timezone.utc)
        for extra in ({}, {"sizeBytes": 734003200}):
            body = {**EDITABLE, "checkpoint": {**exact, **extra}, "lastRollback": None}
            self.assertTrue(Draft202012Validator(V28["worlds/get"][1]).is_valid(body))
            social, _ = client({"worlds/get": body})
            info = crew_checkpoints.read(social.parity("worlds/get", {"worldId": WORLD_ID}))
            self.assertEqual(info, {"seq": 57, "savedAt": when.timestamp(), "hostLastSeenAt": when.timestamp() + 1508,
                                    "hostDeviceId": exact["hostDeviceId"], **extra})
            self.assertEqual(crew_checkpoints.line(info), "Last checkpoint: " + when.astimezone().strftime("%H:%M")
                             + ", 25 minutes before the host went quiet.")
        site = FakeSite()
        self.assertEqual(site.heartbeat("host-pc", {"capabilities": {"features": ["crewCheckpoints"]}},
                                        at="2026-12-23T14:55:00Z")[0], 200)
        self.assertEqual(site.report("host-pc", self.CP)[0], 200)
        self.assertEqual(set(site.get("crew", WORLD_ID)[1]["checkpoint"]),
                         {"seq", "savedAt", "hostDeviceId", "hostLastSeenAt", "sizeBytes", "sha256", "hostEpoch"})
        named = crew_checkpoints.read(site.get("crew", WORLD_ID)[1])
        self.assertEqual((named["sha256"], named["hostEpoch"]), ("c" * 64, 4))
        self.assertTrue(Draft202012Validator(V28["worlds/get"][1]).is_valid(site.get("crew", WORLD_ID)[1]))
        for odd in ({"sha256": "C" * 64}, {"sha256": "c" * 63}, {"sha256": 5}, {"hostEpoch": 0}, {"hostEpoch": "4"},
                    {"hostEpoch": True}):
            read = crew_checkpoints.read({"checkpoint": {**exact, **odd}})
            self.assertEqual(set(read), {"seq", "savedAt", "hostDeviceId", "hostLastSeenAt"}, odd)   # left out
        site.size = site.identify = False
        sent = site.get("crew", WORLD_ID)[1]["checkpoint"]
        self.assertEqual(set(sent), {"seq", "savedAt", "hostDeviceId", "hostLastSeenAt"})
        info = crew_checkpoints.read({"checkpoint": sent})
        self.assertEqual((info["hostDeviceId"], info["hostLastSeenAt"] - info["savedAt"]), ("host-pc", 25 * MINUTE))
        self.assertNotIn("sizeBytes", info)

    def test_a_final_save_clears_the_checkpoint_with_seq_at_or_above_it_or_without_seq(self):
        """Rule 3."""
        final = {k: v for k, v in self.CP.items() if k != "kind"} | {"sha256": "f" * 64}
        no_seq = {k: v for k, v in final.items() if k not in ("seq", "savedAt")}
        for report, cleared in (({**final, "seq": 12}, True), ({**final, "seq": 13}, True), (no_seq, True),
                                ({**final, "hostEpoch": 5, "seq": 1}, True), ({**final, "seq": 11}, False)):
            site = FakeSite()
            self.assertEqual(site.report("host-pc", self.CP)[0], 200)
            if report["hostEpoch"] == 5:
                site.worlds[WORLD_ID]["epoch"] = 5
            self.assertEqual(site.report("host-pc", report)[0], 200)
            self.assertEqual(site.get("crew", WORLD_ID)[1]["checkpoint"] is None, cleared, report)

    def test_a_newer_final_save_heartbeat_clears_the_checkpoint_and_one_naming_it_is_ignored(self):
        """Rules 1 and 3, server side."""
        site = FakeSite()
        world = site.worlds[WORLD_ID]
        features = {"capabilities": {"features": ["crewCheckpoints"]}}
        self.assertEqual(site.report("host-pc", self.CP)[0], 200)
        mark = {"sha256": "c" * 64, "sizeBytes": self.CP["sizeBytes"], "hostEpoch": 4, "savedAt": self.CP["savedAt"]}
        # The checkpoint as latestSave (even with finalSave) or as a crew copy: ignored.
        site.heartbeat("host-pc", {**features, "worlds": {WORLD_ID: {"latestSave": mark, "finalSave": True}}})
        site.heartbeat("crew", {"replicas": {WORLD_ID: mark}})
        self.assertEqual((world["latest"], world["copies"], world["checkpoint"]["seq"]), (None, set(), 12))
        older = {**mark, "sha256": "d" * 64, "savedAt": "2026-12-23T14:00:00+00:00"}
        site.heartbeat("host-pc", {**features, "worlds": {WORLD_ID: {"latestSave": older, "finalSave": True}}})
        self.assertIsNotNone(world["checkpoint"])                  # an older final save: it stays
        ahead = {**older, "hostEpoch": 9}                          # latestSave.hostEpoch isn't what is compared
        site.heartbeat("host-pc", {**features, "worlds": {WORLD_ID: {"latestSave": ahead, "finalSave": True}}})
        self.assertIsNotNone(world["checkpoint"])
        newer = {**mark, "sha256": "e" * 64, "savedAt": "2026-12-23T15:00:00+00:00"}
        site.heartbeat("host-pc", {**features, "worlds": {WORLD_ID: {"latestSave": newer}}})
        self.assertIsNotNone(world["checkpoint"])                  # not a final save: it stays
        site.heartbeat("host-pc", {**features, "worlds": {WORLD_ID: {"latestSave": newer, "finalSave": True}}})
        self.assertIsNone(world["checkpoint"])
        self.assertIsNone(site.get("crew", WORLD_ID)[1]["checkpoint"])
        # Saved at the very same moment: cleared (>=).
        self.assertEqual(site.report("host-pc", {**self.CP, "seq": 20})[0], 200)
        same = {**mark, "sha256": "d" * 64}
        site.heartbeat("host-pc", {**features, "worlds": {WORLD_ID: {"latestSave": same, "finalSave": True}}})
        self.assertIsNone(world["checkpoint"])
        # A checkpoint from before the world's current epoch: any finalSave heartbeat clears it, however old.
        self.assertEqual(site.report("host-pc", {**self.CP, "seq": 30})[0], 200)
        world["epoch"] = 5
        site.heartbeat("host-pc", {**features, "worlds": {WORLD_ID: {"latestSave": older}}})
        self.assertIsNotNone(world["checkpoint"])                  # still only with finalSave
        site.heartbeat("host-pc", {**features, "worlds": {WORLD_ID: {"latestSave": older, "finalSave": True}}})
        self.assertIsNone(world["checkpoint"])

    def test_a_crew_copy_report_naming_a_checkpoint_answers_404(self):
        """Rule 2, server side."""
        site = FakeSite()
        status, body = site.report("host-pc", self.CP)
        copy = {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 4, "role": "crew_replica", "sha256": "c" * 64,
                "sizeBytes": self.CP["sizeBytes"], "sourceSnapshotId": body["snapshotId"]}
        self.assertEqual(site.report("crew", copy), (404, {"error": "not_found"}))
        self.assertEqual(site.worlds[WORLD_ID]["copies"], set())
        final = {k: v for k, v in self.CP.items() if k != "kind"} | {"sha256": "f" * 64, "seq": 13}
        status, body = site.report("host-pc", final)
        good = {**copy, "sha256": "f" * 64, "sourceSnapshotId": body["snapshotId"]}
        self.assertEqual(site.report("crew", good)[0], 200)        # a real crew copy of a final save
        self.assertEqual(site.report("crew", {**good, "kind": "final"})[0], 400)

    def test_a_claim_from_the_checkpoint_is_one_step_and_a_refused_one_changes_nothing(self):
        import copy
        site = FakeSite()
        final = {k: v for k, v in self.CP.items() if k != "kind"} | {"sha256": "f" * 64, "seq": 9}
        self.assertEqual(site.report("host-pc", final)[0], 200)
        self.assertEqual(site.report("host-pc", self.CP)[0], 200)
        holds = {"sha256": "c" * 64, "sizeBytes": self.CP["sizeBytes"]}
        world = site.worlds[WORLD_ID]
        for lock, answer in (("active", {"error": "conflict", "reason": "active"}),
                             ("busy", {"error": "conflict", "reason": "busy"}),
                             ("final_save_pending", {"error": "conflict", "reason": "final_save_pending"}),
                             ("stuck", {"error": "conflict", "reason": "stuck"}), ("fenced", {"error": "fenced"})):
            world["lock"] = lock
            before = copy.deepcopy(site.worlds)
            self.assertEqual(site.claim("crew", WORLD_ID, True, holds), (409, answer))
            self.assertEqual(site.worlds, before)
        world["lock"] = None
        world["viewers"] = {"crew"}
        before = copy.deepcopy(site.worlds)
        self.assertEqual(site.claim("crew", WORLD_ID, True, holds), (403, {"error": "forbidden"}))
        self.assertEqual(site.claim("stranger", WORLD_ID, True, holds)[0], 404)
        self.assertEqual(site.worlds, before)
        world["viewers"] = set()
        before = copy.deepcopy(site.worlds)
        self.assertEqual(site.claim("crew", WORLD_ID, False, holds), (409, {"error": "needs_latest_save", "latest": {
            "sha256": "f" * 64, "sizeBytes": final["sizeBytes"], "hostEpoch": 4, "savedAt": final["savedAt"]}}))
        self.assertEqual(site.worlds, before)
        site.claims["crew"] = 20                                   # 20 a minute
        self.assertEqual(site.claim("crew", WORLD_ID, True, holds), (429, {"error": "rate_limited"}))
        self.assertEqual(site.worlds, before)
        site.claims.clear()
        self.assertEqual(site.claim("crew", WORLD_ID, True, {**holds, "sizeBytes": 1})[0], 200)   # not the checkpoint
        self.assertIsNotNone(site.worlds[WORLD_ID]["rollback"])
        site = FakeSite()
        self.assertEqual(site.report("host-pc", final)[0], 200)
        self.assertEqual(site.report("host-pc", self.CP)[0], 200)
        self.assertEqual(site.claim("crew", WORLD_ID, True, holds), (200, {"ok": True, "hostEpoch": 5}))
        world = site.worlds[WORLD_ID]
        self.assertEqual((world["host"], world["checkpoint"], world["rollback"], world["latest"]["sha256"]),
                         ("crew", None, None, "c" * 64))
        self.assertEqual(world["final"], {"seq": 12, "epoch": 5})
        # The latest save and the claimer's replica row, but no world_snapshots row until the new host reports it.
        self.assertEqual(world["copies"], {"c" * 64})
        self.assertEqual([item["sha256"] for item in site.snapshots("crew", WORLD_ID)[1]["snapshots"]], ["f" * 64])
        report = {k: v for k, v in self.CP.items() if k != "kind"} | {"hostEpoch": 5}
        self.assertEqual(site.report("host-pc", report)[0], 403)   # the old host isn't the host anymore
        self.assertEqual(site.report("crew", report)[0], 200)
        self.assertEqual([item["sha256"] for item in site.snapshots("crew", WORLD_ID)[1]["snapshots"]],
                         ["c" * 64, "f" * 64])

    def test_negative_cases(self):
        site = FakeSite()
        self.assertEqual(site.report("crew", self.CP), (403, {"error": "forbidden"}))      # not the host
        self.assertEqual(site.report("host-pc", {**self.CP, "hostEpoch": 3})[0], 409)      # an older epoch
        self.assertEqual(site.report("host-pc", {**self.CP, "worldId": str(uuid.uuid4())})[0], 404)
        self.assertEqual(site.report("host-pc", {**self.CP, "kind": "other"})[0], 400)
        no_seq = {k: v for k, v in self.CP.items() if k != "seq"}
        self.assertEqual(site.report("host-pc", no_seq)[0], 400)
        self.assertEqual(site.get("stranger", WORLD_ID)[0], 404)
        site.heartbeat("host-pc", {"capabilities": {"features": ["appParity"]}})   # no crewCheckpoints anymore
        self.assertEqual(site.report("host-pc", self.CP), (400, {"error": "invalid_request"}))
        self.assertIsNone(site.worlds[WORLD_ID]["checkpoint"])

    def test_an_old_site_ignores_the_new_fields_and_connect_reads_its_answer_as_before(self):
        from tests.test_social import client
        site = FakeSite(minor=13)
        status, body = site.get("crew", WORLD_ID)
        self.assertNotIn("checkpoint", body)
        social, _ = client({"worlds/get": body})
        self.assertIsNone(crew_checkpoints.read(social.parity("worlds/get", {"worldId": WORLD_ID})))
        # The pinned 2.13 schema takes a report with the 2.14 keys (no additionalProperties): it would see a save,
        # which is why Connect never sends a checkpoint to it (the gate).
        errors = list(Draft202012Validator(SITE["schemas"]["SnapshotReport"]).iter_errors(self.CP))
        self.assertEqual(errors, [])

    def test_connect_takes_a_null_or_odd_checkpoint_without_losing_the_world_list(self):
        from tests.test_parity import SUMMARY
        from tests.test_social import client
        for value in (None, {"seq": "x"}, {"seq": 3, "savedAt": "2026-12-23T14:30:00Z", "extra": True}):
            social, _ = client({"worlds/list": {"worlds": [{**SUMMARY, "checkpoint": value}]}})
            worlds = social.parity("worlds/list", {})["worlds"]
            self.assertEqual(len(worlds), 1)
        self.assertFalse(Draft202012Validator(V28["worlds/list"][1]).is_valid(
            {"worlds": [{**SUMMARY, "checkpoint": "14:30"}]}))

    def test_the_wire_pin_mirrors_the_optional_field(self):
        wire = json.loads((ROOT / "contracts" / "connect-wire.v2.json").read_text(encoding="utf-8"))
        for path in ("worlds/list", "worlds/get"):
            response = wire["parity"]["endpoints"][path]["response"]
            node = response["properties"]["worlds"]["items"] if path == "worlds/list" else response
            for key in ("checkpoint", "lastRollback"):
                self.assertIn(key, node["properties"])
                self.assertNotIn(key, node.get("required", []))


class FieldLogTests(unittest.TestCase):
    def setUp(self):
        from sharever_connect import social
        social._FIELDS_NOTED.clear()
        self.addCleanup(social._FIELDS_NOTED.clear)
        self.addCleanup(social.watch_checkpoints, False)

    def lines(self, replies, calls):
        import logging
        from tests.test_social import client
        social, _ = client(replies)
        with self.assertLogs("sharever_connect.contract", "INFO") as caught:
            logging.getLogger("sharever_connect.contract").info("-")
            for path, body in calls:
                social.parity(path, body)
        return [record.getMessage() for record in caught.records if record.getMessage() != "-"]

    def test_present_or_absent_is_logged_once_only_while_the_gate_is_on(self):
        from sharever_connect import social
        from tests.test_parity import EDITABLE, SUMMARY
        replies = {"worlds/list": {"worlds": [{**SUMMARY, "checkpoint": {"seq": 4, "savedAt": "2026-12-23T14:30:00Z"}}]},
                   "worlds/get": EDITABLE}
        calls = [("worlds/list", {}), ("worlds/get", {"worldId": WORLD_ID})] * 2
        self.assertFalse(any("checkpoint" in line for line in self.lines(replies, calls)))
        social._FIELDS_NOTED.clear()
        social.watch_checkpoints(True)
        lines = [line for line in self.lines(replies, calls) if "checkpoint" in line]
        self.assertEqual(lines, ["worlds/list fields: checkpoint present", "worlds/get fields: checkpoint absent"])


if __name__ == "__main__":
    unittest.main()
