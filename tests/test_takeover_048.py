"""0.4.8: taking over a crew world is flawless. One test (or more) per finding of the independent review.

Each test failed on 0.4.7 (8f17ae4) before its fix.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from sharever_connect.device_protocol import ProtocolError, Reply, encode_request
from sharever_connect.save_reports import SaveReports

WORLD = "0b6f1f9e-6f7c-4f43-9d55-1b2a3c4d5e6f"
OTHER = "1c7a2b3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
SOURCE_ID = "11111111-2222-4333-8444-555555555555"
SHA_A, SHA_B, SHA_C = "a" * 64, "b" * 64, "c" * 64


def fingerprint(sha, epoch=3, size=1234):
    return {"sha256": sha, "sizeBytes": size, "hostEpoch": epoch}


class WireDevice:
    """Sends like the real session does: every payload goes through encode_request first."""

    def __init__(self):
        self.sent, self.callbacks = [], []

    def report_snapshot(self, payload, callback):
        try:
            encode_request("snapshots/report", payload)
        except ProtocolError:
            callback(Reply(error="protocol_error"))
            return True
        self.sent.append(payload)
        self.callbacks.append(callback)
        return True

    def answer(self, reply):
        self.callbacks.pop(0)(reply)


class C3CrewReportTests(unittest.TestCase):
    """C3: the crew's report never left the PC, and one stuck report blocked every later one."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.clock = [10_000.0]
        self.device = WireDevice()
        self.reports = SaveReports(self.device, self.root / "save-reports.json", now=lambda: self.clock[0])

    def test_every_report_connect_makes_is_valid_on_the_wire(self):
        for payload in (SaveReports._payload(WORLD, fingerprint(SHA_A), "source"),
                        {**SaveReports._payload(WORLD, fingerprint(SHA_B), "crew_replica"),
                         "sourceSnapshotId": SOURCE_ID}):
            encode_request("snapshots/report", payload)   # raises ProtocolError when the schema refuses it

    def test_a_crew_copy_report_goes_out(self):
        self.assertTrue(self.reports.crew_copy(WORLD, fingerprint(SHA_A), SOURCE_ID))
        self.reports.tick()
        self.assertEqual([item["role"] for item in self.device.sent], ["crew_replica"])
        self.device.answer(Reply(200, {"snapshotId": "22222222-3333-4444-8555-666666666666"}, None))
        self.assertTrue(self.reports.reported(SHA_A))
        self.assertEqual(self.reports.pending(), [])

    def test_a_report_connect_itself_refuses_is_dropped_not_retried(self):
        self.reports.queue.append({**SaveReports._payload(WORLD, fingerprint(SHA_A), "source"), "role": "bogus"})
        self.reports.tick()
        self.assertEqual(self.reports.pending(), [], "protocol_error never comes right by trying again")

    def test_one_failing_report_never_blocks_the_others(self):
        self.reports.source(WORLD, fingerprint(SHA_A), final=True)
        self.reports.source(OTHER, fingerprint(SHA_B), final=True)
        self.reports.tick()
        self.device.answer(Reply(error="server_error"))
        self.clock[0] += 3600
        self.reports.tick()
        self.assertEqual(self.device.sent[-1]["worldId"], OTHER, "the next report goes, not the failing one again")

    def test_a_report_for_an_older_host_epoch_is_dropped(self):
        self.reports.crew_copy(WORLD, fingerprint(SHA_A, epoch=1), SOURCE_ID)
        self.reports.source(WORLD, fingerprint(SHA_B, epoch=1), final=True)
        self.reports.epoch_now(WORLD, 2)
        self.assertEqual(self.reports.pending(WORLD), [], "Sharever would answer conflict to both")
        # Handover safety (20 Dec): an old epoch's save is never queued again once a newer epoch is known.
        self.assertFalse(self.reports.source(WORLD, fingerprint(SHA_A, epoch=1), final=True))
        self.assertFalse(self.reports.crew_copy(WORLD, fingerprint(SHA_A, epoch=1), SOURCE_ID))
        self.assertTrue(self.reports.source(WORLD, fingerprint(SHA_B, epoch=2), final=True))
        self.reports.epoch_now(WORLD, 1)   # never goes back
        self.assertEqual(self.reports.floor[WORLD.lower()], 2)

    def test_the_heartbeat_and_the_newest_save_tell_the_reports_which_epoch_is_current(self):
        from sharever_connect.crew_hosting import CrewHosting
        self.reports.source(WORLD, fingerprint(SHA_A, epoch=3), final=True)
        crew = CrewHosting.__new__(CrewHosting)
        crew.known, crew.now, crew.reports = {}, lambda: 0.0, self.reports
        crew.remember(WORLD, {"sha256": SHA_B, "sizeBytes": 10, "hostEpoch": 4})
        self.assertEqual(self.reports.pending(WORLD), [], "a newer host's save is the world's now")


# C1 – the old host's own save stays startable ---------------------------------------------------

import os  # noqa: E402

