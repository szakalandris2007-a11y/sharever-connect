"""Background crew replication: keep a recent copy of a running world on the crew's PCs.

While a world runs here, its newest verified snapshot is packed (world_handoff) and offered to the
crew through Sharever Network every REPLICA_INTERVAL seconds, and soon after each Save. Packing
reads only the snapshot (never ARK's live files) on a thread of its own, so play is never
interrupted; one copy is in flight at most and only the newest package per world is kept.

PCs that receive a copy keep it in ``replicas/<world id>/`` with its SHA-256, seq and host epoch,
newest only. A replica is never imported on its own: a handover target uses it instead of
downloading when it is exactly the package the source reported (same SHA-256 and size), which
also makes it the newest seq and host epoch (handover.HandoverWorker).

Sharever Network's side is not final yet. This module expects from the transport:
``offer_file(world_id, path) -> {"sha256", "size"}`` (as for handovers; the network decides which
crew PCs that can host receive it), optionally ``status()["transfers"]`` entries with
``{"worldId", "direction": "send", "peer"}`` for the targets, and optionally
``set_replica_handler(callback)`` through which it hands over received files as
``callback(world_id, path, sha256, size)``.
"""

import json
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import world_handoff
from .world_handoff import HandoffError, StaleHandoff

log = logging.getLogger("sharever_connect.replication")

REPLICA_INTERVAL = 30 * 60   # seconds between copies while a world runs
MIN_GAP = 2 * 60             # at most one copy per this many seconds, even after several Saves
RETRY = 5 * 60
INDEX = "replica.json"


@dataclass(frozen=True)
class ReplicaState:
    """What the UI shows about replication of the running world. Plain values only."""

    world: str | None = None          # Sharever world id being replicated
    last_sent: float | None = None    # epoch seconds of the last copy offered to the crew
    seq: int | None = None            # snapshot seq of that copy
    targets: tuple = ()               # crew PCs receiving it, as the network names them
    error: str = ""                   # last failure, "" when fine


class ReplicaSender:
    """Runs on the UI thread; packing and offering run through ``spawn(work, done)``."""

    def __init__(self, engine, transport, folder, spawn, *, interval=REPLICA_INTERVAL, now=time.monotonic,
                 clock=time.time, on_change=lambda state: None):
        self.engine, self.transport, self.folder, self.spawn = engine, transport, Path(folder), spawn
        self.interval, self.now, self.clock, self.on_change = interval, now, clock, on_change
        self.busy = False
        self.sent = {}         # world key -> (seq, monotonic time)
        self.not_before = 0.0
        self.state = ReplicaState()

    def tick(self, evidence):
        """Called with the current hosting evidence (UI thread)."""
        if self.transport is None or self.busy:
            return
        run = self.engine.run
        if (run is None or evidence.process_running is not True
                or evidence.phase.name not in ("READY", "PLAYING", "SAVING")):
            return
        world = self.engine.worlds.get(run.world)
        if world is None:
            return
        try:
            from . import world_saves
            items = world_saves.snapshots(world)
        except Exception:
            return
        if not items:
            return
        newest = items[-1]
        seq, when = self.sent.get(world.key, (0, None))
        now = self.now()
        if newest.seq <= seq or now < self.not_before:
            return
        due = when is None or now - when >= self.interval or newest.reason == "manual"
        if not due or (when is not None and now - when < MIN_GAP):
            return
        world_id = str(uuid.UUID(hex=world.key))
        epoch = world.managed_epoch or (run.studio_scope.epoch if run.studio_scope else 1)
        folder = self.folder / world_id
        self.busy = True

        def work():
            folder.mkdir(parents=True, exist_ok=True)
            package = world_handoff.export_package(world, newest, folder, world_id=world_id, host_epoch=epoch)
            for item in folder.iterdir():  # newest only
                if item != package.path and item.name.endswith((world_handoff.SUFFIX, ".partial")):
                    item.unlink(missing_ok=True)
            result = self.transport.offer_file(world_id, str(package.path))
            if not isinstance(result, dict) or result.get("sha256") != package.sha256:
                raise HandoffError("The shared world copy didn’t match.")
            return package

        def done(package, error):
            self.busy = False
            if error is not None:
                log.warning("Crew copy failed (%s)", type(error).__name__)
                self.not_before = self.now() + RETRY
                self._set(ReplicaState(world_id, self.state.last_sent if self.state.world == world_id else None,
                                       self.state.seq if self.state.world == world_id else None, self._targets(world_id),
                                       "Couldn’t share a copy of your world with your crew. Connect tries again."))
                return
            self.sent[world.key] = (package.seq, self.now())
            self._set(ReplicaState(world_id, self.clock(), package.seq, self._targets(world_id)))

        self.spawn(work, done)

    def _targets(self, world_id):
        try:
            transfers = self.transport.status().get("transfers") or []
        except Exception:
            return ()
        names = []
        for item in transfers:
            if (isinstance(item, dict) and item.get("worldId") == world_id and item.get("direction") == "send"
                    and isinstance(item.get("peer"), str) and item["peer"] not in names):
                names.append(item["peer"][:40])
        return tuple(names[:16])

    def _set(self, state):
        if state != self.state:
            self.state = state
            try:
                self.on_change(state)
            except Exception:
                log.exception("Replica state could not be shown")


