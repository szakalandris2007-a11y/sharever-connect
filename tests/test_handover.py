"""Host handover (contract v2.2): the world package and the source/target flows, with fakes.

Two "PCs" (A, the current host, and B, the target) each have a real ArkHosting engine, command
journal and HandoverWorker on temporary folders. The device and the file transfer are fakes:
the device checks every snapshots/report payload against the contract and answers it; the
transport is handover.MemoryTransport. No ARK, network or sharever.app is used.
"""

import json
import os
import shutil
import tempfile
import unittest
import uuid
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_worlds import World, own_world_directory, save_stamp
from sharever_connect.command_journal import CommandJournal
from sharever_connect.device_protocol import HANDOVER_FEATURES, Reply, decode_reply, encode_request
from sharever_connect.handover import HandoverWorker, MemoryTransport
from sharever_connect.preparation_io import PrepareError
from sharever_connect.world_handoff import HandoffError, StaleHandoff

WORLD_ID = "313dd61d-1683-4022-a691-4919f2d121f2"
KEY = uuid.UUID(WORLD_ID).hex
HANDOVER = "6f1b8f3a-4a52-4c8e-9a51-0f3f6f0c2b11"
EXPIRES = "2026-12-05T13:00:00+00:00"


class Protection:
    def protect(self, data):
        return data[::-1]

    def unprotect(self, data):
        return data[::-1]


class Device:
    """Checks each snapshots/report against the contract and answers it at once."""

    def __init__(self, name):
        self.command_identity = "device-" + name
        self.reports = []
        self.answer = None   # None: success; else a Reply to return

    def report_snapshot(self, payload, callback):
        encode_request("snapshots/report", payload)  # raises if it breaks the contract
        self.reports.append(payload)
        reply = self.answer or Reply(200, {"snapshotId": str(uuid.uuid4())}, "")
        callback(reply)
        return True


