"""Host handover (Connect contract v2.2): moving a Studio world's save to another PC of the crew.

sharever.app decides who hosts; this PC only follows the heartbeat's ``handovers[]`` and never
completes a handover itself (the owner does that in the browser). The rules it keeps:

* hostEpoch: a handover below the highest epoch seen for the world is ignored, and a world that
  was superseded at or above it is never packed, uploaded, replicated or started again
  (CommandJournal.handover_blocker; stopping a superseded run without saving is ArkHosting's job).
* Source (role "source"): once the world is stopped (world.stop saves first), pack the newest
  verified save into one package (world_handoff), report its exact SHA-256 and size
  (snapshots/report, role "source"), then offer the file through the Transport.
* Target (role "target", sourceSnapshot set): fetch the file through the Transport, check its
  SHA-256 and size against sourceSnapshot, verify and import it (refused when stale: no forks),
  then report the replica (snapshots/report, role "replica", same SHA-256 and size,
  sourceSnapshotId). The UI then says this PC can host it now.
* After completion the new host gets prepare/applyConfig/start commands as usual; the old one
  sees the world in supersededWorlds and shows it as moved.

Every step is recorded in the command journal (table ``handovers``) before the next one starts,
so a restart resumes where it stopped and never reports or imports twice. Failures leave the old
host's world and epoch untouched; they show up as a status and are retried while the handover lasts.

The Transport is Sharever Network's file transfer (NetworkSupervisor):
``offer_file(world_id, path) -> {"sha256", "size"}`` on the source,
``fetch_file(world_id, from_device_id, sha256, size, dest_dir) -> path`` on the target,
progress in ``status()["transfers"]``. MemoryTransport is an in-memory fake with these signatures.
"""

import hashlib
import logging
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from . import world_handoff
from .device_protocol import HANDOVER_FEATURES
from .preparation_io import PrepareError
from .world_handoff import HandoffError, StaleHandoff

log = logging.getLogger("sharever_connect.handover")

RETRY_SECONDS = 30
REPORT_RETRY_SECONDS = 10
_TRANSIENT = {"connection_lost", "rate_limited", "protocol_error"}
_REPORT_ERRORS = {
    "conflict": "Sharever didn’t accept this world copy for the host change. Start the host change again on "
                "sharever.app.",
    "not_found": "This host change is no longer open on sharever.app.",
    "expired": "This host change expired. Start the world again in Connect.",
    "forbidden": "This PC can’t take part in this host change.",
    "invalid_request": "Sharever didn’t accept this world copy for the host change. Try again.",
}

# What the UI shows. Source: waiting_for_stop, packing, reporting, sending, delivered, superseded, failed.
# Target: waiting_for_source, fetching, importing, reporting, ready, failed.
MESSAGES = {
    "waiting_for_stop": "Your world is moving to another PC. It moves once it has stopped with Save and stop.",
    "packing": "Packing your world for its new host…",
    "reporting": "Telling Sharever about the world copy…",
    "sending": "Sending your world to its new host…",
    "delivered": "Your world is with its new host. It’s safe to turn off your PC.",
    "superseded": "Your world moved to another PC. It can’t start here anymore.",
    "waiting_for_source": "Waiting for the current host to send the world…",
    "fetching": "Downloading the world from its current host…",
    "importing": "Checking and importing the world…",
    "ready": "Ready. This PC has the latest save and can host it now.",
}


@dataclass(frozen=True)
class HandoverStatus:
    """One handover as the UI shows it. Plain values only; safe to hand to the UI thread."""

    handover: str                 # handoverId
    world: str                    # Sharever world id
    role: str                     # "source" | "target"
    state: str                    # see MESSAGES, or "failed"
    progress: float | None = None # 0..1 while the file moves, else None
    message: str = ""             # one short user-facing line
    error: str = ""               # set when state == "failed"
    retrying: bool = False        # a failed step Connect tries again while the handover lasts
    seconds_left: float | None = None  # ETA of the file while it moves (see with_seconds_left)