from sharever_connect import world_handoff, world_saves  # noqa: E402
from sharever_connect.ark_hosting import ArkHosting  # noqa: E402
from sharever_connect.ark_worlds import World  # noqa: E402
from sharever_connect.crew_hosting import CrewHosting  # noqa: E402
from sharever_connect.handover import MemoryTransport  # noqa: E402
from sharever_connect.replication import ReplicaSender, ReplicaStore, fingerprint as package_print  # noqa: E402
from tests.test_crew_hosting import FakeSocial, run_now  # noqa: E402
from tests.test_handover import KEY, WORLD_ID, write_saves  # noqa: E402


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class C1OwnSaveTests(unittest.TestCase):
    """PC A hosted the world at epoch 4 and made its latest save. PC B claimed (epoch 5) and never started.
    Now A presses Start here: its own save is the latest, so nothing is fetched and the start works."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.install = self.root / "here"
        (self.install / "server").mkdir(parents=True)
        (self.root / "state").mkdir()
        self.engine = ArkHosting(self.root / "state" / "ark-local-worlds.json", lambda evidence: None)
        world = World(KEY, "TheIsland", "Crew Island", str(self.install), has_verified_save=True, studio=True,
                      managed_epoch=4, session_name="Crew Island")
        write_saves(world, b"own-save")
        self.engine.worlds[KEY] = world
        self.sender = ReplicaSender(self.engine, None, self.root / "sent", run_now)
        self.package = world_handoff.export_package(world, world_saves.take(world, "autosave")[0],
                                                    self.root / "sent" / WORLD_ID, world_id=WORLD_ID, host_epoch=4)
        self.sender.latest[WORLD_ID] = package_print(self.package)
        self.latest = dict(self.sender.latest[WORLD_ID])
        self.engine.mark_superseded({WORLD_ID: 4})       # B claimed epoch 5
        self.store = ReplicaStore(self.root / "replicas")
        self.social = FakeSocial(self.engine)
        self.social.answer = (6, None, None)
        self.transport = MemoryTransport()
        self.crew = CrewHosting(self.engine, self.store, lambda: self.install, run_now, self.social,
                                transport=self.transport, spawn=run_now, folder=self.root / "crew",
                                sleep=lambda seconds: None, now=lambda: 0.0)
        self.crew.sender = self.sender
        self.answers = []

    def done(self, *answer):
        self.answers.append(answer)

    def assert_startable_at_new_epoch(self):
        world = self.engine.worlds[KEY]
        self.assertIsNone(world.managed_epoch)            # the start command at epoch 6 sets it
        self.assertTrue(world.has_verified_save)
        self.assertEqual((world.directory / "TheIsland.ark").read_bytes()[:8], b"own-save")

    def test_own_package_counts_as_the_latest_save(self):
        self.assertTrue(self.crew.has_save(WORLD_ID, self.latest["sha256"]))

    def test_start_here_uses_its_own_save_without_fetching(self):
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done, latest=self.latest))
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertEqual(self.transport.fetches, [])
        self.assert_startable_at_new_epoch()

    def test_its_own_save_fetched_back_from_the_crew_is_startable(self):
        copy = self.root / "copy" / self.package.path.name
        copy.parent.mkdir()
        shutil.copy(self.package.path, copy)
        self.store.accept(WORLD_ID, copy, self.latest["sha256"], self.latest["sizeBytes"])
        self.crew.sender = None                           # e.g. the package folder was cleaned up
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done, latest=self.latest))
        self.assertEqual(self.answers, [(6, None, None)])
        self.assert_startable_at_new_epoch()

    def test_a_different_local_save_is_replaced_by_the_latest_and_kept_as_backup(self):
        world = self.engine.worlds[KEY]
        (world.directory / "TheIsland.ark").write_bytes(b"fork-save" * 1000)   # played on after being fenced
        copy = self.root / "copy" / self.package.path.name
        copy.parent.mkdir()
        shutil.copy(self.package.path, copy)
        self.store.accept(WORLD_ID, copy, self.latest["sha256"], self.latest["sizeBytes"])
        self.crew.sender = None
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done, latest=self.latest))
        self.assertEqual(self.answers, [(6, None, None)])
        self.assert_startable_at_new_epoch()
        self.assertIn("pre-import", [item.reason for item in world_saves.snapshots(self.engine.worlds[KEY])])

    def test_the_heartbeat_lists_its_own_save_as_a_copy_it_holds(self):
        from sharever_connect.replication import reported_replicas
        replicas = reported_replicas(self.store, self.sender)
        self.assertEqual(replicas[WORLD_ID]["sha256"], self.latest["sha256"])
        self.assertEqual(set(replicas[WORLD_ID]), {"sha256", "sizeBytes", "hostEpoch", "savedAt"})

    def test_needs_latest_save_naming_its_own_save_brings_it_in_and_asks_again(self):
        self.social.answers = [(None, "not newest", "needs_latest_save", self.latest), (6, None, None)]
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done))
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertEqual(self.transport.fetches, [])
        self.assert_startable_at_new_epoch()


# C2 – "stopped" goes out only together with the final save -------------------------------------

from types import SimpleNamespace  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class C2FinalSaveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "here"), has_verified_save=True,
                           studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(self.world, b"first")
        world_saves.take(self.world, "autosave")
        self.engine = SimpleNamespace(run=SimpleNamespace(world=KEY), worlds={KEY: self.world},
                                      _epoch_retired=lambda world_id, epoch: False)
        self.clock = [0.0]
        self.sender = ReplicaSender(self.engine, None, self.root / "sent", run_now, now=lambda: self.clock[0])
        self.sender.recovered = True

    @staticmethod
    def evidence(running, phase):
        return SimpleNamespace(process_running=running, phase=SimpleNamespace(name=phase))

    def test_the_final_save_is_pending_from_stop_until_it_is_packed(self):
        self.sender.tick(self.evidence(True, "PLAYING"))
        first = (self.sender.latest.get(WORLD_ID) or {}).get("sha256")   # final8: nothing packed during play
        self.assertFalse(self.sender.final_pending(WORLD_ID))      # running: the process says so itself
        write_saves(self.world, b"final")                           # Save and stop: ARK's last save
        world_saves.take(self.world, "manual")
        self.engine.run = None
        self.assertTrue(self.sender.final_pending(WORLD_ID))       # stopped, final copy not packed yet
        self.clock[0] += 200                                       # past MIN_GAP; the tick runs
        self.sender.tick(self.evidence(False, "STOPPED"))
        self.assertNotEqual(self.sender.latest[WORLD_ID]["sha256"], first)
        self.assertFalse(self.sender.final_pending(WORLD_ID))

    def test_a_pending_final_save_never_gives_up_on_a_timer(self):
        # Final review F1(b): 0.4.8 gave up after 3 minutes and said "stopped" with the save before.
        self.sender.tick(self.evidence(True, "PLAYING"))
        write_saves(self.world, b"final")
        world_saves.take(self.world, "manual")
        self.engine.run = None
        self.assertTrue(self.sender.final_pending(WORLD_ID))
        self.clock[0] += 60 * 60
        self.assertTrue(self.sender.final_pending(WORLD_ID))       # "stopping" until it is packed

    def test_crew_copies_turned_off_still_hold_the_stop_until_the_final_save_is_packed(self):
        # Final review F7: with copies off, 0.4.8 said "stopped" at once and packed nothing.
        self.sender.paused = True
        self.sender.tick(self.evidence(True, "PLAYING"))
        write_saves(self.world, b"final")
        world_saves.take(self.world, "manual")
        self.engine.run = None
        self.assertTrue(self.sender.final_pending(WORLD_ID))
        self.clock[0] += 200
        self.sender.tick(self.evidence(False, "STOPPED"))
        self.assertFalse(self.sender.final_pending(WORLD_ID))
        self.assertEqual(self.sender.packed[WORLD_ID][1], world_saves.snapshots(self.world)[-1].seq)
        self.assertEqual(self.sender.seeds, {})                    # packed and reported, never sent: copies are off

    def test_the_host_row_says_it_is_saving_the_final_copy(self):
        self.sender.tick(self.evidence(True, "PLAYING"))
        write_saves(self.world, b"final")
        world_saves.take(self.world, "manual")
        self.engine.run = None
        crew = CrewHosting(self.engine, ReplicaStore(self.root / "replicas"), lambda: None, run_now,
                           SimpleNamespace(available=True, crew=True))
        crew.sender = self.sender
        self.assertEqual(crew._host_status(WORLD_ID, None), "Stopping · saving the final copy…")


class C2HeartbeatTests(unittest.TestCase):
    def test_stopped_is_reported_only_with_the_final_save(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.ark_hosting import Phase
        from sharever_connect.command_qt import CommandJobs
        from sharever_connect.device_protocol import validate

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands-v2.sqlite3"
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.engine.web_deleted = lambda world: False
        hosting.web_progress, hosting.web_notice = None, ""
        hosting.web_worlds = (World(KEY, "TheIsland", "W", "C:/x", studio=True, managed_epoch=2),)
        device = MagicMock()
        device.command_identity = "device-1"
        device.site_minor = 12
        device.crew_replicas = True
        jobs = CommandJobs(path, device, hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        jobs.fence_identity = "device-1"
        old = {"sha256": "b" * 64, "sizeBytes": 5, "hostEpoch": 2, "savedAt": "2026-12-08T00:00:00Z"}
        jobs.replication.latest = {WORLD_ID: dict(old)}
        jobs.last_web = (WORLD_ID, 3, None)
        hosting.engine.run = None
        hosting.evidence = SimpleNamespace(phase=Phase.STOPPED)
        pending = [True]
        jobs.replication.final_pending = lambda world_id: pending[0]
        worlds = jobs.reported_worlds()
        self.assertEqual(worlds[WORLD_ID]["process"], "stopping")    # never "stopped" with the previous save
        self.assertNotIn("latestSave", worlds[WORLD_ID])
        validate("Heartbeat", {"contract": 2, "agentVersion": "0.4.8", "reported": {"worlds": worlds}})
        final = dict(old, sha256="c" * 64, savedAt="2026-12-08T00:05:00Z")
        jobs.replication.latest = {WORLD_ID: final}
        pending[0] = False
        worlds = jobs.reported_worlds()
        self.assertEqual(worlds[WORLD_ID]["process"], "stopped")
        self.assertEqual(worlds[WORLD_ID]["latestSave"], final)


# H4 – one package per snapshot, the same bytes every time ---------------------------------------

@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class H4OnePackageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "here"), has_verified_save=True,
                           studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(self.world, b"save")
        self.snapshot = world_saves.take(self.world, "autosave")[0]

    def test_packing_the_same_snapshot_twice_gives_the_same_bytes(self):
        import time as _time
        one = world_handoff.export_package(self.world, self.snapshot, self.root / "a", world_id=WORLD_ID, host_epoch=4)
        _time.sleep(2.1)                       # zip timestamps have a 2 s resolution
        two = world_handoff.export_package(self.world, self.snapshot, self.root / "b", world_id=WORLD_ID, host_epoch=4)
        self.assertEqual((one.sha256, one.size), (two.sha256, two.size))

    def test_an_existing_package_of_the_snapshot_is_reused(self):
        one = world_handoff.export_package(self.world, self.snapshot, self.root / "a", world_id=WORLD_ID, host_epoch=4)
        stamp = one.path.stat().st_mtime_ns
        two = world_handoff.export_package(self.world, self.snapshot, self.root / "a", world_id=WORLD_ID, host_epoch=4,
                                           play={"maxPlayers": 9, "pve": None, "gamma": None, "damage": None,
                                                 "passwordProtected": False})
        self.assertEqual(two.sha256, one.sha256)        # never re-packed: the reported SHA stays true
        self.assertEqual(two.path.stat().st_mtime_ns, stamp)

    def test_a_failed_offer_offers_the_same_package_again(self):
        class Flaky:
            def __init__(self):
                self.offers = []

            def offer_file(self, world_id, path, to=None):
                self.offers.append(path)
                if len(self.offers) == 1:
                    raise OSError("network down")
                digest, size = world_handoff.file_digest(path)
                return {"sha256": digest, "size": size}

            def status(self):
                return {"transfers": []}

        engine = SimpleNamespace(run=SimpleNamespace(world=KEY), worlds={KEY: self.world},
                                 _epoch_retired=lambda world_id, epoch: False)
        clock = [0.0]
        transport = Flaky()
        reported = []
        sender = ReplicaSender(engine, transport, self.root / "sent", run_now, now=lambda: clock[0])
        sender.recovered = True
        sender.reports = SimpleNamespace(source=lambda world_id, latest, final: reported.append(latest["sha256"]))
        running = SimpleNamespace(process_running=True, phase=SimpleNamespace(name="PLAYING"))
        sender.tick(running)
        engine.run = None
        sender.tick(SimpleNamespace(process_running=False, phase=SimpleNamespace(name="STOPPED")))
        sender.seed_tick()                               # the send at Save and stop fails: "Not sent…"
        self.assertEqual(sender.send_now(WORLD_ID), True)   # Try again
        sender.seed_tick()
        self.assertEqual(len(transport.offers), 2)
        self.assertEqual(transport.offers[0], transport.offers[1])   # the same package, not packed twice
        self.assertEqual(len(set(reported)), 1)          # one SHA for one snapshot, however often it goes out
        self.assertEqual(len(list((self.root / "sent" / WORLD_ID).glob("*.sharever-world"))), 1)

    def test_the_copy_matching_the_latest_save_replaces_a_twin_with_another_sha(self):
        a = world_handoff.export_package(self.world, self.snapshot, self.root / "a", world_id=WORLD_ID, host_epoch=4)
        b = world_handoff.export_package(self.world, self.snapshot, self.root / "b", world_id=WORLD_ID, host_epoch=4,
                                         play={"maxPlayers": 9, "pve": None, "gamma": None, "damage": None,
                                               "passwordProtected": False})
        self.assertNotEqual(a.sha256, b.sha256)
        store = ReplicaStore(self.root / "replicas")
        store.accept(WORLD_ID, a.path, a.sha256, a.size)
        with self.assertRaises(world_handoff.StaleHandoff):
            store.accept(WORLD_ID, shutil.copy(b.path, self.root / "b1.sharever-world"), b.sha256, b.size)
        store.accept(WORLD_ID, b.path, b.sha256, b.size, latest=True)
        self.assertEqual(store.newest(WORLD_ID)["sha256"], b.sha256)


# H5 – the claim goes out after a heartbeat, with what this PC holds and one key per attempt ----

from tests import test_device, test_web_start  # noqa: E402 - by module: classes imported by name run again here
from tests.test_social import client as social_client, WORLD as SOCIAL_WORLD  # noqa: E402


class H5HeartbeatFirstTests(unittest.TestCase):
    """A heartbeat that left after the call: only its answer lets the claim go."""

    setUp, seed = test_device.DeviceTests.setUp, test_device.DeviceTests.seed
    heartbeat, reply = test_device.DeviceTests.heartbeat, test_device.DeviceTests.reply

    def test_waits_for_a_heartbeat_sent_after_the_call(self):
        self.seed()
        self.heartbeat(300)
        fired = []
        self.assertTrue(self.session.report_now())
        self.f.advance(0)                                      # one is on its way already
        self.assertTrue(self.session.heartbeat_then(fired.append))
        self.heartbeat(300)                                    # that one left before the call: not enough
        self.assertEqual(fired, [])
        self.f.advance(2)
        self.assertEqual(self.f.requests[-1][0], "heartbeat")
        self.heartbeat(300)
        self.assertEqual(fired, [True])

    def test_without_a_link_it_says_so_at_once(self):
        fired = []
        self.assertFalse(self.session.heartbeat_then(fired.append))
        self.assertEqual(fired, [False])

    def test_a_failed_heartbeat_still_releases_the_claim(self):
        self.seed()
        self.heartbeat(300)
        fired = []
        self.session.heartbeat_then(fired.append)
        self.f.advance(2)
        self.reply("heartbeat", 500, {"error": "server_error"})
        self.assertEqual(fired, [False])


class H5ClaimBodyTests(unittest.TestCase):
    def test_holds_go_with_the_claim(self):
        holds = {"sha256": "ab" * 32, "sizeBytes": 1234}
        social, opener = social_client({"worlds/claimHost": {"ok": True, "hostEpoch": 6}})
        self.assertEqual(social.claim_host(SOCIAL_WORLD, "k" * 32, holds=holds), 6)
        self.assertEqual(opener.requests[-1][1], {"worldId": SOCIAL_WORLD, "idempotencyKey": "k" * 32, "holds": holds})

    def test_final_save_pending_names_who_it_waits_for(self):
        doc = {"error": "conflict", "reason": "final_save_pending", "since": "2026-12-08T22:14:00Z",
               "waitingFor": {"deviceId": "22222222-2222-4222-8222-222222222222", "name": "Gaming PC"}}
        social, _ = social_client({"worlds/claimHost": (409, doc)})
        from sharever_connect.social import SocialError
        with self.assertRaises(SocialError) as caught:
            social.claim_host(SOCIAL_WORLD, "k" * 32)
        self.assertEqual(caught.exception.reason, "final_save_pending")
        self.assertEqual(caught.exception.waiting_for, "Gaming PC")


class FakeClaimClient:
    def __init__(self):
        self.calls = []
        self.answers = []

    def claim_host(self, world_id, key, continue_from_last=False, holds=None):
        self.calls.append((key, holds))
        answer = self.answers.pop(0) if self.answers else 7
        if isinstance(answer, Exception):
            raise answer
        return answer


class H5ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make(self, minor=12):
        from sharever_connect.device_session import ConnectionState
        from sharever_connect.social_qt import SocialModel
        from tests.test_social import Connection

        self.beats = []
        session = SimpleNamespace(connection=Connection(ConnectionState.CONNECTED, "Linked."), site_minor=minor,
                                  crew_replicas=True, requests_refused=False,
                                  heartbeat_then=lambda callback: self.beats.append(callback) or True)
        self.client = FakeClaimClient()
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        model = SocialModel(self.client, session, attempts=self.folder / "claims.json")
        self.addCleanup(model.close)
        return model

    def settle(self, model):
        import time as _time
        deadline = _time.monotonic() + 5
        while model.busy and _time.monotonic() < deadline:
            self.app.processEvents()
            _time.sleep(0.005)
        self.app.processEvents()

    def test_the_claim_waits_for_the_heartbeat(self):
        model = self.make()
        got = []
        holds = {"sha256": "ab" * 32, "sizeBytes": 1234}
        self.assertTrue(model.claim_host(WORLD, False, lambda *answer: got.append(answer), holds=holds, attempt="a1"))
        self.settle(model)
        self.assertEqual(self.client.calls, [])               # nothing before the heartbeat answered
        self.beats.pop()(True)
        self.settle(model)
        self.assertEqual(self.client.calls[0][1], holds)
        self.assertEqual(got[0][0], 7)

    def test_holds_only_for_a_site_that_takes_them(self):
        model = self.make(minor=11)
        model.claim_host(WORLD, False, lambda *answer: None, holds={"sha256": "ab" * 32, "sizeBytes": 1}, attempt="a1")
        self.beats.pop()(True)
        self.settle(model)
        self.assertIsNone(self.client.calls[0][1])

    def test_one_key_per_attempt_survives_a_restart(self):
        from sharever_connect.social import SocialError
        model = self.make()
        self.client.answers = [SocialError("network")]
        model.claim_host(WORLD, False, lambda *answer: None, attempt="a1")
        self.beats.pop()(True)
        self.settle(model)
        first = self.client.calls[0][0]
        from sharever_connect.social_qt import SocialModel
        again = SocialModel(self.client, model.session, attempts=self.folder / "claims.json")
        self.addCleanup(again.close)
        again.claim_host(WORLD, False, lambda *answer: None, attempt="a1")
        self.beats.pop()(True)
        self.settle(again)
        self.assertEqual(self.client.calls[1][0], first)          # the same attempt: the same key
        again.claim_host(WORLD, False, lambda *answer: None, attempt="a2")
        self.beats.pop()(True)
        self.settle(again)
        self.assertNotEqual(self.client.calls[2][0], first)       # a new attempt: a new key


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class H5HoldsFromStartHereTests(C1OwnSaveTests):
    def test_the_claim_names_the_save_verified_in_place(self):
        self.crew.start_here(WORLD_ID, self.done, latest=self.latest)
        self.assertEqual(self.social.holds, {"sha256": self.latest["sha256"], "sizeBytes": self.latest["sizeBytes"]})


# Contract 2.12 – final_save_pending and lastStartFailure ----------------------------------------

class V212Tests(unittest.TestCase):
    def test_final_save_pending_says_who_it_waits_for(self):
        from sharever_connect.social import SocialError
        from sharever_connect.social_qt import CLAIM_ERRORS, start_code, start_error
        error = SocialError("conflict", 409, None, "final_save_pending", {"deviceId": "x", "name": "Gaming PC"})
        self.assertEqual(start_code(error), "final_save_pending")
        self.assertEqual(start_error(error, "start that world here", CLAIM_ERRORS),
                         "Waiting for Gaming PC to finish saving…")
        nameless = SocialError("conflict", 409, None, "final_save_pending")
        self.assertEqual(start_error(nameless, "start that world here", CLAIM_ERRORS),
                         "Waiting for the PC that hosted it to finish saving…")

    def test_last_start_failure_is_shown_without_blocking_start(self):
        from sharever_connect.views.web_worlds import last_start_failure_text
        world = {"status": "stopped", "lastStartFailure": {"deviceId": "x", "name": "Laptop", "step": "applying",
                                                           "reason": "boom", "at": "2026-12-08T22:14:00Z"}}
        self.assertEqual(last_start_failure_text(world), "Last start didn’t finish on Laptop (applying)")
        prepare = {**world, "lastStartFailure": {**world["lastStartFailure"], "step": "prepare"}}
        self.assertEqual(last_start_failure_text(prepare),
                         "Last start didn’t finish on Laptop (preparing files and mods)")
        self.assertEqual(last_start_failure_text({"status": "stopped", "lastStartFailure": None}), "")
        self.assertEqual(last_start_failure_text({**world, "status": "running"}), "")   # it runs now after all
        self.assertEqual(last_start_failure_text({"status": "stopped", "lastStartFailure": {"name": 7}}), "")


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class V212WaitTests(C1OwnSaveTests):
    def test_a_claim_waiting_for_the_final_save_retries_by_itself(self):
        waiting = "Waiting for Gaming PC to finish saving…"
        self.social.answers = [(None, waiting, "final_save_pending", None), (None, waiting, "final_save_pending", None),
                               (6, None, None)]
        seen = []
        self.crew.sleep = lambda seconds: seen.append(self.crew.status(WORLD_ID))
        self.crew.start_here(WORLD_ID, self.done, latest=self.latest)
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertEqual(len(self.social.calls), 3)
        self.assertIn(waiting, seen)

    def test_it_gives_up_waiting_after_a_while(self):
        waiting = "Waiting for Gaming PC to finish saving…"
        self.social.answer = (None, waiting, "final_save_pending", None)
        clock = [0.0]

        def sleep(seconds):
            clock[0] += seconds
        self.crew.sleep, self.crew.now = sleep, lambda: clock[0]
        self.crew.start_here(WORLD_ID, self.done, latest=self.latest)
        self.assertEqual(self.answers[-1][2], "final_save_pending")
        self.assertIsNone(self.crew.starting)


# H6 – a waiting lock per server folder, with who holds it, a timeout and cancel -----------------

import threading  # noqa: E402

from sharever_connect import server_preparation  # noqa: E402
from sharever_connect.preparation_io import PrepareCancelled, PrepareError  # noqa: E402


@unittest.skipUnless(os.name == "nt", "the install lock is Windows-only")
class H6WaitingLockTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.release = threading.Event()
        self.held = threading.Event()
        self.yielded = threading.Event()

    def hold(self, what="the server mod download", yields=True):
        def run():
            with server_preparation.lock_policy(what, yields=self.yielded if yields else None):
                with server_preparation.install_lock(self.root):
                    self.held.set()
                    while not self.release.wait(0.05):
                        if yields and self.yielded.is_set():
                            return   # the background download stops for the start
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.assertTrue(self.held.wait(5))
        self.addCleanup(lambda: (self.release.set(), thread.join(5)))
        return thread

    def test_without_a_policy_a_busy_folder_still_refuses_at_once(self):
        self.hold(yields=False)
        with self.assertRaises(PrepareError):
            with server_preparation.install_lock(self.root):
                pass

    def test_a_start_waits_says_for_what_and_the_download_yields(self):
        self.hold()
        said = []
        with server_preparation.lock_policy("Start", wait=True, report=said.append, start=True):
            with server_preparation.install_lock(self.root):
                pass
        self.assertTrue(self.yielded.is_set())
        self.assertIn("Waiting for the server mod download to finish…", said)

    def test_waiting_ends_with_a_clear_reason_after_the_timeout(self):
        self.hold("checking the server files", yields=False)
        with self.assertRaises(PrepareError) as caught:
            with server_preparation.lock_policy("Start", wait=True, timeout=0.3):
                with server_preparation.install_lock(self.root):
                    pass
        self.assertIn("checking the server files", str(caught.exception))

    def test_waiting_can_be_cancelled(self):
        self.hold(yields=False)

        def cancel():
            raise PrepareCancelled

        with self.assertRaises(PrepareCancelled):
            with server_preparation.lock_policy("Start", wait=True, cancel=cancel):
                with server_preparation.install_lock(self.root):
                    pass

    def test_a_background_download_steps_aside_while_a_start_waits(self):
        from sharever_connect.client_mods import ServerMods
        self.hold("Start", yields=False)
        waiter = threading.Thread(target=self._wait_as_start, daemon=True)
        waiter.start()
        deadline = __import__("time").monotonic() + 5
        while not server_preparation.start_waiting(self.root) and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.02)
        mods = ServerMods(self.root, server_running=lambda: False)
        with self.assertRaises(PrepareCancelled):
            mods.install(731604991, threading.Event(), lambda step: None)
        self.release.set()
        waiter.join(5)

    def _wait_as_start(self):
        with server_preparation.lock_policy("Start", wait=True, timeout=5, start=True):
            with server_preparation.install_lock(self.root):
                pass

    def test_web_commands_wait_for_the_folder(self):
        from sharever_connect.command_execution import Execution
        seen = []
        execution = Execution.__new__(Execution)
        execution._perform = lambda claim, payload, lease, allow_install: seen.append(
            server_preparation.current_policy())
        execution.host, execution.root = None, self.root
        lease = SimpleNamespace(is_set=lambda: False, progress=lambda text: None)
        claim = SimpleNamespace(kind="world.prepare")
        execution.perform(claim, None, lease)
        self.assertTrue(seen[0].wait)


# H6 – the start card says where a start stopped, why, and offers Try again ----------------------

from tests.test_social import QtCase  # noqa: E402
from tests.test_web_start import FRESH  # noqa: E402


class H6StartCardTests(QtCase):
    make = test_web_start.StartTests.make
    buttons = test_web_start.StartTests.buttons
    web_starts = test_web_start.StartTests.web_starts
    drain = test_web_start.StartTests.drain
    parity_window = test_web_start.StartTests.parity_window
    card, calls = test_web_start.StartTests.card, test_web_start.StartTests.calls

    def test_a_failed_claim_shows_a_failed_card_not_asking(self):
        from sharever_connect.social import SocialError
        view, card = self.card(FRESH)
        self.fake.claim_error = SocialError("server_error", 500)
        card.start(FRESH)
        self.settle(self.model)
        self.drain()
        view.refresh_steps()
        steps = view.steps
        self.assertFalse(steps.widget.isHidden())
        self.assertNotIn("Asking Sharever", steps.detail.text())
        self.assertEqual(steps.states[0].text(), "Didn’t finish")
        self.assertTrue(steps.detail.text())
        self.assertFalse(steps.retry.isHidden())
        self.assertFalse(steps.more.isHidden())
        self.assertTrue(steps.bar.isHidden())
        steps.retry.click()                          # Try again starts it again
        self.settle(self.model)
        self.drain()
        self.assertEqual(len(self.calls("claim_host")), 2)

    def test_a_command_that_failed_names_its_step(self):
        from sharever_connect.views.start_steps import SETTINGS, StartSteps
        steps = StartSteps()
        self.addCleanup(steps.widget.deleteLater)   # deleted by Qt after the test, never mid-event by the collector
        steps.fail("Starting Web Island", SETTINGS, "The mod 731604991 couldn’t be checked.", lambda: None,
                   lambda: None)
        self.assertEqual(steps.states[SETTINGS].text(), "Didn’t finish")
        self.assertEqual(steps.states[SETTINGS - 1].text(), "Done")
        self.assertEqual(steps.states[SETTINGS + 1].text(), "")
        self.assertIn("731604991", steps.detail.text())
        steps.set("Starting Web Island", (SETTINGS, "Applying", None, None))
        self.assertTrue(steps.retry.isHidden())     # a new start clears the failure

    def test_the_failed_step_of_a_web_command_is_kept_for_the_card(self):
        from sharever_connect.command_qt import start_failure
        from sharever_connect.command_execution import Outcome
        from sharever_connect.views.start_steps import SETTINGS
        failure = start_failure("world.applyConfig", Outcome("failed", "The settings couldn’t be written."))
        self.assertEqual((failure["step"], failure["reason"]), (SETTINGS, "The settings couldn’t be written."))
        self.assertIsNone(start_failure("world.applyConfig", Outcome("succeeded", "")))
        self.assertIsNone(start_failure("world.save", Outcome("failed", "x")))


# H7 – mod versions and the server build travel with the save -----------------------------------

MODS = ({"id": 731604991, "version": "6123456789012345678"}, {"id": 1404697612, "version": "77"})


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class H7TravelTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "host"), has_verified_save=True,
                           studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(self.world, b"save")
        self.snapshot = world_saves.take(self.world, "autosave", server_build="21000000")[0]

    def test_the_package_carries_the_mod_versions_and_build(self):
        package = world_handoff.export_package(self.world, self.snapshot, self.root / "out", world_id=WORLD_ID,
                                               host_epoch=4, mods=MODS)
        self.assertEqual(package.mods, ((731604991, "6123456789012345678"), (1404697612, "77")))
        self.assertEqual(package.server_build, "21000000")

    def test_an_older_package_without_mods_still_reads(self):
        package = world_handoff.export_package(self.world, self.snapshot, self.root / "out", world_id=WORLD_ID,
                                               host_epoch=4)
        self.assertIsNone(package.mods)

    def test_the_host_engine_reads_the_world_mods_it_prepared(self):
        from sharever_connect import travel
        state = self.root / "host" / "studio"
        state.mkdir(parents=True)
        (state / f"prepared-{WORLD_ID}.json").write_text(json.dumps({"version": 1, "plan": {}, "mods": [
            {"id": 731604991, "version": "6123456789012345678", "sha": "x", "job": "y"}]}), encoding="utf-8")
        self.assertEqual(travel.world_mods(self.root / "host", WORLD_ID),
                         [{"id": 731604991, "version": "6123456789012345678"}])
        self.assertIsNone(travel.world_mods(self.root / "nowhere", WORLD_ID))

    def test_a_newer_build_on_the_save_asks_for_a_server_update(self):
        from sharever_connect import travel
        install = self.root / "here"
        package = world_handoff.export_package(self.world, self.snapshot, self.root / "out", world_id=WORLD_ID,
                                               host_epoch=4, mods=MODS)
        travel.arrived(install, package, local_build="20999999")
        self.assertEqual(travel.update_wanted(install, current="20999999"), "21000000")
        self.assertIsNone(travel.update_wanted(install, current="21000000"))   # updated: nothing wanted
        travel.arrived(install, package, local_build="21000001")
        self.assertIsNone(travel.update_wanted(install, current="21000001"))

    def test_mods_that_changed_since_the_save_are_named(self):
        from sharever_connect import travel
        install = self.root / "here"
        package = world_handoff.export_package(self.world, self.snapshot, self.root / "out", world_id=WORLD_ID,
                                               host_epoch=4, mods=MODS)
        travel.arrived(install, package, local_build="21000000")
        now = [{"id": 731604991, "version": "6123456789012345678"}, {"id": 1404697612, "version": "78"}]
        self.assertEqual(travel.changed_mods(install, WORLD_ID, now), [1404697612])
        self.assertEqual(travel.changed_mods(install, OTHER, now), [])


import json  # noqa: E402


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class H7WiringTests(C1OwnSaveTests):
    def test_a_crew_copy_carries_the_hosts_mods(self):
        state = self.install / "studio"
        state.mkdir(parents=True, exist_ok=True)
        (state / f"prepared-{WORLD_ID}.json").write_text(json.dumps({"version": 1, "plan": {}, "mods": [
            {"id": 731604991, "version": "61", "sha": "x", "job": "y"}]}), encoding="utf-8")
        self.assertEqual(self.engine.travelling_mods(KEY), [{"id": 731604991, "version": "61"}])

    def test_an_arrived_save_keeps_what_travelled(self):
        self.crew.start_here(WORLD_ID, self.done, latest=self.latest)
        self.assertTrue((self.install / "studio" / f"travelled-{WORLD_ID}.json").is_file())

    def test_prepare_updates_old_server_files_first(self):
        from unittest.mock import patch
        from sharever_connect import command_execution, travel
        (self.install / "studio").mkdir(parents=True, exist_ok=True)
        (self.install / "studio" / travel.UPDATE).write_text(json.dumps({"build": "99"}), encoding="utf-8")
        execution = command_execution.Execution.__new__(command_execution.Execution)
        execution.host, execution.root, execution.manual = MagicMock(), self.install, ()
        execution.host._superseded.return_value = False
        execution.host.web_deleted.return_value = False
        execution.studio = MagicMock()
        execution.studio.prepare.return_value = {"mods": []}
        said = []
        lease = SimpleNamespace(is_set=lambda: False, progress=said.append)
        claim = SimpleNamespace(kind="world.prepare", scope=SimpleNamespace(world_id=WORLD_ID), world_name="W")
        payload = SimpleNamespace(map_id="TheIsland", active_mods=())
        with patch.object(command_execution, "RECEIPT", "studio/" + travel.UPDATE), \
                patch.object(command_execution, "server_build", return_value="98"), \
                patch.object(command_execution, "discover", return_value=SimpleNamespace(
                    steam_roots=(), libraries=(), installations=())), \
                patch.object(command_execution, "prepare_server") as prepared, \
                patch.object(command_execution, "check_install"), \
                patch.object(command_execution.Execution, "_report", return_value=None):
            execution._perform(claim, payload, lease, allow_install=False)
        prepared.assert_called_once()
        self.assertTrue(any("Updating the ARK server files" in text for text in said))


# M8 – a seed goes once another PC took the world over, or the world is gone ---------------------

class M8SeedTests(unittest.TestCase):
    def make(self, retired=False, deleted=False):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        path = root / "w.sharever-world"
        path.write_bytes(b"x")
        engine = SimpleNamespace(run=None, worlds={}, _epoch_retired=lambda world_id, epoch: retired,
                                 web_deleted=lambda world_id: deleted)
        offers = []
        transport = SimpleNamespace(offer_file=lambda world_id, p, to=None: offers.append(p) or {"sha256": SHA_A,
                                                                                                    "size": 1},
                                    open_world=lambda world_id: True, close_world=lambda world_id: None,
                                    cancel_transfer=lambda sha: None)
        sender = ReplicaSender(engine, transport, root / "sent", run_now)
        sender.latest[WORLD] = fingerprint(SHA_A, epoch=3)
        sender.seeds[WORLD] = __import__("sharever_connect.replication", fromlist=["Seed"]).Seed(
            WORLD, path, SHA_A, 1, verified=True)
        return sender, offers

    def test_a_seed_still_goes_out_while_this_pc_hosts_it(self):
        sender, offers = self.make()
        sender.seed_tick()
        self.assertEqual(len(offers), 1)

    def test_superseded_drops_the_seed(self):
        sender, offers = self.make(retired=True)
        sender.seed_tick()
        self.assertEqual(offers, [])
        self.assertNotIn(WORLD, sender.seeds)

    def test_a_world_deleted_on_the_site_drops_the_seed(self):
        sender, offers = self.make(deleted=True)
        sender.seed_tick()
        self.assertEqual(offers, [])
        self.assertNotIn(WORLD, sender.seeds)


# M9 – Start during a background save fetch waits for it instead of failing ----------------------

@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class M9QueueTests(C1OwnSaveTests):
    def test_start_waits_for_a_background_fetch_then_runs(self):
        later = []
        self.crew.spawn = lambda work, done: later.append((work, done)) or True
        other = dict(self.latest, sha256="d" * 64)
        self.assertTrue(self.crew.fetch_latest(OTHER, other, lambda error, code: None))   # the background sync
        self.assertTrue(self.crew.start_here(WORLD_ID, self.done, latest=self.latest))   # queued, not refused
        self.assertEqual(self.answers, [])
        self.crew.spawn = run_now
        work, done = later.pop(0)
        done(None, PrepareError("nobody had it"))                                         # the fetch ends
        self.assertEqual(self.answers, [(6, None, None)])


# M10 – a running host that another PC took over keeps a local "fork" save first ---------------

class M10ForkTests(unittest.TestCase):
    def make(self, save_fails=False):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / "state").mkdir()
        engine = ArkHosting(root / "state" / "ark-local-worlds.json", lambda evidence: None)
        world = World(KEY, "TheIsland", "Crew Island", str(root / "here"), has_verified_save=True, studio=True,
                      managed_epoch=4)
        engine.worlds[KEY] = world
        self.events = []
        process = SimpleNamespace(kill=lambda: self.events.append("kill"), wait=lambda seconds: 0)
        engine._process = lambda run, w: process

        def save(run, w, *, moved=False):
            self.assertTrue(moved, "this save goes ahead although another PC has the world")
            if save_fails:
                raise PrepareError("no answer")
            self.events.append("save")
            return run, ("stamp",)

        engine._save = save
        engine._snapshot = lambda w, reason, stamp: self.events.append(("snapshot", reason)) or True
        engine._write = lambda **kw: None
        engine._emit = lambda *a, **kw: None
        run = SimpleNamespace(world=KEY, pid=1, started=0, studio_scope=SimpleNamespace(world_id=WORLD_ID, epoch=4))
        return engine, world, run

    def test_it_saves_and_keeps_a_fork_before_it_stops(self):
        engine, world, run = self.make()
        self.assertTrue(engine._retire(world, run))
        self.assertEqual(self.events, ["save", ("snapshot", "fork"), "kill"])

    def test_a_save_that_fails_never_keeps_it_running(self):
        engine, world, run = self.make(save_fails=True)
        self.assertTrue(engine._retire(world, run))
        self.assertEqual(self.events, ["kill"])

    def test_fork_is_a_known_reason_with_a_label(self):
        from sharever_connect.views.worlds import REASONS as LABELS
        self.assertIn("fork", world_saves.REASONS)
        self.assertIn("fork", LABELS)


# A1 – an update never rotates the device credential (a lost answer would cost the device id) ----

class A1NoRotationOnUpdateTests(unittest.TestCase):
    setUp, seed = test_device.DeviceTests.setUp, test_device.DeviceTests.seed
    heartbeat, reply = test_device.DeviceTests.heartbeat, test_device.DeviceTests.reply

    def test_a_new_version_keeps_its_credential(self):
        self.seed(version="0.1.0")                 # stored by an older Connect
        self.heartbeat(5)
        self.assertNotIn("credential/rotate", [request[0] for request in self.f.requests])
        self.assertFalse(self.f.credential.rotation_pending)

    def test_it_still_renews_before_the_credential_runs_out(self):
        self.seed()
        self.heartbeat(5, lifetime=13 * 86400)
        self.assertEqual(self.f.requests[-1][0], "credential/rotate")


# A2 – unknown answers are tolerated, and every call leaves its status and code in the log -------

class A2ToleranceTests(unittest.TestCase):
    HEADERS = {"content-type": "application/json", "cache-control": "no-store", "x-sharever-contract": "2"}

    def test_an_unknown_error_word_is_kept_not_a_protocol_error(self):
        from sharever_connect.device_protocol import decode_reply
        import json as _json
        reply = decode_reply("heartbeat", 409, self.HEADERS, _json.dumps({"error": "brand_new"}).encode(), 0)
        self.assertEqual(reply.error, "brand_new")
        odd = decode_reply("heartbeat", 409, self.HEADERS, _json.dumps({"error": "<b>x</b>"}).encode(), 0)
        self.assertEqual(odd.error, "protocol_error")

    def test_every_device_call_logs_its_status_and_code_only(self):
        from sharever_connect.device_protocol import decode_reply
        import json as _json
        with self.assertLogs("sharever_connect.device_protocol", "INFO") as logs:
            decode_reply("heartbeat", 409, self.HEADERS,
                         _json.dumps({"error": "fenced", "secret": "shvd_" + "a" * 64}).encode(), 0)
        line = "\n".join(logs.output)
        self.assertIn("heartbeat", line)
        self.assertIn("409", line)
        self.assertIn("fenced", line)
        self.assertNotIn("shvd_", line)

    def test_every_social_call_logs_its_status_and_code(self):
        social, _ = social_client({"worlds/claimHost": (409, {"error": "needs_latest_save"})})
        from sharever_connect.social import SocialError
        with self.assertLogs("sharever_connect.social", "INFO") as logs:
            with self.assertRaises(SocialError):
                social.claim_host(SOCIAL_WORLD, "k" * 32)
        self.assertIn("worlds/claimHost 409 needs_latest_save", "\n".join(logs.output))


# M1 extra – quitting before the crew has the last save asks first ------------------------------

class QuitWarningTests(unittest.TestCase):
    def sender(self, seeds=(), finals=None):
        sender = SimpleNamespace(seeds={world: SimpleNamespace(state=state) for world, state in seeds},
                                 finals=dict(finals or {}), final_pending=lambda world: world in (finals or {}))
        return sender

    def crew(self, sender):
        crew = CrewHosting.__new__(CrewHosting)
        crew.sender = sender
        return crew

    def test_a_seed_still_on_its_way_counts(self):
        self.assertEqual(self.crew(self.sender([(WORLD, "sending")])).unsent_last_saves(), [WORLD])
        self.assertEqual(self.crew(self.sender([(WORLD, "failed")])).unsent_last_saves(), [WORLD])

    def test_a_final_save_not_packed_yet_counts(self):
        self.assertEqual(self.crew(self.sender(finals={OTHER: 5.0})).unsent_last_saves(), [OTHER])

    def test_nothing_pending_says_nothing(self):
        self.assertEqual(self.crew(self.sender()).unsent_last_saves(), [])
        self.assertEqual(self.crew(None).unsent_last_saves(), [])

    def test_quit_asks_to_stay_open_while_the_crew_lacks_it(self):
        from unittest.mock import patch
        from sharever_connect import window as window_module
        asked = []
        fake = SimpleNamespace(preparation=None, activity=lambda: window_module.HostActivity.IDLE,
                               restore_window=lambda: None, finish_exit=lambda: asked.append("quit"),
                               ctx=SimpleNamespace(crew=SimpleNamespace(unsent_last_saves=lambda: [WORLD])),
                               crew_can_host=lambda worlds: None)   # not known: asks, to be safe

        def stay(parent, title, detail, action, **kw):
            asked.append(title)
            return False   # "Keep Connect open"

        with patch.object(window_module, "confirm", stay):
            window_module.MainWindow.request_exit(fake)
        self.assertEqual(asked, ["Your crew doesn’t have the last save yet"])


# M11 – right before the first start after a takeover, the files in place are proven -------------

@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class M11ProofTests(C1OwnSaveTests):
    def arrive(self):
        self.crew.start_here(WORLD_ID, self.done, latest=self.latest)
        return self.engine.worlds[KEY]

    def test_the_save_in_place_is_proven_and_logged(self):
        from sharever_connect import travel
        world = self.arrive()
        self.assertTrue(travel.prove(world))
        history = (Path(world.install) / "worlds" / KEY / "history.jsonl").read_text(encoding="utf-8")
        self.assertIn('"event":"pre-start-proof"', history)
        self.assertIn('"ok":true', history)

    def test_files_changed_after_the_check_stop_the_start(self):
        from sharever_connect import travel
        world = self.arrive()
        (world.directory / "TheIsland.ark").write_bytes(b"something-else" * 100)
        with self.assertRaises(PrepareError):
            travel.prove(world)
        history = (Path(world.install) / "worlds" / KEY / "history.jsonl").read_text(encoding="utf-8")
        self.assertIn('"ok":false', history)

    def test_a_world_that_never_travelled_needs_no_proof(self):
        from sharever_connect import travel
        self.assertFalse(travel.prove(self.engine.worlds[KEY]))


class M12FastPrepareTests(unittest.TestCase):
    """After a takeover the host epoch rises. A prepare receipt from a minute ago, for the same world,
    revision, build and mods, must not make every mod go through Steam again: only the epoch changed."""

    def setUp(self):
        from contextlib import nullcontext
        from tempfile import TemporaryDirectory
        from threading import Event
        from unittest.mock import patch

        from sharever_connect.ark_studio import StudioEngine
        from sharever_connect.server_preparation import SteamBuild

        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.engine = StudioEngine(self.root)
        self.cancel = Event()
        self.reports = []
        self.now = [1_000_000.0]
        build = SteamBuild("21291776", "1100426918788335118", 0, 0)
        self.enterContext(patch("sharever_connect.ark_studio.check_install", return_value=self.root / "ARK.exe"))
        self.enterContext(patch("sharever_connect.ark_studio.prepared_build", return_value=build))
        self.enterContext(patch("sharever_connect.ark_studio.install_lock", side_effect=lambda _: nullcontext()))
        self.enterContext(patch("sharever_connect.ark_studio.uses_executable", return_value=False))
        self.enterContext(patch("sharever_connect.ark_studio._require_space"))
        self.enterContext(patch("sharever_connect.ark_studio.time.time", side_effect=lambda: self.now[0]))
        installed = lambda number, *_: {"id": number, "version": "1"}
        self.acquire = self.enterContext(patch.object(self.engine.workshop, "acquire", side_effect=installed))
        self.enterContext(patch.object(self.engine.workshop, "installed", side_effect=installed))

    def preparation(self, epoch, revision=1, mods=("1404697612",)):
        from sharever_connect.ark_studio_config import Configuration, Scope

        return Configuration.parse(Scope(WORLD, revision, epoch), {
            "game": "ark_se", "mapId": "TheIsland", "hostEpoch": epoch, "catalogVersion": 2,
            "launch": {"branch": "public", "flags": []}, "settings": {}, "iniOverrides": "",
            "gameIniOverrides": "", "activeMods": list(mods),
            "mods": [{"id": number, "enabled": True} for number in mods]}).preparation

    def prepare(self, preparation):
        return self.engine.prepare(preparation, self.cancel, lambda update: self.reports.append(update.stage),
                                   reuse_verified=True)

    def test_a_fresh_receipt_carries_over_to_the_new_epoch(self):
        self.prepare(self.preparation(3))
        self.assertEqual(self.acquire.call_count, 1)
        self.now[0] += 120
        receipt = self.prepare(self.preparation(4))
        self.assertEqual(self.acquire.call_count, 1, "no Steam round trip for an epoch change only")
        self.assertEqual(receipt["plan"]["scope"][2], 4)
        self.assertEqual(self.engine._require_prepared(self.preparation(4)), receipt)
        self.assertIn("World and mods already checked", self.reports)

    def test_an_old_receipt_checks_the_mods_again(self):
        self.prepare(self.preparation(3))
        self.now[0] += 31 * 60
        self.prepare(self.preparation(4))
        self.assertEqual(self.acquire.call_count, 2)

    def test_a_new_revision_or_other_mods_are_never_carried_over(self):
        self.prepare(self.preparation(3))
        self.prepare(self.preparation(4, revision=2))
        self.assertEqual(self.acquire.call_count, 2)
        self.prepare(self.preparation(5, revision=2, mods=("1999447172",)))
        self.assertEqual(self.acquire.call_count, 3)

    def test_an_older_epoch_is_never_carried_over(self):
        self.prepare(self.preparation(4))
        from sharever_connect.preparation_io import PrepareError
        with self.assertRaises(PrepareError):
            self.prepare(self.preparation(3, revision=2))


class L14PrivateHandoverFolderTests(unittest.TestCase):
    """Save copies carry the server password in handoff.json (a crew needs it to host). DPAPI can't
    protect it inside the package (the bytes are the save's identity, and DPAPI keys are per PC), so the
    folders that hold packages are private to this Windows user: no inherited entries for other accounts."""

    def test_the_folder_gets_a_private_acl_once(self):
        from tempfile import TemporaryDirectory

        from sharever_connect import private_folder

        calls = []
        folder = Path(self.enterContext(TemporaryDirectory())) / "handover"
        run = lambda args: calls.append(args) or 0
        private_folder.make_private(folder, sid="S-1-5-21-1-2-3-1001", run=run)
        self.assertTrue(folder.is_dir())
        self.assertEqual(len(calls), 1)
        args = calls[0]
        self.assertTrue(args[0].lower().endswith("icacls.exe"))
        self.assertEqual(args[1], str(folder))
        self.assertIn("/inheritance:r", args)
        grants = [args[i + 1] for i, value in enumerate(args) if value == "/grant:r"]
        self.assertEqual(sorted(grants), sorted(["*S-1-5-21-1-2-3-1001:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
                                                 "*S-1-5-32-544:(OI)(CI)F"]))
        private_folder.make_private(folder, sid="S-1-5-21-1-2-3-1001", run=run)
        self.assertEqual(len(calls), 1, "done once per folder")

    def test_a_failure_is_logged_and_retried_next_time(self):
        from tempfile import TemporaryDirectory

        from sharever_connect import private_folder

        folder = Path(self.enterContext(TemporaryDirectory())) / "handover"
        with self.assertLogs("sharever_connect.private_folder", "WARNING"):
            self.assertFalse(private_folder.make_private(folder, sid="S-1-5-21-1", run=lambda args: 5))
        calls = []
        self.assertTrue(private_folder.make_private(folder, sid="S-1-5-21-1", run=lambda a: calls.append(a) or 0))
        self.assertEqual(len(calls), 1)

    def test_no_sid_means_no_change(self):
        from tempfile import TemporaryDirectory

        from sharever_connect import private_folder

        folder = Path(self.enterContext(TemporaryDirectory())) / "handover"
        calls = []
        self.assertFalse(private_folder.make_private(folder, sid=None, run=lambda a: calls.append(a) or 0))
        self.assertEqual(calls, [])

    @unittest.skipUnless(__import__("os").name == "nt", "Windows ACLs")
    def test_the_real_acl_has_no_inherited_entries(self):
        import subprocess
        from tempfile import TemporaryDirectory

        from sharever_connect import private_folder

        folder = Path(self.enterContext(TemporaryDirectory())) / "handover"
        self.assertTrue(private_folder.make_private(folder))
        (folder / "x.txt").write_text("ok")
        self.assertEqual((folder / "x.txt").read_text(), "ok")
        listing = subprocess.run(["icacls", str(folder)], capture_output=True, text=True).stdout
        self.assertNotIn("(I)", listing.split(str(folder), 1)[1].splitlines()[0])

    def test_command_center_makes_the_handover_folder_private(self):
        source = (Path(__file__).parents[1] / "sharever_connect/command_qt.py").read_text(encoding="utf-8")
        self.assertTrue("make_private(folder)" in source)


class A3ReleaseGateTests(unittest.TestCase):
    """One script decides whether a build may ship: Python tests, contract pin, netd's Go tests, version."""

    def load(self):
        import importlib.util

        path = Path(__file__).parents[1] / "scripts" / "release_gate.py"
        spec = importlib.util.spec_from_file_location("release_gate", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_every_step_runs_and_any_failure_fails_the_gate(self):
        gate = self.load()
        ran = []
        ok = lambda name: (lambda: ran.append(name) or gate.Result(name, "passed", ""))
        steps = [ok("python"), ok("contract"), lambda: ran.append("go") or gate.Result("go", "failed", "1 failed")]
        results, passed = gate.run(steps)
        self.assertEqual(ran, ["python", "contract", "go"])
        self.assertFalse(passed)
        self.assertEqual([r.state for r in results], ["passed", "passed", "failed"])

    def test_a_missing_go_toolchain_is_a_failure_unless_allowed(self):
        gate = self.load()
        self.assertEqual(gate.go_tests(find=lambda _: None).state, "failed")
        self.assertEqual(gate.go_tests(find=lambda _: None, allow_missing=True).state, "skipped")
        results, passed = gate.run([lambda: gate.Result("go", "skipped", "no Go")])
        self.assertTrue(passed)

    def test_version_and_changelog_must_agree(self):
        gate = self.load()
        self.assertEqual(gate.version_check("0.4.8", "# Changelog\n\n## 0.4.8\n").state, "passed")
        self.assertEqual(gate.version_check("0.4.8", "# Changelog\n\n## 0.4.7\n").state, "failed")

    def test_a_failed_run_lists_every_failure_not_only_the_first(self):
        gate = self.load()
        bar, line = "=" * 70, "-" * 70
        text = (f"..F.E\n{bar}\nFAIL: test_a (t.T.test_a)\n{line}\nTraceback (most recent call last):\n"
                f"AssertionError: 1 != 2\n\n{bar}\nERROR: test_b (t.T.test_b)\n{line}\nTraceback (most recent "
                f"call last):\nKeyError: 'k'\n\n{line}\nRan 5 tests in 0.1s\n\nFAILED (failures=1, errors=1)\n")
        shown = gate._failures(text)
        for part in ("FAIL: test_a", "AssertionError: 1 != 2", "ERROR: test_b", "KeyError: 'k'", "Ran 5 tests",
                     "FAILED (failures=1, errors=1)"):
            self.assertIn(part, shown)

    def test_a_crash_shows_every_threads_stack(self):
        gate = self.load()
        text = ("....\nWindows fatal exception: access violation\n\nThread 0x01 (most recent call first):\n"
                "  File \"x.py\", line 1 in run\n\nCurrent thread 0x02 (most recent call first):\n"
                "  File \"t.py\", line 9 in test_a\n")
        shown = gate._crash(text)
        self.assertTrue(shown.startswith("Windows fatal exception: access violation"))
        self.assertIn("t.py\", line 9 in test_a", shown)
        self.assertEqual(gate._crash("OK"), "")


class CrewCopyCadenceTests(unittest.TestCase):
    """The crew gets a fresh copy about every 10 minutes while a world runs, and soon after every save."""

    def test_saves_and_copies_come_every_ten_minutes(self):
        from sharever_connect import ark_hosting, replication, save_reports
        self.assertEqual(ark_hosting.AUTO_SAVE_SECONDS, 10 * 60)
        self.assertEqual(replication.REPLICA_INTERVAL, 10 * 60)
        self.assertLessEqual(replication.MIN_GAP, 2 * 60, "a save soon after the last copy still goes out")
        self.assertEqual(save_reports.RUNNING_GAP, 10 * 60, "Sharever hears of each copy-worthy save")


class NetdOfferAccessTests(unittest.TestCase):
    """B1 and L13 on Connect's side: sharever.app's mayHost reaches netd, and both sides allow the same size."""

    def test_may_host_is_passed_to_netd_only_as_a_real_bool(self):
        from sharever_network.supervisor import _peer
        base = {"deviceId": "d1", "displayName": "Anna", "role": "guest", "publicKey": "k", "endpoints": []}
        self.assertIs(_peer({**base, "mayHost": True})["mayHost"], True)
        self.assertIs(_peer({**base, "mayHost": False})["mayHost"], False)
        self.assertNotIn("mayHost", _peer(base), "an older Sharever says nothing")
        self.assertNotIn("mayHost", _peer({**base, "mayHost": "yes"}))

    def test_netd_moves_every_package_connect_may_report(self):
        import re
        from pathlib import Path
        from sharever_connect.world_handoff import MAX_BYTES
        source = (Path(__file__).resolve().parents[1] / "sharever_network" / "netd" / "transfer.go").read_text("utf-8")
        shift = int(re.search(r"maxTransferSize\s*=\s*(\d+)\s*<<\s*30", source).group(1))
        self.assertEqual(shift * 1024**3, MAX_BYTES)


@unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
class NetdTokenAtRestTests(unittest.TestCase):
    """netd keeps its API token DPAPI-protected ("dpapi:<base64>"); Connect still reads it, and older plain ones."""

    def home(self):
        import tempfile
        from pathlib import Path
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        return folder

    def test_a_protected_token_is_read(self):
        import base64
        from sharever_network import client
        home, token = self.home(), "ab" * 32
        sealed = client.TokenDPAPI().protect(token.encode("ascii"))
        (home / "api-token").write_text("dpapi:" + base64.b64encode(sealed).decode("ascii") + "\n", encoding="ascii")
        self.assertEqual(client.read_token(home), token)

    def test_a_plain_token_from_an_older_netd_is_read(self):
        from sharever_network import client
        home = self.home()
        (home / "api-token").write_text("cd" * 32 + "\n", encoding="ascii")
        self.assertEqual(client.read_token(home), "cd" * 32)

    def test_an_unreadable_token_is_none(self):
        from sharever_network import client
        home = self.home()
        (home / "api-token").write_text("dpapi:AAAA\n", encoding="ascii")
        self.assertIsNone(client.read_token(home))

    def test_the_same_entropy_as_netd(self):
        import re
        from pathlib import Path
        from sharever_network import client
        source = (Path(__file__).resolve().parents[1] / "sharever_network" / "netd" / "secrets.go").read_text("utf-8")
        go = re.search(r'tokenEntropy\s*=\s*\[\]byte\("([^"]+)"\)', source).group(1)
        self.assertEqual(client.TokenDPAPI.entropy, go.encode("ascii"))
