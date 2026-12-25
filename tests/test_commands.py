import json
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from zipfile import ZipFile

from sharever_connect.ark_hosting import ArkHosting, Phase, Ports, Run
from sharever_connect.ark_studio_config import CATALOG, Scope
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.command_execution import Outcome, parse_payload
from sharever_connect.command_journal import Claim, CommandJournal
from sharever_connect.command_worker import CommandWorker
from sharever_connect.device_protocol import CLAIM_RESPONSE_LIMIT, Reply, decode_reply, encode_request
from sharever_connect.preparation_io import PrepareError
from sharever_connect.world_backup import backup_world


WORLD = "313dd61d-1683-4022-a691-4919f2d121f2"
CLAIM = "shvc_" + "a" * 64
NOW = 1_800_000_000
HEADERS = {"x-sharever-contract": "2", "cache-control": "no-store", "content-type": "application/json"}
PREPARE = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 1, "branch": "public", "mods": []}


def iso(offset=0):
    return datetime.fromtimestamp(NOW + offset, timezone.utc).isoformat(timespec="microseconds")


def envelope(kind="world.prepare", *, command=None, idem="try-1", revision=3, epoch=1, expiry=90, payload=None):
    return {"claimToken": CLAIM, "command": {
        "commandId": command or str(uuid.uuid4()), "type": kind, "contract": 2, "issuedAt": iso(-10),
        "expiresAt": iso(expiry), "idempotencyKey": "phase06-test-key/" + idem, "worldId": WORLD, "worldRevision": revision,
        "hostEpoch": epoch, "payload": PREPARE | {"hostEpoch": epoch} if payload is None else payload,
    }}


class UnavailableProtection:
    def protect(self, data):
        return data[::-1]

    def unprotect(self, data):
        return data[::-1]


class Device:
    command_identity = "test-a"
    command_worker_enabled = True

    def __init__(self):
        self.requests = []
        self.reports = []

    def command_request(self, endpoint, payload, callback):
        encode_request(endpoint, payload)
        self.requests.append((endpoint, payload, callback))
        return lambda: None

    def report_world(self, payload, callback):
        self.reports.append(payload)
        return True