def write_saves(world, content=b"map-1"):
    own_world_directory(world, allow_create=True)
    (world.directory / "TheIsland.ark").write_bytes(content * 1000)
    (world.directory / "12345.arkprofile").write_bytes(b"profile" * 100)


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class HandoverTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.files = {}
        self.clock = [100.0]
        self.a = self.pc("a")
        self.b = self.pc("b")

    def pc(self, name):
        folder = self.root / name
        install = folder / "hosting"
        (install / "server").mkdir(parents=True)
        engine = ArkHosting(folder / "state" / "ark-local-worlds.json", lambda evidence: None)
        engine.path.parent.mkdir(parents=True)
        journal = CommandJournal(folder / "state" / "commands.sqlite3", protection=Protection())
        self.addCleanup(journal.close)
        device = Device(name)
        transport = MemoryTransport(self.files)
        statuses = []

        def run(work, done):
            try:
                result, error = work(), None
            except Exception as failure:
                result, error = None, failure
            done(result, error)
            return True

        worker = HandoverWorker(journal, device, engine, transport, folder / "state" / "handover", lambda: install,
                                run, run, on_change=statuses.append, now=lambda: self.clock[0])
        return SimpleNamespace(engine=engine, journal=journal, device=device, transport=transport, worker=worker,
                               install=install, statuses=statuses)

    def host_world(self, pc, *, epoch=1, content=b"map-1"):
        world = World(KEY, "TheIsland", "Crew Island", str(pc.install), has_verified_save=True, studio=True,
                      managed_epoch=epoch, session_name="Crew Island")
        write_saves(world, content)
        pc.engine.worlds[KEY] = world
        pc.engine._write(run=None)
        world_saves.take(world, "pre-stop")
        return world

    def heartbeat(self, pc, role=None, *, epoch=1, source=None, superseded=()):
        handovers = [] if role is None else [{
            "handoverId": HANDOVER, "worldId": WORLD_ID, "role": role, "hostEpoch": epoch,
            "expiresAt": EXPIRES, "sourceSnapshot": source}]
        if superseded:
            pc.journal.supersede(pc.device.command_identity, [{"worldId": WORLD_ID, "hostEpoch": e} for e in superseded])
        pc.worker.heartbeat({"handovers": handovers, "supersededWorlds": []})

    def source_snapshot(self):
        report = self.a.device.reports[-1]
        row = self.a.journal.handover(self.a.device.command_identity, HANDOVER)
        return {"snapshotId": row["snapshot"], "sha256": report["sha256"], "sizeBytes": report["sizeBytes"]}

    def status(self, pc):
        return pc.statuses[-1][-1] if pc.statuses and pc.statuses[-1] else None

    # ---------------------------------------------------------------------------------------
    def test_happy_path_source_to_target(self):
        world = self.host_world(self.a)
        self.assertEqual(self.a.worker.features(), HANDOVER_FEATURES)
        self.heartbeat(self.a, "source")
        source = self.a.device.reports[-1]
        self.assertEqual((source["role"], source["worldId"], source["hostEpoch"]), ("source", WORLD_ID, 1))
        offered = self.files[WORLD_ID]
        self.assertEqual((source["sha256"], source["sizeBytes"]), (offered[1], offered[2]))  # the exact archive
        self.assertEqual(self.status(self.a).state, "sending")

        self.heartbeat(self.b, "target", source=self.source_snapshot())
        replica = self.b.device.reports[-1]
        self.assertEqual(replica["role"], "replica")
        self.assertEqual((replica["sha256"], replica["sizeBytes"]), (source["sha256"], source["sizeBytes"]))
        self.assertEqual(replica["sourceSnapshotId"], self.source_snapshot()["snapshotId"])
        status = self.status(self.b)
        self.assertEqual((status.role, status.state, status.message),
                         ("target", "ready", "Ready. This PC has the latest save and can host it now."))
        imported = self.b.engine.worlds[KEY]
        self.assertTrue(imported.studio and imported.has_verified_save)
        self.assertIsNone(imported.managed_epoch)  # set by its first start at the new epoch
        self.assertEqual(imported.session_name, "Crew Island")
        self.assertEqual((imported.directory / "TheIsland.ark").read_bytes(),
                         (world.directory / "TheIsland.ark").read_bytes())
        newest = world_saves.snapshots(imported)[-1]
        self.assertEqual((newest.reason, newest.seq), ("handoff", 1))  # the source's seq travels with it
        self.assertEqual(list((self.root / "b" / "state" / "handover" / "in").iterdir()), [])  # file cleaned up

        # A heartbeat again: nothing is reported or offered twice.
        reports = len(self.b.device.reports)
        self.heartbeat(self.b, "target", source=self.source_snapshot())
        self.assertEqual(len(self.b.device.reports), reports)

        # The owner completes it on sharever.app: A is superseded and keeps its files.
        self.heartbeat(self.a, None, superseded=(1,))
        status = self.status(self.a)
        self.assertEqual((status.state, status.role), ("superseded", "source"))
        self.assertTrue((world.directory / "TheIsland.ark").is_file())
        self.assertEqual(list((self.root / "a" / "state" / "handover" / "out").iterdir()), [])

    def test_source_waits_for_the_world_to_stop(self):
        self.host_world(self.a)
        self.a.engine.run = SimpleNamespace(world=KEY)
        self.heartbeat(self.a, "source")
        self.assertEqual(self.status(self.a).state, "waiting_for_stop")
        self.assertEqual((self.a.device.reports, self.files), ([], {}))
        self.a.engine.run = None
        self.a.worker.tick()
        self.assertEqual(self.status(self.a).state, "sending")

    def test_transfer_failure_keeps_the_old_host_and_retries(self):
        world = self.host_world(self.a)
        self.heartbeat(self.a, "source")
        self.b.transport.fail = True
        self.heartbeat(self.b, "target", source=self.source_snapshot())
        status = self.status(self.b)
        self.assertEqual((status.state, status.retrying), ("failed", True))
        self.assertIn("Couldn’t download", status.error)
        self.assertNotIn(KEY, self.b.engine.worlds)
        self.assertEqual([report["role"] for report in self.b.device.reports], [])
        self.assertEqual(self.status(self.a).state, "sending")  # the old host keeps its world and epoch
        self.assertTrue((world.directory / "TheIsland.ark").is_file())
        self.b.transport.fail = False
        self.b.worker.tick()
        self.assertEqual(self.status(self.b).state, "failed")  # waits before retrying
        self.clock[0] += 31
        self.b.worker.tick()
        self.assertEqual(self.status(self.b).state, "ready")

    def test_an_import_that_stopped_halfway_is_finished_on_retry(self):
        # The saves were already put in place when listing the world failed (disk full, Connect closed).
        # The retry must finish it, not refuse it as "already has the same save".
        from unittest.mock import patch

        from sharever_connect import ark_hosting
        world = self.host_world(self.a)
        self.heartbeat(self.a, "source")
        calls = []

        def flaky(*args):
            calls.append(args)
            if len(calls) == 1:
                raise OSError("disk full")

        with patch.object(ark_hosting, "restore_access", side_effect=flaky):
            self.heartbeat(self.b, "target", source=self.source_snapshot())
            status = self.status(self.b)
            self.assertEqual((status.state, status.retrying), ("failed", True))
            self.assertNotIn(KEY, self.b.engine.worlds)
            self.clock[0] += 31
            self.b.worker.tick()
        self.assertEqual(self.status(self.b).state, "ready")
        imported = self.b.engine.worlds[KEY]
        self.assertEqual((imported.directory / "TheIsland.ark").read_bytes(),
                         (world.directory / "TheIsland.ark").read_bytes())
        self.assertEqual([(item.seq, item.reason) for item in world_saves.snapshots(imported)], [(1, "handoff")])

    def test_settings_and_the_password_travel_with_the_world(self):
        from sharever_connect.world_access import Access
        self.host_world(self.a)
        self.a.engine.access.set(KEY, Access("Raptor-42", 8, pve=True, gamma=True, damage=False, password_set_at=7.0))
        self.heartbeat(self.a, "source")
        self.heartbeat(self.b, "target", source=self.source_snapshot())
        self.assertEqual(self.status(self.b).state, "ready")
        self.assertEqual(self.b.engine.access.get(KEY), Access("Raptor-42", 8, True, True, False, password_set_at=7.0))

    def test_a_package_without_the_password_waits_for_it(self):
        # What a host on Connect 0.4.5 or older sends: settings, and only *whether* there is a password.
        from sharever_connect.preparation_io import PrepareError
        from sharever_connect.world_access import NEEDS_PASSWORD, Access
        self.host_world(self.a)
        self.a.engine.access.set(KEY, Access("Raptor-42", 8, pve=True, gamma=True, damage=False))
        self.a.engine.travelling_secret = lambda key: None
        self.heartbeat(self.a, "source")
        data = self.files[WORLD_ID][0]
        self.assertNotIn(b"Raptor-42", data)
        self.heartbeat(self.b, "target", source=self.source_snapshot())
        self.assertEqual(self.status(self.b).state, "ready")
        arrived = self.b.engine.access.get(KEY)
        self.assertEqual(arrived, Access("", 8, True, True, False, needs_password=True))
        world = self.b.engine.worlds[KEY]
        from unittest.mock import patch

        from sharever_connect import ark_hosting
        untouched = AssertionError("no port or firewall rule before the password is set")
        with (patch.object(ark_hosting, "take_ports", side_effect=untouched),
              patch.object(ark_hosting.firewall, "ensure_rules", side_effect=untouched),
              self.assertRaises(PrepareError) as refused):   # never starts open to everyone
            self.b.engine._launch(world, self.b.install / "server" / "ShooterGame.exe")
        self.assertEqual(str(refused.exception), NEEDS_PASSWORD)

    def test_corrupted_package_is_refused(self):
        self.host_world(self.a)
        self.heartbeat(self.a, "source")
        self.b.transport.corrupt = True  # bytes changed on the way: hash differs from the source's report
        self.heartbeat(self.b, "target", source=self.source_snapshot())
        status = self.status(self.b)
        self.assertEqual((status.state, status.retrying), ("failed", True))
        self.assertIn("didn’t arrive intact", status.error)
        self.assertNotIn(KEY, self.b.engine.worlds)
        self.assertEqual(list((self.root / "b" / "state" / "handover" / "in").iterdir()), [])

    def test_damaged_package_with_matching_hash_fails_without_importing(self):
        self.host_world(self.a)
        self.heartbeat(self.a, "source")
        data, _, _ = self.files[WORLD_ID]
        damaged = damage(data)
        import hashlib
        self.files[WORLD_ID] = (damaged, hashlib.sha256(damaged).hexdigest(), len(damaged))
        source = self.source_snapshot() | {"sha256": self.files[WORLD_ID][1], "sizeBytes": len(damaged)}
        self.heartbeat(self.b, "target", source=source)
        status = self.status(self.b)
        self.assertEqual((status.state, status.retrying), ("failed", False))
        self.assertIn("damaged", status.error)
        self.assertNotIn(KEY, self.b.engine.worlds)
        self.assertEqual(self.b.device.reports, [])

    def test_a_pc_that_had_the_world_before_takes_the_current_hosts_save(self):
        self.host_world(self.a)
        self.heartbeat(self.a, "source")
        # B had this world before, with the same snapshot numbers (they count per PC): A→B→A.
        mine = self.host_world(self.b, content=b"b-own")
        self.b.engine.worlds[KEY] = mine.__class__(**{**mine.__dict__, "managed_epoch": None})
        self.heartbeat(self.b, "target", source=self.source_snapshot())
        self.assertNotEqual(self.status(self.b).state, "failed")
        self.assertNotEqual((mine.directory / "TheIsland.ark").read_bytes(), b"b-own" * 1000)
        items = world_saves.snapshots(mine)
        self.assertIn(items[0].reason, ("pre-stop", "pre-import"))                 # B's own save stays
        self.assertEqual(items[-1].reason, "handoff")
        self.assertEqual(len({item.seq for item in items}), len(items))             # no number used twice

    @staticmethod
    def after_a_restart(pc):
        engine = ArkHosting(pc.engine.path, lambda evidence: None)
        engine.restore()
        return engine

    def arriving(self, epoch=2):
        """The world's newest save, packed by the other PC."""
        world = self.host_world(self.a, epoch=epoch, content=b"map-2")
        return world_handoff.export_package(world, world_saves.take(world, "autosave")[0], self.root / f"out{epoch}",
                                            world_id=WORLD_ID, host_epoch=epoch)

    def test_a_world_whose_server_folder_is_gone_comes_in_as_new(self):
        """26 Dec, a friend's start: the PC had hosted the world, its folder was gone since, and every start stopped at
        code S05 with 180 GB free."""
        package = self.arriving()
        today = self.root / "b" / "today"
        (today / "server").mkdir(parents=True)
        for case in ("whole folder", "its files", "listed only", "older epoch"):
            with self.subTest(case):
                before = self.host_world(self.b, epoch=1)
                install = self.b.install
                if case == "its files":
                    shutil.rmtree(before.directory)
                    shutil.rmtree(before.server.parent / "worlds" / KEY)
                    self.assertTrue(install.is_dir())
                else:
                    shutil.rmtree(install)
                if case != "older epoch":
                    self.b.engine.worlds[KEY] = replace(before, managed_epoch=None,
                                                        has_verified_save=case != "listed only")
                self.assertIsNone(self.b.engine.web_world_folder(WORLD_ID))
                self.assertFalse(self.b.engine.keeps_save_of(WORLD_ID, [str(today)]), "its save has to come in first")
                world = self.b.engine.import_handover(today, package, latest=case != "older epoch")
                self.assertTrue(self.b.engine.keeps_save_of(WORLD_ID, [str(today)]))
                self.assertEqual((Path(world.install), world.managed_epoch, world.has_verified_save), (today, None, True))
                self.assertEqual((world.directory / "TheIsland.ark").read_bytes(), b"map-2" * 1000)
                self.assertEqual(self.after_a_restart(self.b).worlds[KEY], world)
                for folder in (world.directory, today / "worlds" / KEY):
                    shutil.rmtree(folder)
                (install / "server").mkdir(parents=True, exist_ok=True)

    def test_a_world_on_a_drive_that_is_away(self):
        package = self.arriving()
        today = self.root / "b" / "today"
        (today / "server").mkdir(parents=True)
        before = self.host_world(self.b, epoch=2)
        with patch.object(ArkHosting, "_drive_here", return_value=False):
            with self.assertRaisesRegex(HandoffError, "drive that isn’t connected"):   # this PC ran it last
                self.b.engine.import_handover(today, package, latest=True)
            with self.assertRaisesRegex(PrepareError, "drive that isn’t connected"):
                self.b.engine.delete_world(KEY)
            self.assertEqual(self.b.engine.worlds[KEY], before)
            self.assertEqual(self.b.engine.web_world_folder(WORLD_ID), self.b.install)
            self.assertTrue(self.b.engine.keeps_save_of(WORLD_ID, [str(today)]))
            self.b.engine.worlds[KEY] = replace(before, managed_epoch=1)               # another PC ran it since
            world = self.b.engine.import_handover(today, package, latest=True)
        self.assertEqual(Path(world.install), today)
        self.assertEqual((before.directory / "TheIsland.ark").read_bytes(), b"map-1" * 1000, "left alone")

    def test_a_world_whose_server_folder_is_gone_can_be_removed(self):
        self.host_world(self.b)
        shutil.rmtree(self.b.install)
        self.b.engine.keep_before_delete(KEY)
        self.assertIs(self.b.engine.delete_world(KEY), False)
        self.assertNotIn(KEY, self.after_a_restart(self.b).worlds)
        self.assertFalse(self.b.install.exists(), "no folder is made for it")

    def test_superseded_world_is_never_packed_or_replicated(self):
        self.host_world(self.a)
        self.heartbeat(self.a, "source", superseded=(1,))
        self.assertEqual((self.a.device.reports, self.files), ([], {}))
        self.assertEqual(self.status(self.a).state, "superseded")
        # B was superseded at epoch 2 already: an epoch-1 handover is stale there.
        self.files[WORLD_ID] = (b"x", "0" * 64, 1)
        self.heartbeat(self.b, "target", superseded=(2,),
                       source={"snapshotId": str(uuid.uuid4()), "sha256": "0" * 64, "sizeBytes": 1})
        self.assertEqual((self.b.transport.fetches, self.b.device.reports), ([], []))

    def test_lower_epoch_than_seen_is_ignored(self):
        self.host_world(self.a, epoch=3)
        self.a.journal._store_fence(self.a.device.command_identity, WORLD_ID, 3, 0, 0)
        self.a.journal.database.commit()
        self.heartbeat(self.a, "source", epoch=2)
        self.assertEqual((self.a.device.reports, self.files), ([], {}))

    def test_report_rejection_fails_and_transient_errors_retry(self):
        self.host_world(self.a)
        self.a.device.answer = Reply(0)  # connection lost
        self.heartbeat(self.a, "source")
        status = self.status(self.a)
        self.assertEqual((status.state, status.retrying), ("failed", True))
        self.assertEqual(self.files, {})  # never offered before Sharever has the report
        self.a.device.answer = Reply(409, error="conflict")
        self.clock[0] += 11
        self.a.worker.tick()
        status = self.status(self.a)
        self.assertEqual((status.state, status.retrying), ("failed", False))
        self.assertEqual(self.files, {})

    def test_restart_resumes_without_repeating_steps(self):
        self.host_world(self.a)
        self.a.device.answer = Reply(0)
        self.heartbeat(self.a, "source")
        row = self.a.journal.handover(self.a.device.command_identity, HANDOVER)
        self.assertEqual(row["stage"], "packed")
        package = Path(row["package"])
        # A new Connect run: a fresh worker on the same journal continues with the report.
        self.a.worker = HandoverWorker(self.a.journal, self.a.device, self.a.engine, self.a.transport,
                                       self.root / "a" / "state" / "handover", lambda: self.a.install,
                                       self.a.worker.submit, self.a.worker.spawn,
                                       on_change=self.a.statuses.append, now=lambda: self.clock[0])
        self.a.device.answer = None
        self.heartbeat(self.a, "source")
        self.assertEqual([report["sha256"] for report in self.a.device.reports][-1], row["sha256"])
        self.assertTrue(package.is_file())
        self.assertEqual(self.a.journal.handover(self.a.device.command_identity, HANDOVER)["stage"], "offered")

    def test_an_offer_lost_with_its_netd_is_made_again_after_a_restart(self):
        # 0.4.8: Sharever Network closes with Connect and forgets its offers. A handover already "offered"
        # stayed "Sending…" for good after a restart: the other PC could never fetch it.
        self.host_world(self.a)
        self.heartbeat(self.a, "source")
        self.assertEqual(self.a.journal.handover(self.a.device.command_identity, HANDOVER)["stage"], "offered")
        self.files.clear()                       # netd closed with Connect: no offer any more
        self.a.worker = HandoverWorker(self.a.journal, self.a.device, self.a.engine, self.a.transport,
                                       self.root / "a" / "state" / "handover", lambda: self.a.install,
                                       self.a.worker.submit, self.a.worker.spawn,
                                       on_change=self.a.statuses.append, now=lambda: self.clock[0])
        self.heartbeat(self.a, "source")
        self.heartbeat(self.a, "source")
        self.assertIn(WORLD_ID, self.files)      # offered again
        self.assertEqual(self.a.journal.handover(self.a.device.command_identity, HANDOVER)["stage"], "offered")

    def test_a_download_still_arriving_is_waited_for(self):
        from sharever_connect.handover import TransferError, wait_for_file
        path = self.root / "arriving.zip"
        clock, steps = [0.0], []
        transport = SimpleNamespace(status=lambda: {"transfers": [{"worldId": WORLD_ID, "direction": "receive",
                                                                     "sha256": "a" * 64, "bytes": len(steps),
                                                                     "size": 10}]},
                                    cancel_transfer=lambda sha: steps.append("cancelled"))

        def sleep(seconds):
            clock[0] += seconds
            steps.append("tick")
            if len(steps) == 3:
                path.write_bytes(b"x" * 10)      # netd finished writing it
        self.assertEqual(wait_for_file(transport, WORLD_ID, path, "a" * 64, 10, now=lambda: clock[0], sleep=sleep),
                         path)
        path.unlink()
        steps.clear()
        stuck = SimpleNamespace(status=lambda: {"transfers": []}, cancel_transfer=lambda sha: steps.append("cancel"))
        with self.assertRaises(TransferError):
            wait_for_file(stuck, WORLD_ID, path, "a" * 64, 10, now=lambda: clock[0],
                          sleep=lambda s: clock.__setitem__(0, clock[0] + 30))
        self.assertEqual(steps, ["cancel"])      # the download slot is given back

    def test_a_closed_handover_stops_its_download(self):
        cancelled = []
        self.b.transport.cancel_transfer = cancelled.append
        row = {"id": HANDOVER, "package": None}
        self.b.worker.identity = self.b.device.command_identity
        self.b.worker.fetching[HANDOVER] = "b" * 64
        self.b.worker._close(row)
        self.assertEqual(cancelled, ["b" * 64])

    def test_retry_after_a_rejected_report(self):
        self.host_world(self.a)
        self.a.device.answer = Reply(409, error="conflict")
        self.heartbeat(self.a, "source")
        self.assertEqual((self.status(self.a).state, self.status(self.a).retrying), ("failed", False))
        self.a.device.answer = None
        self.assertTrue(self.a.worker.retry())  # the UI's "Try again" (HostingJobs.retry_handoff)
        self.assertEqual(self.status(self.a).state, "sending")
        self.assertEqual(len(self.a.device.reports), 2)

    def test_safe_to_shut_down_once_the_target_confirmed_the_file(self):
        self.host_world(self.a)
        self.heartbeat(self.a, "source")
        self.assertFalse(self.a.worker.safe_to_shutdown())
        offered = {"sha256": self.a.transport.files[WORLD_ID][1], "worldId": WORLD_ID, "direction": "send", "size": 10, "bytes": 10,
                   "state": "offered"}  # Sharever Network 0.4: an offer nobody has downloaded yet
        self.a.transport.transfers = [offered]
        self.a.worker.tick()
        self.assertEqual(self.status(self.a).state, "sending")
        self.assertIsNone(self.status(self.a).progress)
        self.a.transport.transfers = [dict(offered, timesServed=1, peer="Bea")]
        self.a.worker.tick()
        self.assertEqual(self.status(self.a).state, "delivered")
        self.assertIn("safe to turn off", self.status(self.a).message)
        self.assertTrue(self.a.worker.safe_to_shutdown())

    def test_target_uses_a_matching_crew_copy_instead_of_downloading(self):
        from sharever_connect.replication import ReplicaStore

        self.host_world(self.a)
        self.heartbeat(self.a, "source")
        data, digest, size = self.files[WORLD_ID]
        store = ReplicaStore(self.root / "b" / "replicas")
        incoming = self.root / "incoming.sharever-world"
        incoming.write_bytes(data)
        store.accept(WORLD_ID, incoming, digest, size)
        self.b.worker.replicas = store
        self.b.transport.fail = True  # the network is down: the crew copy is enough
        self.heartbeat(self.b, "target", source=self.source_snapshot())
        self.assertEqual(self.status(self.b).state, "ready")
        self.assertEqual(self.b.transport.fetches, [])


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class ReplicationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.clock = [1000.0]
        install = self.root / "hosting"
        (install / "server").mkdir(parents=True)
        self.engine = ArkHosting(self.root / "state" / "ark-local-worlds.json", lambda evidence: None)
        self.world = World(KEY, "TheIsland", "Crew Island", str(install), has_verified_save=True, studio=True,
                           managed_epoch=2, session_name="Crew Island")
        write_saves(self.world)
        self.engine.worlds[KEY] = self.world
        self.engine.run = SimpleNamespace(world=KEY, studio_scope=None)
        self.transport = MemoryTransport()
        self.states = []

        def spawn(work, done):
            try:
                result, error = work(), None
            except Exception as failure:
                result, error = None, failure
            done(result, error)

        from sharever_connect.replication import ReplicaSender
        self.sender = ReplicaSender(self.engine, self.transport, self.root / "out", spawn,
                                    now=lambda: self.clock[0], clock=lambda: 5555.0, on_change=self.states.append)
        self.sender.recovered = True   # nothing on disk yet; the restart tests below turn this back on
        from sharever_connect.ark_hosting import Phase
        self.evidence = SimpleNamespace(process_running=True, phase=Phase.PLAYING)

    def snapshot(self, content, reason):
        (self.world.directory / "TheIsland.ark").write_bytes(content * 1000)
        return world_saves.take(self.world, reason)[0]

    def test_nothing_goes_out_while_it_runs(self):
        """final8: no background copies during play; the save goes out at Save and stop, on request or by hand."""
        self.snapshot(b"one", "automatic")
        self.sender.tick(self.evidence)
        self.snapshot(b"two", "automatic")
        self.clock[0] += 600
        self.sender.tick(self.evidence)
        self.assertEqual(self.transport.offers, [])
        self.assertEqual(self.transport.sessions, [])
        self.assertFalse((self.root / "out" / WORLD_ID).exists())   # nothing packed either

    def test_the_final_save_goes_out_after_the_world_stopped(self):
        from sharever_connect.ark_hosting import Phase
        self.snapshot(b"one", "automatic")
        self.sender.tick(self.evidence)
        self.engine.run = None                            # Save and stop: the run ends before the last copy is kept
        self.sender.tick(SimpleNamespace(process_running=False, phase=Phase.STOPPING))
        self.assertEqual(self.sender.last_world, KEY)     # not given up before STOPPED
        self.snapshot(b"last", "pre-stop")
        stopped = SimpleNamespace(process_running=False, phase=Phase.STOPPED)
        self.sender.tick(stopped)
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "sending")
        self.sender.seed_tick()                           # from a guest session of the world: its host session ended
        self.assertEqual(self.transport.sessions, [("open", WORLD_ID)])
        self.assertEqual(len(self.transport.offers), 1)   # the one send at Save and stop, to every crew PC
        self.assertIsNone(self.transport.shared["to"][WORLD_ID])
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "sent")
        self.assertEqual(world_handoff.read_package(self.transport.offers[-1][1]).seq, 2)
        self.sender.tick(stopped)
        self.assertIsNone(self.sender.last_world)
        self.snapshot(b"later", "manual")                 # a backup taken while stopped isn't a play save
        self.sender.tick(stopped)
        self.sender.seed_tick()
        self.assertEqual(len(self.transport.offers), 1)

    def test_only_web_worlds_this_pc_still_hosts(self):
        from dataclasses import replace
        self.snapshot(b"one", "manual")
        self.engine.worlds[KEY] = replace(self.world, studio=False, managed_epoch=None)
        self.sender.tick(self.evidence)
        self.assertEqual(self.transport.offers, [])       # a world made on this PC has no crew
        self.engine.worlds[KEY] = self.world
        self.engine.mark_superseded({WORLD_ID: 2})
        self.sender.tick(self.evidence)
        self.assertEqual(self.transport.offers, [])       # another PC hosts it now
        self.sender.paused = False

    def test_without_sharever_network_the_latest_save_is_still_known(self):
        from sharever_connect.ark_hosting import Phase
        self.sender.transport = None
        self.snapshot(b"one", "manual")
        self.sender.tick(self.evidence)
        self.engine.run = None
        self.sender.tick(SimpleNamespace(process_running=False, phase=Phase.STOPPED))
        self.assertEqual(self.sender.latest_save(WORLD_ID, 2)["hostEpoch"], 2)
        self.assertEqual(self.sender.seeds, {})

    def test_a_failed_send_at_stop_says_so_once_and_is_never_retried_on_a_timer(self):
        from sharever_connect.ark_hosting import Phase
        from sharever_connect.replication import NOT_SENT
        self.snapshot(b"one", "automatic")
        self.sender.tick(self.evidence)
        self.engine.run = None
        self.snapshot(b"last", "pre-stop")
        self.sender.tick(SimpleNamespace(process_running=False, phase=Phase.STOPPED))
        self.transport.fail = True
        self.sender.seed_tick()
        self.assertEqual(self.sender.copy_state(WORLD_ID), ("held", ""))   # calm: no T10 (F1, 0.4.9)
        self.assertNotIn("T10", NOT_SENT)
        self.transport.fail = False
        for _ in range(3):
            self.clock[0] += 30
            self.sender.seed_tick()
        self.assertEqual(self.transport.offers, [])        # no send on a timer
        self.clock[0] += 30
        self.sender.seed_tick()                            # only a quiet rejoin, offered to nobody
        self.assertEqual(self.transport.shared["to"][WORLD_ID], [])
        self.assertEqual(self.sender.send_to(WORLD_ID, ()), "")   # Try again sends it, to everyone
        self.sender.seed_tick()
        self.assertIsNone(self.transport.shared["to"][WORLD_ID])

    def restarted(self):
        """A new sender over the same folder, as after Connect (or Windows) restarted."""
        from sharever_connect.replication import ReplicaSender
        return ReplicaSender(self.engine, self.transport, self.root / "out", self.sender.spawn,
                             now=lambda: self.clock[0], clock=lambda: 5555.0)

    def test_after_a_restart_the_latest_save_is_reported_again_and_not_sent_twice(self):
        from sharever_connect.ark_hosting import Phase
        self.snapshot(b"one", "automatic")
        self.sender.tick(self.evidence)
        self.engine.run = None
        stopped = SimpleNamespace(process_running=False, phase=Phase.STOPPED)
        self.sender.tick(stopped)
        self.sender.seed_tick()
        before = self.sender.latest_save(WORLD_ID, 2)
        again = self.restarted()
        self.assertIsNone(again.latest_save(WORLD_ID, 2))
        again.tick(stopped)                               # reads the package on disk back first
        self.assertEqual(again.latest_save(WORLD_ID, 2), before)
        again.tick(stopped)
        again.seed_tick()
        self.assertEqual(len(self.transport.offers), 2)   # the same package, now held: offered to nobody
        self.assertEqual(self.transport.shared["to"][WORLD_ID], [])

    def test_a_stopped_world_whose_last_save_never_went_out_sends_it_without_starting(self):
        # 0.3.8 never finished a crew copy, so sharever.app had no latest save and nobody could Start here.
        from sharever_connect.ark_hosting import Phase
        self.snapshot(b"one", "automatic")
        self.snapshot(b"last", "pre-stop")
        self.engine.run = None
        again = self.restarted()
        stopped = SimpleNamespace(process_running=False, phase=Phase.STOPPED)
        again.tick(stopped)                               # recover: nothing on disk
        again.tick(stopped)
        again.seed_tick()
        self.assertEqual(len(self.transport.offers), 1)
        self.assertEqual(world_handoff.read_package(self.transport.offers[-1][1]).seq, 2)
        self.assertEqual(again.latest_save(WORLD_ID, 2)["hostEpoch"], 2)
        again.tick(stopped)
        again.tick(stopped)
        self.assertEqual(len(self.transport.offers), 1)   # once
        self.assertIsNone(again.last_world)

    def test_a_world_another_pc_took_over_is_not_sent_after_a_restart(self):
        from sharever_connect.ark_hosting import Phase
        self.snapshot(b"one", "automatic")
        self.engine.run = None
        self.engine.mark_superseded({WORLD_ID: 2})
        again = self.restarted()
        stopped = SimpleNamespace(process_running=False, phase=Phase.STOPPED)
        for _ in range(3):
            again.tick(stopped)
        self.assertEqual(self.transport.offers, [])
        self.assertIsNone(again.last_world)

    def test_store_keeps_the_newest_verified_copy_only(self):
        from sharever_connect.replication import ReplicaStore

        store = ReplicaStore(self.root / "replicas")
        first = world_handoff.export_package(self.world, self.snapshot(b"one", "manual"), self.root / "a",
                                             world_id=WORLD_ID, host_epoch=2)
        second = world_handoff.export_package(self.world, self.snapshot(b"two", "manual"), self.root / "b",
                                              world_id=WORLD_ID, host_epoch=2)
        store.accept(WORLD_ID, second.path, second.sha256, second.size)
        self.assertEqual(store.newest(WORLD_ID)["seq"], second.seq)
        with self.assertRaises(StaleHandoff):
            store.accept(WORLD_ID, first.path, first.sha256, first.size)
        self.assertFalse(first.path.exists())  # an older copy is not kept
        self.assertEqual(store.matching(WORLD_ID, second.sha256, second.size).name.endswith(".sharever-world"), True)
        self.assertIsNone(store.matching(WORLD_ID, first.sha256, first.size))
        broken = self.root / "broken.sharever-world"
        broken.write_bytes(b"not a zip")
        with self.assertRaises(HandoffError):
            store.accept(WORLD_ID, broken)
        self.assertFalse(broken.exists())
        self.assertEqual(len([item for item in (self.root / "replicas" / WORLD_ID).iterdir()
                              if item.suffix == ".sharever-world"]), 1)

    def test_store_keeps_three_copies_and_reports_the_newest(self):
        from sharever_connect.replication import ReplicaStore

        store = ReplicaStore(self.root / "replicas")
        packages = []
        for n in range(4):
            package = world_handoff.export_package(self.world, self.snapshot(bytes([65 + n]) * 3, "manual"),
                                                   self.root / f"p{n}", world_id=WORLD_ID, host_epoch=2)
            packages.append((package.sha256, package.size, package.created_at))
            store.accept(WORLD_ID, package.path, package.sha256, package.size)
        files = [item for item in (self.root / "replicas" / WORLD_ID).iterdir() if item.suffix == ".sharever-world"]
        self.assertEqual(len(files), 3)
        self.assertIsNone(store.matching(WORLD_ID, *packages[0][:2]))      # the oldest went
        self.assertIsNotNone(store.matching(WORLD_ID, *packages[1][:2]))   # an older kept copy still matches
        self.assertEqual(store.worlds(), (WORLD_ID,))
        self.assertEqual(store.fingerprints(), {WORLD_ID: {"sha256": packages[3][0], "sizeBytes": packages[3][1],
                                                           "hostEpoch": 2, "savedAt": packages[3][2]}})

    def test_store_reads_a_copy_kept_by_an_earlier_0_3_8_build(self):
        import json
        from sharever_connect.replication import ReplicaStore

        package = world_handoff.export_package(self.world, self.snapshot(b"one", "manual"), self.root / "a",
                                               world_id=WORLD_ID, host_epoch=2)
        folder = self.root / "replicas" / WORLD_ID
        folder.mkdir(parents=True)
        shutil.move(str(package.path), folder / "old.sharever-world")
        (folder / "replica.json").write_text(json.dumps({
            "version": 1, "worldId": WORLD_ID, "seq": package.seq, "hostEpoch": 2, "sha256": package.sha256,
            "size": package.size, "file": "old.sharever-world"}), encoding="utf-8")
        store = ReplicaStore(self.root / "replicas")
        self.assertEqual(store.newest(WORLD_ID)["sha256"], package.sha256)
        self.assertEqual(store.fingerprints(), {})                # no save time: not reported until the next copy
        (folder / "replica.json").write_text('{"version": 2, "copies": [{"file": "../x", "seq": 1}]}', encoding="utf-8")
        self.assertIsNone(store.newest(WORLD_ID))