def with_seconds_left(statuses, transfers):
    """``statuses`` with seconds_left from the matching world's transfer: the send on the source,
    the receive on the target. ``transfers`` are NetworkStatus.transfers dicts carrying
    seconds_left (HostingJobs adds it from the observed rate). Unknown stays None."""
    out = []
    for status in statuses:
        direction = "send" if status.role == "source" else "receive"
        left = None
        if status.progress is not None and status.state not in ("failed", "superseded"):
            for item in transfers or ():
                if isinstance(item, dict) and item.get("world") == status.world and item.get("direction") == direction:
                    value = item.get("seconds_left")
                    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                        left = float(value)
                    break
        out.append(status if status.seconds_left == left else replace(status, seconds_left=left))
    return tuple(out)


class TransferError(Exception):
    """The file could not be offered or fetched. The message is user-facing."""


class MemoryTransport:
    """In-memory stand-in for Sharever Network's file transfer, shared by the PCs of a test.

    ``files`` maps world id -> (bytes, sha256, size) of what a source offers. ``fail`` makes the
    next calls raise TransferError; ``corrupt`` flips a byte of what fetch_file delivers.
    """

    def __init__(self, files=None, device="pc", shared=None):
        self.files = {} if files is None else files
        self.device = device
        # Shared by the PCs of one network: who each offer is for (world -> device ids, None: every PC) and
        # the requests made with Start ([{sha256, deviceId, worlds}]).
        self.shared = shared if shared is not None else {"to": {}, "requests": []}
        self.not_ready = False   # wait_ready answers "timeout", as when Sharever Network never joins
        self.fail = False
        self.corrupt = False
        self.transfers = []
        self.offers = []
        self.fetches = []
        self.sessions = []     # ("open" | "close", world id): copy sessions of a world's network
        self.busy_elsewhere = False   # open_world answers False, as while this PC visits another world

    def open_world(self, world_id):
        if self.busy_elsewhere:
            return False
        self.sessions.append(("open", world_id))
        return True

    def close_world(self, world_id):
        self.sessions.append(("close", world_id))

    def peer(self, device="peer"):
        """Another PC on the same in-memory network."""
        return MemoryTransport(self.files, device, self.shared)

    def offer_file(self, world_id, path, to=None):
        if self.fail:
            raise TransferError("Sharever Network couldn’t share the world file.")
        data = Path(path).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        self.files[world_id] = (data, digest, len(data))
        self.shared["to"][world_id] = None if to is None else [d for d in to if d != "-"]
        self.offers.append((world_id, str(path)))
        return {"sha256": digest, "size": len(data)}

    def cancel_transfer(self, sha256):
        """As netd: the offer of ``sha256`` is withdrawn (offered to nobody); a fetch of it stops."""
        for world_id, item in self.files.items():
            if item[1] == sha256:
                self.shared["to"][world_id] = []
        return True

    def wait_ready(self, world_id, timeout=None, cancelled=lambda: False, **_):
        if cancelled():
            return "cancelled"
        return "timeout" if self.not_ready else "ready"

    def probe(self, world_id, sha256, request=False):
        """"source" when a PC offers ``sha256`` of the world to this PC; ``request`` asks for it."""
        if self.fail:
            raise TransferError("Sharever Network couldn’t ask the world’s PCs.")
        item = self.files.get(world_id)
        to = self.shared["to"].get(world_id)
        if item is not None and item[1] == sha256 and (to is None or self.device in to):
            return "source"
        if request and not any(r["sha256"] == sha256 and r["deviceId"] == self.device
                               for r in self.shared["requests"]):
            self.shared["requests"].append({"sha256": sha256, "deviceId": self.device, "worlds": [world_id]})
        return ""

    def requests(self):
        return [dict(r) for r in self.shared["requests"] if r["deviceId"] != self.device]

    def fetch_file(self, world_id, from_device_id, sha256, size, dest_dir):
        self.fetches.append((world_id, from_device_id, sha256, size))
        to = self.shared["to"].get(world_id)
        if self.fail or world_id not in self.files or (to is not None and self.device not in to):
            raise TransferError("Couldn’t download the world from its current host.")
        data, _, _ = self.files[world_id]
        if self.corrupt:
            data = bytes([data[0] ^ 0xFF]) + data[1:]
        target = Path(dest_dir) / f"{world_id}{world_handoff.SUFFIX}"
        target.write_bytes(data)
        self.transfers = [{"sha256": sha256, "worldId": world_id, "direction": "receive", "bytes": len(data),
                           "size": size, "state": "done"}]
        return target

    def status(self):
        return {"transfers": list(self.transfers)}