class Commands(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "commands.sqlite3"
        self.open_journal()
        self.device = Device()
        self.now = 25
        self.started = []
        self.warnings = []
        self.new_worker()

    def open_journal(self):
        self.journal = CommandJournal(self.path, protection=UnavailableProtection())
        self.addCleanup(self.journal.close)

    def new_worker(self):
        self.worker = CommandWorker(self.journal, self.device, self.dispatch, lambda: True,
                                    self.warnings.append, now=lambda: self.now)

    def dispatch(self, work):
        row = self.journal.row(work.device, work.claim.command_id)
        self.assertEqual(row["stage"], "executing")
        self.assertNotIn(CLAIM.encode(), row["token"])
        self.started.append(work)
        return True

    def heartbeat(self, pending=1, uncertain=(), superseded=()):
        self.worker.heartbeat({"serverTime": iso(self.now - 25), "pendingCommands": pending,
                               "uncertainCommands": uncertain, "supersededWorlds": superseded})

    def reply(self, name, body=None, error="", status=200, retry_after=0):
        endpoint, payload, callback = self.device.requests.pop(0)
        self.assertEqual(endpoint, "commands/" + name)
        callback(Reply(status, body, error, retry_after, NOW + self.now - 25))
        return payload

    def start_claim(self, data=None):
        self.heartbeat()
        self.reply("claim", data or envelope())
        self.worker.tick()
        self.reply("progress", {"expiresAt": iso(240), "leaseCapAt": iso(360)})
        return self.started[-1]

    def test_wire_1_mib_boundary_and_http_errors(self):
        raw = json.dumps(envelope()).encode()
        full = raw + b" " * (CLAIM_RESPONSE_LIMIT - len(raw))
        self.assertEqual(decode_reply("commands/claim", 200, HEADERS, full, NOW).error, "")
        self.assertEqual(decode_reply("commands/claim", 200, HEADERS, full + b" ", NOW).error, "protocol_error")
        self.assertEqual(decode_reply("commands/claim", 413, HEADERS, b'{"error":"invalid_request"}', NOW).status, 413)

    def test_exact_payloads(self):
        base = {key: PREPARE[key] for key in ("game", "mapId", "hostEpoch")}
        accepted = {
            "world.prepare": PREPARE,
            "world.applyConfig": base | {"settings": {}, "iniOverrides": "", "gameIniOverrides": "",
                                         "mods": [], "activeMods": [], "launch": {},
                                         "catalogVersion": CATALOG["catalogVersion"]},
            "world.start": PREPARE | {"launch": {}, "requires": {"preparedRevision": 3, "appliedRevision": 3}},
            "world.save": base, "world.stop": {"hostEpoch": 1, "saveFirst": True}, "world.backup": base,
        }
        for kind, data in accepted.items():
            with self.subTest(kind=kind):
                parse_payload(Claim.parse(envelope(kind, payload=data)))
                with self.assertRaises(PrepareError):
                    parse_payload(Claim.parse(envelope(kind, payload=data | {"hostEpoch": 2})))
                with self.assertRaises(PrepareError):
                    parse_payload(Claim.parse(envelope(kind, payload=data | {"command": "ignored"})))

    def test_a_world_name_rides_on_any_command_without_touching_its_payload(self):
        save = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 1}
        plain = Claim.parse(envelope("world.save", payload=save))
        self.assertIsNone(plain.world_name)
        named = Claim.parse(envelope("world.save", payload=save | {"worldName": "  My\u202e  Island\n "}))
        self.assertEqual((named.world_name, named.payload), ("My Island", save))
        self.assertEqual(parse_payload(named), parse_payload(plain))
        self.assertNotIn("Island", repr(named))
        for value, expected in (("x" * 80, "x" * 64), ("   ", None), ("\x00\x1b", None), (7, None), (None, None)):
            with self.subTest(value=value):
                claim = Claim.parse(envelope("world.stop", payload={"hostEpoch": 1, "saveFirst": True, "worldName": value}))
                self.assertEqual((claim.world_name, claim.payload), (expected, {"hostEpoch": 1, "saveFirst": True}))

    def test_published_catalog_one_rejects_before_dispatch(self):
        data = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 1, "catalogVersion": 1,
                "settings": {"HarvestAmountMultiplier": 8, "AllowSharedConnections": True},
                "iniOverrides": "", "gameIniOverrides": "", "mods": [], "activeMods": [],
                "launch": {"branch": "public", "flags": []}}
        self.heartbeat()
        self.reply("claim", envelope("world.applyConfig", payload=data))
        self.worker.tick()
        rejected = self.reply("result", {"ok": True, "late": False})
        self.assertEqual(rejected["state"], "rejected")
        self.assertIn("version of Connect doesn’t know", rejected["detail"])
        self.assertFalse(self.started)

    def test_engram_lines_the_host_cant_apply_are_named_plainly_to_the_owner(self):
        # build26 review: bad engram points per level refused the whole start as "Connect didn’t understand
        # that request". The world's owner reads what to fix instead; nothing is dispatched or written.
        mode = "[/script/shootergame.shootergamemode]\n"
        data = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 1,
                "catalogVersion": CATALOG["catalogVersion"], "settings": {}, "iniOverrides": "",
                "gameIniOverrides": mode + "OverridePlayerLevelEngramPoints=8\nOverridePlayerLevelEngramPoints=1000\n",
                "mods": [], "activeMods": [], "launch": {}}
        self.heartbeat()
        self.reply("claim", envelope("world.applyConfig", payload=data))
        self.worker.tick()
        rejected = self.reply("result", {"ok": True, "late": False})
        self.assertEqual(rejected["state"], "rejected")
        self.assertEqual(rejected["detail"], "Engram points per level: use up to 200 lines of whole numbers from "
                                             "0 to 999 in Game.ini.")
        self.assertFalse(self.started)

    def test_delayed_and_unknown_commands_have_no_side_effects(self):
        for index, data in enumerate((envelope(expiry=0), envelope("world.other", idem="try-2"))):
            with self.subTest(index=index):
                self.now += 2
                self.heartbeat()
                self.reply("claim", data)
                self.worker.tick()
                result = self.reply("result", {"ok": True, "late": False})
                self.assertEqual(result["state"], "rejected")
                self.assertFalse(self.started)

    def test_renew_result_loss_and_duplicate_redelivery(self):
        data = envelope()
        work = self.start_claim(data)
        self.now += 35
        self.worker.tick()
        self.reply("progress", {"expiresAt": iso(310), "leaseCapAt": iso(360)})
        self.assertFalse(work.lease.is_set())
        self.worker.complete(work, Outcome("succeeded", "verified"))
        self.worker.tick()
        first = self.reply("result", error="connection_lost", status=0)
        self.now += 6
        self.worker.tick()
        second = self.reply("result", {"ok": True, "late": True})
        self.assertEqual(first, second)
        self.worker.tick()
        self.reply("claim", data)
        self.now += 2
        self.heartbeat()
        self.reply("claim", envelope())
        self.worker.tick()
        self.assertEqual(self.reply("result", {"ok": True, "late": False})["detail"], "duplicate_command")
        self.assertEqual(len(self.started), 1)

    def test_revocation_and_expiry_before_dispatch(self):
        self.heartbeat()
        data = envelope()
        self.reply("claim", data)
        self.worker.tick()
        self.device.command_identity = None
        self.reply("progress", error="unauthorized", status=401)
        self.assertFalse(self.started)
        self.assertEqual(self.journal.row("test-a", data["command"]["commandId"])["outcome"], "rejected")

    def test_superseded_and_stale_revisions(self):
        work = self.start_claim()
        self.heartbeat(pending=0, superseded=[{"worldId": WORLD, "hostEpoch": 1}])
        self.assertTrue(work.lease.is_set())
        self.worker.complete(work, Outcome(None, "uncertain"))
        newer = Claim.parse(envelope(epoch=2, revision=5, idem="newer"))
        self.assertIsNone(self.journal.receive("test-a", newer))
        stale = Claim.parse(envelope(epoch=2, revision=4, idem="stale"))
        self.assertEqual(self.journal.receive("test-a", stale), "stale_revision")
        older = Claim.parse(envelope(epoch=1, revision=6, idem="old-epoch"))
        self.assertEqual(self.journal.receive("test-a", older), "stale_host_epoch")
        self.assertEqual(self.journal.superseded(), {WORLD: 1})

    def test_begun_work_outlives_a_missed_lease_and_still_reports(self):
        # Two-PC test: a 12-minute setup lost its lease and ended as "needs review". Begun work keeps a
        # local lease while Sharever can't be reached, then reports its result (late if need be).
        work = self.start_claim()
        self.device.requests.clear()
        self.now += 240
        self.worker.tick()
        self.assertFalse(work.lease.is_set())
        self.assertEqual(self.device.requests[-1][0], "commands/progress")
        self.worker.complete(work, Outcome("succeeded", "done"))
        row = self.journal.row(work.device, work.claim.command_id)
        self.assertEqual((row["stage"], row["outcome"]), ("finished", "succeeded"))

    def test_uncertain_running_work_is_not_reported_as_failed_or_replayed(self):
        work = self.start_claim()
        self.now += 240
        self.worker.tick()
        self.worker.complete(work, Outcome(None, "uncertain"))
        self.device.requests.clear()
        self.worker.inflight = None
        self.worker.tick()
        self.assertFalse(self.device.requests)
        row = self.journal.row(work.device, work.claim.command_id)
        self.assertEqual(row["stage"], "uncertain")
        self.assertIsNone(row["outcome"])

    def test_a_start_that_outlasted_its_wait_is_reported_succeeded_once_the_world_runs(self):
        # 0.3.4 two-PC test: the first start with a mod took longer than Connect waited; the world came up,
        # but its command stayed uncertain and sharever.app stopped the play run.
        payload = PREPARE | {"launch": {}, "requires": {"preparedRevision": 3, "appliedRevision": 3}}
        start = Claim.parse(envelope("world.start", idem="start", payload=payload))
        self.journal.receive("test-a", start)
        self.journal.begun("test-a", start.command_id, NOW)
        self.journal.incomplete("test-a", start.command_id)
        self.assertEqual(self.journal.settle_started("test-a", WORLD, 2, "ok", NOW), 0)   # another host epoch
        self.assertEqual(self.journal.settle_started("test-b", WORLD, 1, "ok", NOW), 0)   # another link
        self.assertEqual(self.journal.settle_started("test-a", WORLD, 1, "ok", NOW), 1)
        row = self.journal.row("test-a", start.command_id)
        self.assertEqual((row["stage"], row["outcome"]), ("finished", "succeeded"))
        self.assertEqual([r["id"] for r in self.journal.result_rows("test-a")], [start.command_id])
        self.assertEqual(self.journal.settle_started("test-a", WORLD, 1, "ok", NOW), 0)   # only once

    def test_an_interrupted_preparation_is_reported_failed_instead_of_unknown(self):
        from sharever_connect.command_execution import INTERRUPTED, SAFE_TO_FAIL

        prepare = self.start_claim(envelope(idem="prepare"))
        self.worker.complete(prepare, Outcome(None, "uncertain"))
        save = Claim.parse(envelope("world.save", idem="save", payload={"game": "ark_se", "mapId": "TheIsland",
                                                                        "hostEpoch": 1}))
        self.journal.receive("test-a", save)
        self.journal.begun("test-a", save.command_id, NOW)
        self.journal.incomplete("test-a", save.command_id)
        self.assertEqual(self.journal.settle_interrupted(SAFE_TO_FAIL, INTERRUPTED, NOW), 1)
        row = self.journal.row("test-a", prepare.claim.command_id)
        self.assertEqual((row["stage"], row["outcome"], row["detail"]), ("finished", "failed", INTERRUPTED))
        self.assertEqual(self.journal.row("test-a", save.command_id)["stage"], "uncertain")
        entry = {"commandId": prepare.claim.command_id, "type": "world.prepare", "worldId": WORLD,
                 "idempotencyKey": "phase06-test-key/prepare"}
        self.assertEqual(self.journal.reconcile_row("test-a", entry)["outcome"], "failed")

    def test_reconcile_after_restart_separates_accounts_and_uncertain_execution(self):
        work = self.start_claim(envelope(idem="busy"))
        finished = Claim.parse(envelope(idem="finished"))
        pending = Claim.parse(envelope(idem="pending"))
        for claim in (finished, pending):
            self.journal.receive("test-a", claim)
        self.journal.finish("test-a", finished.command_id, "succeeded", "verified", NOW)
        self.journal.defer_result("test-a", finished.command_id)
        self.worker.close()
        self.journal.close()
        self.open_journal()
        self.new_worker()

        def entry(claim, key):
            return {"commandId": claim.command_id, "type": claim.kind, "worldId": WORLD,
                    "idempotencyKey": "phase06-test-key/" + key}

        entries = [entry(work.claim, "busy"), entry(finished, "finished"), entry(pending, "pending")]
        self.device.command_identity = "test-b"
        self.heartbeat(pending=0, uncertain=entries)
        self.assertFalse(self.device.requests)
        self.device.command_identity = "test-a"
        self.heartbeat(pending=0, uncertain=entries)
        sent = self.reply("reconcile", {"results": [{"commandId": finished.command_id, "result": "reconciled"},
                                                   {"commandId": pending.command_id, "result": "reconciled"}]})
        self.assertEqual({row["outcome"] for row in sent["entries"]}, {"succeeded", "not_executed"})
        self.assertEqual(self.journal.row("test-a", work.claim.command_id)["stage"], "executing")
        self.assertEqual(len(self.started), 1)

    def test_retry_after_does_not_consume_result_retry(self):
        work = self.start_claim()
        self.worker.complete(work, Outcome("succeeded", "verified"))
        self.worker.tick()
        self.reply("result", error="rate_limited", status=429, retry_after=60)
        self.now += 59
        self.worker.tick()
        self.assertFalse(self.device.requests)
        self.now += 1
        self.worker.tick()
        self.reply("result", {"ok": True, "late": False})
        self.assertEqual(self.journal.row("test-a", work.claim.command_id)["attempts"], 1)

    def test_a_result_the_owner_already_settled_is_dropped_quietly(self):
        # sharever.app's "reset stuck world" (or deleting the world) answers a late result with 409/404.
        for error, status in (("conflict", 409),):
            work = self.start_claim(envelope(idem=error))
            self.worker.complete(work, Outcome("succeeded", "verified"))
            self.worker.tick()
            self.warnings.clear()
            self.reply("result", error=error, status=status)
            row = self.journal.row("test-a", work.claim.command_id)
            self.assertEqual((row["acknowledged"], row["attempts"]), (1, 1))
            self.assertEqual(self.warnings, [])
            self.worker.tick()
            self.assertFalse(any(endpoint == "commands/result" for endpoint, *_ in self.device.requests))

    def test_a_result_is_never_given_up_for_dropped_connections(self):
        work = self.start_claim()
        self.worker.complete(work, Outcome("succeeded", "verified"))
        for _ in range(4):
            self.worker.tick()
            self.reply("result", error="connection_lost", status=0)
            self.now += 6
        self.worker.tick()
        self.reply("result", {"ok": True, "late": True})
        self.assertEqual(self.journal.row("test-a", work.claim.command_id)["acknowledged"], 1)

    def test_begun_work_finishes_while_unlinked_and_an_earlier_links_result_is_not_sent(self):
        # Relinking makes a new device on sharever.app; the old device's commands are gone with it.
        work = self.start_claim()
        self.device.command_identity = None  # unlinked on sharever.app mid-setup
        self.now += 300
        self.worker.tick()
        self.assertFalse(work.lease.is_set())  # the setup is not cut off halfway
        self.worker.complete(work, Outcome("succeeded", "verified"))
        self.assertEqual(self.journal.row("test-a", work.claim.command_id)["outcome"], "succeeded")
        self.device.command_identity = "test-b"  # linked again: a new device id
        self.heartbeat(pending=0)
        self.assertFalse([request for request in self.device.requests if request[0] == "commands/result"])

    def test_progress_backs_off_at_most_one_renewal_interval(self):
        from sharever_connect.command_worker import PROGRESS_EVERY

        work = self.start_claim()
        self.now += 35
        self.worker.tick()
        self.reply("progress", error="rate_limited", status=429, retry_after=600)
        self.now += PROGRESS_EVERY
        self.worker.tick()
        self.assertEqual(self.device.requests[-1][0], "commands/progress")
        self.assertFalse(work.lease.is_set())

    def test_a_refused_renewal_does_not_stop_begun_work(self):
        work = self.start_claim()
        self.now += 35
        self.worker.tick()
        self.reply("progress", error="conflict", status=409)
        self.assertFalse(work.lease.is_set())
        self.assertIs(self.worker.work, work)