class ReplicaStore:
    """Copies of crew worlds received on this PC, newest per world. Never imported on their own."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def accept(self, world_id, path, sha256=None, size=None):
        """Verify a received package and keep it if it is the newest copy of ``world_id``.

        Returns the kept path. Refuses (StaleHandoff) a copy that isn't newer by seq and host
        epoch; the received file is removed either way unless it was kept.
        """
        path = Path(path)
        try:
            package = world_handoff.read_package(path, sha256=sha256, size=size)
            if package.world_id != str(uuid.UUID(world_id)):
                raise HandoffError("This world copy belongs to a different world.")
            current = self.newest(package.world_id)
            if current is not None and (package.host_epoch, package.seq) <= (current["hostEpoch"], current["seq"]):
                raise StaleHandoff("This PC already has the same or a newer copy of this world.")
            folder = self.folder / package.world_id
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{package.seq:06d}-e{package.host_epoch}-{package.sha256[:16]}{world_handoff.SUFFIX}"
            shutil.move(str(path), target)
            index = {"version": 1, "worldId": package.world_id, "seq": package.seq, "hostEpoch": package.host_epoch,
                     "sha256": package.sha256, "size": package.size, "file": target.name}
            staged = folder / (INDEX + ".tmp")
            staged.write_text(json.dumps(index), encoding="utf-8")
            os.replace(staged, folder / INDEX)
            for item in folder.iterdir():
                if item.name.endswith(world_handoff.SUFFIX) and item != target:
                    item.unlink(missing_ok=True)
            return target
        finally:
            if path.exists():
                path.unlink(missing_ok=True)

    def newest(self, world_id):
        """{"seq", "hostEpoch", "sha256", "size", "path"} of the kept copy, or None."""
        folder = self.folder / str(uuid.UUID(world_id))
        try:
            index = json.loads((folder / INDEX).read_text(encoding="utf-8"))
            path = folder / index["file"]
            if (index.get("version") != 1 or "/" in index["file"] or "\\" in index["file"]
                    or not path.is_file() or path.stat().st_size != index["size"]):
                return None
            return {"seq": index["seq"], "hostEpoch": index["hostEpoch"], "sha256": index["sha256"],
                    "size": index["size"], "path": path}
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def matching(self, world_id, sha256, size):
        """The kept copy when it is exactly the package with this SHA-256 and size, else None."""
        current = self.newest(world_id)
        if current is None or current["sha256"] != sha256 or current["size"] != size:
            return None
        if world_handoff.file_digest(current["path"]) != (sha256, size):
            return None
        return current["path"]