def _transfers(transport, world_id, direction, sha256=None):
    try:
        transfers = transport.status().get("transfers") or []
    except Exception:
        return []
    return [item for item in transfers if isinstance(item, dict) and item.get("worldId") == world_id
            and item.get("direction") in (None, direction)
            and (sha256 is None or item.get("sha256") in (None, sha256))]


def transfer_delivered(transport, world_id, sha256=None):
    """True once the whole file went out: Sharever Network 0.4 counts a complete send in "timesServed"
    on its "offered" entry; a state of "done" counts too."""
    return any(item.get("state") == "done" or (type(item.get("timesServed")) is int and item["timesServed"] >= 1)
               for item in _transfers(transport, world_id, "send", sha256))


def transfer_progress(transport, world_id, direction, sha256=None):
    """0..1 for the transport's transfer of ``world_id``, or None when it reports none.

    A send that is only "offered" has no progress of its own (netd reports bytes == size): None."""
    for item in _transfers(transport, world_id, direction, sha256):
        if direction == "send" and item.get("state") == "offered" and not item.get("timesServed"):
            continue
        done = item.get("bytes", item.get("bytesDone"))
        total = item.get("size", item.get("bytesTotal"))
        if type(done) is int and type(total) is int and total > 0:
            return max(0.0, min(1.0, done / total))
    return None


FETCH_STALL = 3 * 60       # seconds without progress before a handover download is given up (and retried)
FETCH_LIMIT = 4 * 60 * 60  # a whole download never takes longer than this


def wait_for_file(transport, world_id, path, sha256, size, now=time.monotonic, sleep=time.sleep,
                  stall=FETCH_STALL, limit=FETCH_LIMIT):
    """Sharever Network downloads in the background: fetch_file returns the path the file will have.
    Waits until it is complete, or raises TransferError when it stops moving (0.4.8: the handover read the
    file at once, failed, and showed "Couldn’t download" every 30 s while it was arriving)."""
    started = last_change = now()
    seen = None
    while True:
        try:
            if path.is_file() and path.stat().st_size == size:
                return path
        except OSError:
            pass
        progress = transfer_progress(transport, world_id, "receive", sha256)
        if progress != seen:
            seen, last_change = progress, now()
        if now() - last_change > stall or now() - started > limit:
            cancel = getattr(transport, "cancel_transfer", None)
            if callable(cancel):
                try:
                    cancel(sha256)
                except Exception:   # noqa: BLE001
                    pass
            raise TransferError("The world stopped arriving from its current host. Connect tries again.")
        sleep(1)