def damage(data):
    """A package whose map bytes changed but whose archive still opens."""
    import io
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for item in source.infolist():
            content = source.read(item)
            if item.filename.endswith(".ark"):
                content = b"X" + content[1:]
            target.writestr(item.filename, content)
    return out.getvalue()


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class PackageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "hosting"), session_name="Crew Island",
                           allow_steam_family_sharing=True)
        write_saves(self.world)
        self.snapshot, _ = world_saves.take(self.world, "pre-stop")

    def export(self):
        return world_handoff.export_package(self.world, self.snapshot, self.root / "out", world_id=WORLD_ID,
                                            host_epoch=4)

    def test_package_holds_saves_and_metadata(self):
        package = self.export()
        self.assertEqual(package.sha256, world_handoff.file_digest(package.path)[0])
        self.assertEqual((package.world_id, package.host_epoch, package.seq, package.map, package.session_name,
                          package.allow_shared_connections), (WORLD_ID, 4, self.snapshot.seq, "TheIsland",
                                                              "Crew Island", True))
        with zipfile.ZipFile(package.path) as archive:
            self.assertEqual(sorted(archive.namelist()),
                             ["handoff.json", "saves/12345.arkprofile", "saves/TheIsland.ark"])
            self.assertEqual(json.loads(archive.read("handoff.json"))["format"], "sharever-world")

    def test_tampering_is_detected(self):
        package = self.export()
        data = package.path.read_bytes()
        cases = {"hash": lambda: world_handoff.read_package(package.path, sha256="0" * 64),
                 "size": lambda: world_handoff.read_package(package.path, size=package.size + 1)}
        for name, check in cases.items():
            with self.subTest(name):
                with self.assertRaises(HandoffError):
                    check()
        changed = self.root / "changed.sharever-world"
        changed.write_bytes(damage(data))
        with self.assertRaises(HandoffError):
            world_handoff.read_package(changed)
        extra = self.root / "extra.sharever-world"
        shutil.copy(package.path, extra)
        with zipfile.ZipFile(extra, "a") as archive:
            archive.writestr("saves/../evil.dll", b"x")
        with self.assertRaises(HandoffError):
            world_handoff.read_package(extra)
        truncated = self.root / "truncated.sharever-world"
        truncated.write_bytes(data[: len(data) // 2])
        with self.assertRaises(HandoffError):
            world_handoff.read_package(truncated)

    def test_import_keeps_current_files_and_refuses_older(self):
        for content in (b"map-2", b"map-3"):
            (self.world.directory / "TheIsland.ark").write_bytes(content * 1000)
            self.snapshot, _ = world_saves.take(self.world, "manual")
        package = self.export()
        self.assertEqual(package.seq, 3)
        copy = World("b" * 32, "TheIsland", "Copy", str(self.root / "hosting"))
        write_saves(copy, b"other")
        world_handoff.install_package(copy, package)
        items = world_saves.snapshots(copy)
        self.assertEqual([(item.seq, item.reason) for item in items], [(1, "pre-import"), (3, "handoff")])
        self.assertEqual(world_saves.verify(items[0]), None)
        self.assertEqual((copy.directory / "TheIsland.ark").read_bytes(), b"map-3" * 1000)
        self.assertEqual(json.loads((Path(copy.install) / "worlds" / copy.key / "history.jsonl")
                                    .read_text().splitlines()[-1])["event"], "import")
        (copy.directory / "TheIsland.ark").write_bytes(b"played" * 1000)
        self.assertEqual(world_saves.take(copy, "manual")[0].seq, 4)  # seqs go on from the import
        with self.assertRaises(StaleHandoff):
            world_handoff.install_package(copy, package)  # the same seq again: no fork

    def test_a_save_named_latest_never_replaces_a_newer_one_already_here(self):
        """Handover safety (20 Dec): latest=True used to take any package, even one older (by host epoch)
        than a save this PC had already taken in: a throwback. The newer one stays; the same one is fine."""
        older = self.export()                                    # epoch 4
        (self.world.directory / "TheIsland.ark").write_bytes(b"later" * 1000)
        self.snapshot, _ = world_saves.take(self.world, "manual")
        newer = world_handoff.export_package(self.world, self.snapshot, self.root / "out2", world_id=WORLD_ID,
                                             host_epoch=5)
        copy = World("b" * 32, "TheIsland", "Copy", str(self.root / "hosting"))
        write_saves(copy, b"other")
        world_handoff.install_package(copy, newer, latest=True)
        with self.assertRaises(StaleHandoff):
            world_handoff.install_package(copy, older, latest=True)
        self.assertEqual((copy.directory / "TheIsland.ark").read_bytes(), b"later" * 1000)
        world_handoff.install_package(copy, newer, latest=True)   # the same save again: nothing to refuse

    def test_an_interrupted_import_resumes_without_losing_either_copy(self):
        from unittest.mock import patch
        for content in (b"map-2", b"map-3"):
            (self.world.directory / "TheIsland.ark").write_bytes(content * 1000)
            self.snapshot, _ = world_saves.take(self.world, "manual")
        package = self.export()
        copy = World("b" * 32, "TheIsland", "Copy", str(self.root / "hosting"))
        write_saves(copy, b"other")
        with patch.object(world_saves, "restore", side_effect=OSError("closed")), self.assertRaises(OSError):
            world_handoff.install_package(copy, package)       # received, but not put in place
        self.assertEqual((copy.directory / "TheIsland.ark").read_bytes(), b"other" * 1000)
        world_handoff.install_package(copy, package)           # the retry finishes it
        self.assertEqual((copy.directory / "TheIsland.ark").read_bytes(), b"map-3" * 1000)
        self.assertEqual([(item.seq, item.reason) for item in world_saves.snapshots(copy)],
                         [(1, "pre-import"), (3, "handoff")])  # the PC's own copy is still kept
        world_handoff.install_package(copy, package)           # done already: changes nothing
        self.assertEqual(len(world_saves.snapshots(copy)), 2)
        (copy.directory / "TheIsland.ark").write_bytes(b"newer" * 1000)
        with self.assertRaises(StaleHandoff):                  # played on since: never put back
            world_handoff.install_package(copy, package)
        self.assertEqual((copy.directory / "TheIsland.ark").read_bytes(), b"newer" * 1000)

    def test_a_first_import_that_stops_anywhere_can_be_done_again(self):
        """A drill on Windows (26 Dec): stopped between the players' files and the map, every later try was refused with
        "The world hasn't been saved yet"."""
        from unittest.mock import patch
        for name in ("111.arkprofile", "222.arktribe", "Zed.arkprofile"):
            (self.world.directory / name).write_bytes(name.encode() * 50)
        self.snapshot, _ = world_saves.take(self.world, "manual")
        package = self.export()
        files = {path.name: path.read_bytes() for path in self.world.directory.iterdir() if path.suffix != ".json"}
        real, stops, at, partial = os.replace, True, 0, 0
        while stops:
            at += 1
            copy = World("b" * 32, "TheIsland", "Copy", str(self.root / f"hosting-{at}"))
            own_world_directory(copy, allow_create=True)
            count = [0]

            def replace(source, target, count=count, at=at):
                count[0] += 1
                if count[0] == at:
                    raise OSError("stopped here")
                return real(source, target)

            with patch.object(os, "replace", replace):
                try:
                    world_handoff.install_package(copy, package)
                    stops = False
                except OSError:
                    pass
            there = {path.name for path in copy.directory.iterdir() if path.name in files}
            partial += bool(there) and "TheIsland.ark" not in there
            with self.subTest(stopped_at=at):
                world_handoff.install_package(copy, package)
                self.assertEqual({path.name: path.read_bytes() for path in copy.directory.iterdir()
                                  if path.suffix != ".json"}, files)
        self.assertGreaterEqual(partial, 2, "it did stop between the players' files and the map")

    def test_files_that_are_not_the_received_ones_are_never_replaced_without_a_copy(self):
        package = self.export()
        copy = World("b" * 32, "TheIsland", "Copy", str(self.root / "hosting"))
        write_saves(copy, b"other")
        world_handoff.install_package(copy, package)
        (copy.directory / "TheIsland.ark").unlink()
        (copy.directory / "999.arkprofile").write_bytes(b"someone new")
        with self.assertRaises(PrepareError):
            world_handoff.install_package(copy, package, latest=True)
        self.assertEqual((copy.directory / "999.arkprofile").read_bytes(), b"someone new")

    def test_snapshot_report_contract(self):
        payload = {"contract": 2, "worldId": WORLD_ID, "hostEpoch": 4, "role": "replica",
                   "sha256": "a" * 64, "sizeBytes": 123, "sourceSnapshotId": str(uuid.uuid4())}
        encode_request("snapshots/report", payload)
        body = json.dumps({"snapshotId": str(uuid.uuid4())}).encode()
        headers = {"x-sharever-contract": "2", "cache-control": "no-store", "content-type": "application/json"}
        reply = decode_reply("snapshots/report", 200, headers, body, 0)
        self.assertEqual(reply.error, "")


class ThreadRunnerTests(unittest.TestCase):
    def test_results_and_errors_come_back_through_emit(self):
        # Regression: the worker thread called an undefined name, so no handover or crew copy ever finished.
        import threading
        from sharever_connect.handover import thread_runner
        got, finished = [], threading.Event()

        def emit(done, result, error):
            got.append((done, result, error))
            if len(got) == 2:
                finished.set()

        spawn = thread_runner(emit)
        spawn(lambda: 42, "ok")
        failure = RuntimeError("no")

        def broken():
            raise failure
        spawn(broken, "bad")
        self.assertTrue(finished.wait(5))
        self.assertCountEqual(got, [("ok", 42, None), ("bad", None, failure)])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class SendRoundTests(unittest.TestCase):
    """0.4.9 review: F5 (a failed send stopped serving Start), F6 (the window closed during a resumed
    download), F7 (a visit gave T11). ReplicationTests' setup."""

    setUp = ReplicationTests.setUp
    snapshot = ReplicationTests.snapshot

    def stopped(self):
        from sharever_connect.ark_hosting import Phase
        self.snapshot(b"one", "automatic")
        self.sender.tick(self.evidence)
        self.engine.run = None
        self.snapshot(b"last", "pre-stop")
        self.sender.tick(SimpleNamespace(process_running=False, phase=Phase.STOPPED))
        return self.sender.seeds[WORLD_ID]

    def test_a_failed_send_still_answers_start(self):
        from sharever_connect.replication import HOLD_RETRY
        seed = self.stopped()
        self.sender.seed_tick()
        self.transport.fail = True
        self.sender.cancel_send(WORLD_ID)
        self.assertEqual(self.sender.send_to(WORLD_ID, ("laptop",)), "")
        self.sender.seed_tick()
        self.assertEqual(self.sender.copy_state(WORLD_ID)[0], "failed")
        self.transport.fail = False
        offers = len(self.transport.offers)
        self.sender.seed_tick()
        self.assertEqual(len(self.transport.offers), offers)     # nothing tried again on its own
        self.clock[0] += HOLD_RETRY + 1
        self.transport.shared["requests"].append({"sha256": self.sender.seeds[WORLD_ID].sha256,
                                                  "deviceId": "pc2", "worlds": [WORLD_ID]})
        self.sender.seed_tick()                                    # rejoins quietly
        self.sender.seed_tick()                                    # and offers it to the PC that asked
        now = self.sender.seeds[WORLD_ID]
        self.assertEqual((now.to, now.state), (("pc2",), "sent"))   # the PC that pressed Start gets it
        self.assertGreater(len(self.transport.offers), offers)
        del seed

    def test_a_paused_download_keeps_the_window_open(self):
        from sharever_connect.replication import PUSH_WINDOW, RESUME_GRACE
        seed = self.stopped()
        self.sender.seed_tick()
        self.assertEqual(seed.state, "sent")
        self.transport.transfers = [{"direction": "send", "sha256": seed.sha256, "state": "sending"}]
        self.clock[0] += PUSH_WINDOW + 1
        self.sender.seed_tick()
        self.transport.transfers = [{"direction": "send", "sha256": seed.sha256, "state": "waiting"}]
        self.clock[0] += RESUME_GRACE - 10
        self.sender.seed_tick()
        self.assertEqual(seed.mode, "push")                       # still served: the download resumes
        self.clock[0] += 20
        self.sender.seed_tick()
        self.assertEqual(seed.mode, "hold")                       # then only on request, calmly
        self.assertIn(self.sender.copy_state(WORLD_ID)[0], ("sending", "held"))

    def test_a_visit_that_began_meanwhile_says_t15(self):
        from sharever_connect.replication import NotReady
        self.stopped()
        self.sender.seed_tick()
        self.transport.wait_ready = lambda *a, **k: (_ for _ in ()).throw(NotReady())
        self.transport.visiting = lambda: True
        self.sender.cancel_send(WORLD_ID)
        self.assertEqual(self.sender.send_to(WORLD_ID, ("laptop",)), "")
        self.sender.seed_tick()
        state, text = self.sender.copy_state(WORLD_ID)
        self.assertEqual(state, "failed")
        self.assertIn("(code T15)", text)