class Backups(unittest.TestCase):
    def test_backup_integrity_no_replay_and_cancel(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scope = Scope(WORLD, 4, 1)
            world = World(uuid.UUID(WORLD).hex, "TheIsland", "Test", temporary, studio=True, managed_epoch=1)
            own_world_directory(world, allow_create=True)
            (world.directory / "TheIsland.ark").write_bytes(b"actual saved map")
            (world.directory / "player.arkprofile").write_bytes(b"saved player")
            (world.directory / "tribe.arktribe").write_bytes(b"saved tribe")
            command = str(uuid.uuid4())
            cancel = Event()
            backup_world(root, world, scope, command, cancel, lambda _: None)
            archive = root / "studio/backups" / world.key / (command + ".zip")
            with ZipFile(archive) as result:
                self.assertEqual(result.read("saves/TheIsland.ark"), b"actual saved map")
                document = json.loads(result.read("backup.json"))
                self.assertEqual(document["revision"], 4)
                self.assertEqual(len(document["files"]), 3)
            with self.assertRaises(PrepareError):
                backup_world(root, world, scope, command, cancel, lambda _: None)
            cancel.set()
            with self.assertRaises(PrepareError):
                backup_world(root, world, scope, str(uuid.uuid4()), cancel, lambda _: None)
            self.assertEqual(list(archive.parent.iterdir()), [archive])


class SupersededHosting(unittest.TestCase):
    def test_only_the_superseded_owned_run_is_stopped_without_saving(self):
        with tempfile.TemporaryDirectory() as temporary:
            scope = Scope(WORLD, 4, 1)
            host = ArkHosting(Path(temporary) / "host.json", lambda _: None)
            world = World(uuid.UUID(WORLD).hex, "TheIsland", "Test", temporary, studio=True, managed_epoch=1)
            host.worlds[world.key] = world
            host.run = Run(world.key, uuid.uuid4().hex, Ports(21000, 22100, 24100), 1.0, "protected", studio_scope=scope)
            process = Mock()
            different = str(uuid.uuid4())
            host.mark_superseded({WORLD: 2})
            with patch.object(host, "_process", return_value=process) as identify, patch.object(host, "_command") as rcon:
                self.assertEqual(host.confirm_superseded_stopped({different: 2}), (different,))
                identify.assert_not_called()
                self.assertEqual(host.confirm_superseded_stopped({WORLD: 2}), (WORLD,))
                identify.assert_called_once()
                process.kill.assert_called_once()
                process.wait.assert_called_once()
                rcon.assert_not_called()
                self.assertEqual(host.evidence.phase, Phase.STOPPED)
                self.assertIsNone(host.run)


class FailureDetail(unittest.TestCase):
    def test_a_failed_command_says_why_without_paths_or_ids(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from sharever_connect.command_execution import Execution, failure_detail
        from sharever_connect.preparation_io import PrepareCancelled, PrepareError

        self.assertEqual(failure_detail(PrepareError(("This world’s mods aren’t ready yet. Start the world again to "
                                                      "download them."))),
                         "This world’s mods aren’t ready yet. Start the world again to download them.")
        scrubbed = failure_detail(PrepareError(r"GameUserSettings.ini changed in C:\Users\Kestrel\x while 10.0.0.7 watched"))
        self.assertNotIn("Kestrel", scrubbed)
        self.assertNotIn("10.0.0.7", scrubbed)
        self.assertLessEqual(len(failure_detail(PrepareError("x" * 900))), 300)
        for other in (OSError(r"disk C:\secret"), ValueError("bad"), PrepareCancelled("stop"), PrepareError("")):
            self.assertIsNone(failure_detail(other))

        execution = Execution.__new__(Execution)
        claim = SimpleNamespace(kind="world.save", scope=None)
        with patch.object(Execution, "_perform", side_effect=PrepareError("The world is not running on this PC.")), \
                patch("sharever_connect.command_execution.check_cancel"):
            outcome = execution.perform(claim, {}, SimpleNamespace())
        self.assertEqual((outcome.state, outcome.detail), ("failed", "The world is not running on this PC."))
        with patch.object(Execution, "_perform", side_effect=OSError(r"C:\private")), \
                patch("sharever_connect.command_execution.check_cancel"):
            outcome = execution.perform(claim, {}, SimpleNamespace())
        self.assertEqual(outcome.detail, "Connect couldn’t find a running server for this world on this PC.")