class HandoverWorker:
    """Drives this PC's handovers. Every method runs on the UI thread (the journal's thread).

    ``engine`` is the ArkHosting engine (read for its current run). ``submit(work, done)`` runs
    ``work()`` on the hosting worker and calls ``done(result, error)`` back on the UI thread; it
    returns False while that worker is busy. ``spawn(work, done)`` does the same on a thread of
    its own (file transfers). ``install()`` is the managed ARK install a received world goes to.
    """

    def __init__(self, journal, device, engine, transport, folder, install, submit, spawn,
                 *, replicas=None, on_change=lambda statuses: None, now=time.monotonic, clock=time.time):
        self.journal, self.device, self.engine, self.transport = journal, device, engine, transport
        self.folder, self.install = Path(folder), install
        self.submit, self.spawn, self.on_change = submit, spawn, on_change
        self.now, self.clock = now, clock
        self.replicas = replicas  # replication.ReplicaStore: a crew copy that is exactly the source package
        self.entries = {}       # handoverId -> heartbeat entry, for the current device
        self.identity = None
        self.running = None     # handoverId whose step is on another thread
        self.not_before = {}
        self.errors = {}        # handoverId -> user-facing error of the last failed attempt
        self.statuses = ()
        self.closed = False
        self.offered = set()    # handoverIds offered by this Connect: an older offer died with its netd
        self.fetching = {}      # handoverId -> sha256 being downloaded

    def features(self):
        """Heartbeat features this PC can honour: none without a file transport."""
        return HANDOVER_FEATURES if self.transport is not None and not self.closed else ()

    # Heartbeat --------------------------------------------------------------------------------
    def heartbeat(self, data):
        identity = self.device.command_identity
        if self.closed or identity is None or self.transport is None:
            return
        entries = {}
        for entry in data.get("handovers") or []:
            try:
                handover = str(uuid.UUID(entry["handoverId"]))
                world = str(uuid.UUID(entry["worldId"]))
                epoch = entry["hostEpoch"]
                if entry["role"] not in ("source", "target") or type(epoch) is not int or not 1 <= epoch < 2**53:
                    continue
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
            entries[handover] = entry | {"handoverId": handover, "worldId": world}
        if identity != self.identity:
            self.running = None
            self.not_before.clear()
            self.errors.clear()
        self.identity = identity
        now = self.clock()
        for handover, entry in entries.items():
            row = self.journal.begin_handover(identity, handover, entry["worldId"], entry["role"],
                                              entry["hostEpoch"], now)
            if row["world"] != entry["worldId"] or row["role"] != entry["role"] or row["epoch"] != entry["hostEpoch"]:
                entries.pop(handover)  # the same id can never change meaning
        for row in self.journal.handovers(identity):
            if row["id"] not in entries and row["stage"] not in ("closed",):
                self._close(row)
        self.entries = entries
        self.tick()

    def _close(self, row):
        """The handover is over (completed, expired or cancelled): drop its files, and stop any download of
        it still under way (it would hold one of Sharever Network's few download slots)."""
        sha256 = self.fetching.pop(row["id"], None)
        if sha256 and self.transport is not None:
            cancel = getattr(self.transport, "cancel_transfer", None)
            if callable(cancel):
                try:
                    cancel(sha256)
                except Exception:   # noqa: BLE001
                    pass
        self.journal.update_handover(self.identity, row["id"], self.clock(), stage="closed")
        self._remove(row["package"])
        self.errors.pop(row["id"], None)

    def _remove(self, package):
        if not package:
            return
        path = Path(package)
        try:
            if path.parent.parent == self.folder and path.is_file():
                path.unlink()
        except OSError:
            pass

    # Steps ------------------------------------------------------------------------------------
    def tick(self):
        if self.closed or self.identity is None or self.identity != self.device.command_identity:
            return
        try:
            self._tick()
        except Exception:
            log.exception("Host handover step failed")
        self._publish()

    def _tick(self):
        if self.running is not None:
            return
        for handover, entry in self.entries.items():
            row = self.journal.handover(self.identity, handover)
            if row is None or row["stage"] == "closed" or self.now() < self.not_before.get(handover, 0):
                continue
            if self.journal.handover_blocker(self.identity, row["world"], row["epoch"]):
                self._close(row)  # moved on: never upload or replicate this copy again
                continue
            step = self._source_step if row["role"] == "source" else self._target_step
            if step(row, entry):
                return  # one step at a time

    def _later(self, row, error, seconds=RETRY_SECONDS):
        self.errors[row["id"]] = error
        self.not_before[row["id"]] = self.now() + seconds

    def _source_step(self, row, entry):
        world, key = row["world"], uuid.UUID(row["world"]).hex
        stage = row["stage"]
        if stage == "new":
            run = self.engine.run
            if run is not None and run.world == key:
                return False  # waits for world.stop (it saves first)
            folder = self.folder / "out"
            handover, epoch = row["id"], row["epoch"]

            def pack():
                folder.mkdir(parents=True, exist_ok=True)
                return self.engine.export_handover(key, folder, world_id=world, host_epoch=epoch)

            def packed(package, error):
                self.running = None
                if error is not None:
                    self._later(row, _message(error, "Connect couldn’t pack your world. Check free space."))
                elif not self.journal.update_handover(self.identity, handover, self.clock(), expect="new",
                                                      stage="packed", sha256=package.sha256, size=package.size,
                                                      package=str(package.path)):
                    self._remove(str(package.path))
                else:
                    self.errors.pop(handover, None)
                self.tick()

            return self._start(handover, lambda: self.submit(pack, packed))
        if stage == "packed":
            if not self._package_present(row):
                return False
            return self._report(row, {"contract": 2, "worldId": world, "hostEpoch": row["epoch"], "role": "source",
                                      "sha256": row["sha256"], "sizeBytes": row["size"]}, "packed", "reported")
        if stage == "offered" and row["id"] not in self.offered:
            # Offered before Connect last closed: Sharever Network closed with it and forgot the offer, so
            # the other PC could never fetch it ("Sending…" for good). Offer it again (same file, same hash).
            self.journal.update_handover(self.identity, row["id"], self.clock(), expect="offered", stage="reported")
            return False
        if stage == "reported":
            if not self._package_present(row):
                return False
            handover = row["id"]

            def offer():
                return self.transport.offer_file(world, row["package"])

            def offered(result, error):
                self.running = None
                if error is not None:
                    self._later(row, _message(error, "Sharever Network couldn’t share the world file."))
                elif not isinstance(result, dict) or result.get("sha256") != row["sha256"] or result.get("size") != row["size"]:
                    self._later(row, "The shared world file didn’t match its copy. Connect tries again.")
                else:
                    self.journal.update_handover(self.identity, handover, self.clock(), expect="reported",
                                                 stage="offered")
                    self.offered.add(handover)
                    self.errors.pop(handover, None)
                self.tick()

            return self._start(handover, lambda: self.spawn(offer, offered) or True)
        return False

    def _package_present(self, row):
        path = Path(row["package"] or "")
        try:
            if path.is_file() and path.stat().st_size == row["size"]:
                return True
        except OSError:
            pass
        # Lost meanwhile (cleanup or restart): pack again; a new package gets a new report.
        self.journal.update_handover(self.identity, row["id"], self.clock(), stage="new", sha256=None, size=None,
                                     snapshot=None, package=None)
        return False

    def _target_step(self, row, entry):
        world = row["world"]
        source = entry.get("sourceSnapshot")
        if not isinstance(source, dict):
            return False
        try:
            snapshot_id = str(uuid.UUID(source["snapshotId"]))
            sha256, size = source["sha256"], source["sizeBytes"]
            if not isinstance(sha256, str) or len(sha256) != 64 or type(size) not in (int, float) or size <= 0:
                raise ValueError
            size = int(size)
        except (KeyError, ValueError, TypeError):
            return False
        stage, handover = row["stage"], row["id"]
        if row["source_snapshot"] not in (None, snapshot_id):
            # The source packed again: start over with the new copy.
            self._remove(row["package"])
            self.journal.update_handover(self.identity, handover, self.clock(), stage="new", package=None,
                                         sha256=None, size=None, source_snapshot=None)
            return False
        if stage == "new":
            folder = self.folder / "in"

            def fetch():
                folder.mkdir(parents=True, exist_ok=True)
                replica = self.replicas.matching(world, sha256, size) if self.replicas is not None else None
                if replica is not None:  # already here from crew replication: no download
                    path = folder / replica.name
                    shutil.copyfile(replica, path)
                else:
                    path = Path(self.transport.fetch_file(world, None, sha256, size, str(folder)))
                    path = wait_for_file(self.transport, world, path, sha256, size)
                digest, length = world_handoff.file_digest(path)
                if digest != sha256 or length != size:
                    path.unlink(missing_ok=True)
                    raise TransferError("The world didn’t arrive intact. Connect downloads it again.")
                return path

            def fetched(path, error):
                self.running = None
                self.fetching.pop(handover, None)
                if error is not None:
                    self._later(row, _message(error, "Couldn’t download the world from its current host."))
                elif not self.journal.update_handover(self.identity, handover, self.clock(), expect="new",
                                                      stage="fetched", sha256=sha256, size=size,
                                                      source_snapshot=snapshot_id, package=str(path)):
                    self._remove(str(path))
                else:
                    self.errors.pop(handover, None)
                self.tick()

            self.fetching[handover] = sha256
            return self._start(handover, lambda: self.spawn(fetch, fetched) or True)
        if stage == "fetched":
            install, epoch = self.install(), row["epoch"]

            def bring_in():
                package = world_handoff.read_package(row["package"], sha256=row["sha256"], size=row["size"])
                if package.world_id != world or package.host_epoch != epoch:
                    raise HandoffError("This world copy belongs to a different world or host.")
                self.engine.import_handover(install, package)

            def imported(_, error):
                self.running = None
                if isinstance(error, StaleHandoff):
                    self._fail(row, str(error))
                elif isinstance(error, HandoffError):
                    # Damaged although its hash matched the source's report: nothing to retry.
                    self._fail(row, str(error))
                elif error is not None:
                    self._later(row, _message(error, "Connect couldn’t import the world. Check free space."))
                else:
                    self.journal.update_handover(self.identity, handover, self.clock(), expect="fetched",
                                                 stage="imported")
                    self._remove(row["package"])
                    self.errors.pop(handover, None)
                self.tick()

            return self._start(handover, lambda: self.submit(bring_in, imported))
        if stage == "imported":
            return self._report(row, {"contract": 2, "worldId": world, "hostEpoch": row["epoch"], "role": "replica",
                                      "sha256": row["sha256"], "sizeBytes": row["size"],
                                      "sourceSnapshotId": row["source_snapshot"]}, "imported", "reported")
        return False

    def retry(self):
        """Try every open handover's failed step again now (the UI's "Try again"). True when any was."""
        if self.closed or self.identity is None:
            return False
        retried = False
        for handover in self.entries:
            row = self.journal.handover(self.identity, handover)
            if row is None:
                continue
            if row["stage"] == "failed":
                self._remove(row["package"])
                self.journal.update_handover(self.identity, handover, self.clock(), stage="new", detail=None,
                                             package=None, sha256=None, size=None, snapshot=None,
                                             source_snapshot=None)
                retried = True
            if handover in self.errors or handover in self.not_before:
                retried = True
            self.errors.pop(handover, None)
            self.not_before.pop(handover, None)
        self.tick()
        return retried

    def safe_to_shutdown(self):
        """True when a world handed over from this PC has reached its new host (or moved on)."""
        return any(status.role == "source" and status.state in ("delivered", "superseded")
                   for status in self.statuses)

    def _fail(self, row, error):
        self.journal.update_handover(self.identity, row["id"], self.clock(), stage="failed", detail=error)
        self._remove(row["package"])
        self.errors[row["id"]] = error

    def _report(self, row, payload, expect, stage):
        handover = row["id"]

        def reported(reply):
            self.running = None
            if self.closed:
                return
            if reply.error in _TRANSIENT or reply.status == 0 or reply.status >= 500:
                self._later(row, "Can’t reach Sharever right now. Connect keeps trying.",
                            max(REPORT_RETRY_SECONDS, reply.retry_after))
            elif reply.error:
                self._fail(row, _REPORT_ERRORS.get(reply.error, "Sharever didn’t accept this world copy."))
            else:
                self.journal.update_handover(self.identity, handover, self.clock(), expect=expect, stage=stage,
                                             snapshot=str(reply.body["snapshotId"]))
                self.errors.pop(handover, None)
            self.tick()

        return self._start(handover, lambda: self.device.report_snapshot(payload, reported))

    def _start(self, handover, begin):
        """Mark the step running before it starts: its callback may come back at once."""
        self.running = handover
        if begin():
            return True
        if self.running == handover:
            self.running = None
        return False

    # Status -----------------------------------------------------------------------------------
    def _publish(self):
        statuses = self._statuses()
        if statuses != self.statuses:
            self.statuses = statuses
            try:
                self.on_change(statuses)
            except Exception:
                log.exception("Handover status could not be shown")

    def _statuses(self):
        if self.identity is None:
            return ()
        superseded = self.journal.superseded()
        shown, moved = [], {}
        for row in self.journal.handovers(self.identity):
            handover, world, role = row["id"], row["world"], row["role"]
            if row["stage"] == "closed":
                if role == "source" and superseded.get(world, 0) >= row["epoch"]:
                    moved[world] = HandoverStatus(handover, world, role, "superseded", message=MESSAGES["superseded"])
                continue
            if handover not in self.entries:
                continue
            if row["stage"] == "failed":
                shown.append(HandoverStatus(handover, world, role, "failed",
                                            error=row["detail"] or "The host change didn’t finish."))
                continue
            state, progress = self._state(row, self.entries[handover])
            error = self.errors.get(handover, "")
            if error:
                shown.append(HandoverStatus(handover, world, role, "failed", message=MESSAGES.get(state, ""),
                                            error=error, retrying=True))
            else:
                shown.append(HandoverStatus(handover, world, role, state, progress, MESSAGES.get(state, "")))
        return tuple(moved.values()) + tuple(shown)

    def _state(self, row, entry):
        stage, key = row["stage"], uuid.UUID(row["world"]).hex
        if row["role"] == "source":
            if stage == "new":
                run = self.engine.run
                return ("waiting_for_stop" if run is not None and run.world == key else "packing"), None
            if stage == "packed":
                return "reporting", None
            if stage == "offered" and transfer_delivered(self.transport, row["world"], row["sha256"]):
                return "delivered", 1.0
            return "sending", transfer_progress(self.transport, row["world"], "send", row["sha256"])
        if stage == "new":
            if not isinstance(entry.get("sourceSnapshot"), dict):
                return "waiting_for_source", None
            snapshot = entry["sourceSnapshot"]
            return "fetching", transfer_progress(self.transport, row["world"], "receive", snapshot.get("sha256"))
        if stage == "fetched":
            return "importing", None
        if stage == "imported":
            return "reporting", None
        return "ready", None

    def close(self):
        self.closed = True


def _message(error, fallback):
    if isinstance(error, (TransferError, PrepareError)) and str(error):
        return str(error)
    return fallback


def thread_runner(emit):
    """``spawn`` for HandoverWorker: run ``work`` on a daemon thread; ``emit(done, result, error)``
    must bring the call back to the UI thread (a queued Qt signal)."""

    def spawn(work, done):
        def run():
            try:
                result, error = work(), None
            except Exception as failure:  # reported to the UI thread, never raised there
                result, error = None, failure
            emit(done, result, error)

        threading.Thread(target=run, name="sharever-handover", daemon=True).start()

    return spawn
