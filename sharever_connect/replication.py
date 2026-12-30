"""Crew save copies: a stopped world's last save, sent once, then fetched on request.

No copy goes out while a world runs (11 Dec, c162810: no background copies during play, no timed retries).
After Save and stop, the world's final verified snapshot is packed (world_handoff) and sent once to the crew
PCs online then (PUSH_WINDOW); after that it is held here for a PC that asks with Start, or sent by hand with
"Send save to…". Packing reads only the snapshot (never ARK's live files) on a thread of its own; one copy is in
flight at most and only the newest package per world is kept. REPLICA_INTERVAL and MIN_GAP below are kept for
the sender's pacing only.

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
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import world_handoff
from .event_log import correlation
from .preparation_io import PrepareError, trouble
from .world_handoff import HandoffError, StaleHandoff

log = logging.getLogger("sharever_connect.replication")

REPLICA_INTERVAL = 10 * 60   # seconds between copies while a world runs (one per timed save)
MIN_GAP = 2 * 60             # at most one copy per this many seconds, even after several Saves
RETRY = 5 * 60
INDEX = "replica.json"
KEEP = 3                     # crew copies kept per world on a receiving PC
PUSH_WINDOW = 10 * 60        # after Save and stop, the crew PCs online then may take the save this long
HOLD_RETRY = 2 * 60          # a held save rejoins the world's network this often when it couldn't (quietly)
NOBODY = "-"                 # an offer to no PC yet: requests from Start widen it
# The normal end of Save and stop when no crew PC took the save within PUSH_WINDOW: nothing failed (F1, 0.4.9).
HELD = "Saved on this PC. Other PCs get it when they press Start."
NOT_SENT = HELD   # kept for callers that know the old name
RESUME_GRACE = 5 * 60   # a PC that was taking the save may pause and resume this long before a send window closes
OFFER_WAIT = 10 * 60         # a save sent with "Send save to…" that no chosen PC began to take stops with a plain error
FINAL_GIVE_UP = 20 * 60   # seconds a final save may keep failing (or stay unreadable) before Connect stops waiting
FINAL_RETRY = 15             # seconds before packing a stopped world's final save again when that failed
FINALS = "final-pending.json"  # worlds that ran here whose final save isn't packed yet: kept across restarts
SEQ_CACHE = 3                # seconds a world's newest snapshot seq is reused (the heartbeat asks often)
# Crew checkpoints (2.14, crew_checkpoints): while a web world runs here with Crash protection on, its newest good
# save goes to the crew PCs this often, as a checkpoint: never the final save, never a change to the stop.
CHECKPOINT_SECONDS = 30 * 60
CHECKPOINT_DIR = "checkpoint"   # under a world's folder: checkpoint packages, apart from its final saves
CHECKPOINT_INDEX = "checkpoint.json"


class NotReady(Exception):
    """Sharever Network didn't start or join the world in time."""


class PackageDamaged(HandoffError):
    """This PC's own package isn't the file it was when it was packed."""


def send_error_text(error):
    """Plain words for a send that failed."""
    if isinstance(error, NotReady):
        return ("Sharever Network didn’t connect in time. Check this PC’s internet connection, then try again. "
                "(code T11)")
    if isinstance(error, HandoffError):
        return f"{error} (code T12)"
    if isinstance(error, OSError):
        return ("Connect couldn’t read the save on this PC. Try again; if it keeps failing, save the world again. "
                "(code T13)")
    return "Sharever Network couldn’t offer the save. Try again in a moment. (code T14)"


def kept_saves(folder, world_id):
    """[(own, host epoch, seq)] of the saves of ``world_id`` this PC keeps as files outside the world's server folder:
    the packages it made itself as host (``folder``/replicas-out, ``own`` True) and the copies from its crew
    (``folder``/replicas). ``folder`` is state/handover. By file names and the index only: no package is opened.
    Raises OSError when a folder that is there can't be read."""
    world_id = str(uuid.UUID(str(world_id)))
    found = []
    mine = Path(folder) / "replicas-out" / world_id
    if mine.is_dir():
        for item in mine.iterdir():
            named = re.fullmatch(rf"{world_id}-e(\d{{1,9}})-s(\d{{1,9}}){re.escape(world_handoff.SUFFIX)}", item.name)
            if named:
                found.append((True, int(named[1]), int(named[2])))
    for copy in ReplicaStore(Path(folder) / "replicas").copies(world_id):
        found.append((False, copy["hostEpoch"], copy["seq"]))
    return found


def pack_error_text(error):
    """Plain words for a save that couldn't be packed."""
    if isinstance(error, PrepareError):
        return str(error)
    if isinstance(error, OSError):
        return trouble(error, "Connect couldn’t read or write the save.")
    return "Connect couldn’t pack the save."


@dataclass
class Seed:
    """A stopped world's last save that this PC keeps offering until a crew PC has it.

    Once a world stops here its host session on Sharever Network ends (sharever.app lets only a running
    world's host announce as host), so the copy is offered from a guest session of the world instead
    (``transport.open_world``), like a crew PC that pulls a save. It stays until sharever.app lists a crew
    copy with the same SHA-256 (``confirmed``), or another PC hosts the world."""

    world_id: str
    path: Path
    sha256: str
    size: int
    saved_at: str | None = None
    state: str = "sending"     # "sending" (being offered) | "sent" (offered) | "held" (asked-for only) | "failed"
    error: str = ""
    opened: bool = False
    next_try: float = 0.0
    to: tuple = ()             # only these device ids may fetch it (chosen, or asked for it with Start)
    names: tuple = ()          # the chosen PCs' names, for the steps
    corr: str = ""             # ties every log line of this seed together (events.jsonl)
    mode: str = "hold"         # "push" (once, at Save and stop) | "manual" (Send save to…) | "hold" (on request)
    everyone: bool = False     # offered to every crew PC that may host (push, or Send save to every PC)
    offered_at: float | None = None
    taken_at: float | None = None   # when a PC was last seen taking the file (a paused download resumes)
    made: float = field(default_factory=time.monotonic)   # a list of worlds read before this says nothing about it
    verified: bool = False     # the package's SHA-256 and size were checked on this PC


@dataclass(frozen=True)
class ReplicaState:
    """What the UI shows about replication of the running world. Plain values only."""

    world: str | None = None          # Sharever world id being replicated
    last_sent: float | None = None    # epoch seconds of the last copy offered to the crew
    seq: int | None = None            # snapshot seq of that copy
    targets: tuple = ()               # crew PCs receiving it, as the network names them
    error: str = ""                   # last failure, "" when fine


class ReplicaSender:
    """Runs on the UI thread; packing and offering run through ``spawn(work, done)``.

    Nothing goes out while a world runs: the final save after it stopped is packed and sent once. Each
    package is also this PC's "latest save" for the world (``latest``), which the heartbeat reports
    so sharever.app knows which crew copy is current (contract 2.7, crewReplicas).
    """

    def __init__(self, engine, transport, folder, spawn, *, interval=REPLICA_INTERVAL, now=time.monotonic,
                 clock=time.time, on_change=lambda state: None):
        self.engine, self.transport, self.folder, self.spawn = engine, transport, Path(folder), spawn
        self.interval, self.now, self.clock, self.on_change = interval, now, clock, on_change
        self.busy = False
        self.sent = {}         # world key -> (seq, monotonic time)
        self.latest = {}       # world id -> {"sha256", "sizeBytes", "hostEpoch", "savedAt"} of its newest package
        self.paths = {}        # world id -> that package's path
        self.finals = {}       # world id -> True: it ran here and its final save isn't packed yet (also on disk, FINALS)
        self.packed = {}       # world id -> (host epoch, snapshot seq) of its newest package here
        self.final_not_before = 0.0
        self.final_trouble = {}   # world id -> monotonic time its final save first failed or couldn't be read
        # world id -> (host epoch, snapshot seq) of the save Save and stop kept ("pre-stop"), packed after the
        # world ran here: the one save the heartbeat marks finalSave (2.12). Dropped when it runs again; on
        # disk with ``finals``, so a restart right after the stop still sends it, and a crash never does.
        self.final_marks = {}
        self.final_since = {}   # world id -> wall-clock time it was first seen running here (on disk too)
        self._seqs = {}        # world key -> (monotonic time, newest snapshot seq)
        self._load_finals()
        self.last_world = None  # key of the web world that ran here last: its final save still goes out
        self.not_before = 0.0
        self.paused = False    # the player turned crew copies off
        self.state = ReplicaState()
        self.recovered = False  # the packages already on disk were read back (after a restart)
        self.reading = False    # they are being read back right now: until then nothing is known about them
        self.back = set()       # keys of worlds the player went back to an earlier save of, until that save is packed
        self.backlog = []       # keys of stopped web worlds hosted here whose last save may not have gone out
        self.seeds = {}         # world id -> Seed: stopped worlds' last saves still on their way to the crew
        self.done = {}          # world id -> sha256 of the last save a crew PC confirmed having
        # world id -> sha256 of such a save that sharever.app's list, read since, no longer counts on any crew PC: "crew
        # has a copy ✓" was true once and isn't said any more (not_there_now). Gone with the next confirmation or send.
        self.lost = {}
        # Whether sharever.app's list names a world (SocialModel.listed_world), and the worlds whose save this PC stopped
        # offering because it doesn't: ready again if the world comes back.
        self.listed = lambda world_id, since=None: None
        self.unlisted = set()
        self.reports = None     # save_reports.SaveReports: sharever.app learns of each package (worlds/snapshots)
        self.log = None         # handover_log.HandoverLog: each step, for the Save handover panel
        # world keys whose newest snapshot is held (it looks damaged): nothing of theirs is packed or seeded
        # until the owner clears it (release), and no older save goes out instead.
        self.held = set()
        # What a leave or a delete must know (save_guard.newest): worlds whose newest save couldn't be packed at the
        # last try, in plain words, and since when a save asked for with ``want`` waits to be packed.
        self.pack_failed = {}   # world id -> why, for the player; gone once a pack works
        self.wanted = {}        # world id -> monotonic time it was first asked for
        # Crew checkpoints (2.14): ``checkpoints()`` is True only while sharever.app takes them. Off, nothing of
        # this runs and every path above is exactly as before.
        self.checkpoints = lambda: False
        self.checkpoint_at = {}      # world key -> monotonic time the 30 minutes to its next checkpoint count from
        self.checkpoint_seq = {}     # world id -> snapshot seq of the last checkpoint sent (never sent twice)
        self.checkpoint_latest = {}  # world id -> fingerprint + "seq" of that checkpoint package
        self._gate_said = None       # what the log last said about the switch

    def _world(self, evidence):
        """(world, running) to copy now, or (None, False)."""
        run = self.engine.run
        running = (run is not None and evidence.process_running is True
                   and evidence.phase.name in ("READY", "PLAYING", "SAVING"))
        if running:
            key = run.world
        elif (run is None and evidence.process_running is not True and evidence.phase.name in ("STOPPED", "CRASHED")
              and (self.last_world is not None or self.backlog)):
            # Saved and stopped (STOPPED comes after the final copy is kept): that save still goes to the crew.
            # After a crash too (CRASHED stays until the next start): its newest save goes out, so the heartbeat
            # says "stopped" with it instead of "stopping" until Connect restarts. finalSave only goes with a
            # "pre-stop" save (a confirmed save at the end), so a crash without one never sends it.
            # After a restart, each stopped web world hosted here gets its last save out once too, so
            # sharever.app learns the latest save and the crew can continue it without starting it here.
            if self.last_world is None:
                self.last_world = self.backlog.pop(0)
            key = self.last_world
        else:
            return None, False
        world = self.engine.worlds.get(key)
        if world is None or not world.studio or not world.managed_epoch:
            if not running:
                self.last_world = None
            return None, False
        retired = getattr(self.engine, "_epoch_retired", None)
        if callable(retired) and retired(str(uuid.UUID(hex=key)), world.managed_epoch):
            if not running:
                self.last_world = None
            return None, False   # another PC hosts it now: never pack or send it again
        if running:
            self.last_world = key
        return world, running

    def tick(self, evidence):
        """Called with the current hosting evidence (UI thread)."""
        if self.busy:
            return
        if not self.recovered:
            self.recover()
            return
        world, running = self._world(evidence)
        if world is None:
            return
        if running:
            self.wanted.pop(str(uuid.UUID(hex=world.key)), None)   # a leave that waited starts anew after this run
            self._mark_final(str(uuid.UUID(hex=world.key)))
            self._checkpoint(world)   # only when sharever.app takes crew checkpoints (2.14); never a final save
            return   # no copies while it runs (0.4.8 final8): its final save is packed, reported and sent at Save and stop
        self.checkpoint_at.pop(world.key, None)   # the next run counts its 30 minutes from its own start
        try:
            from . import world_saves
            items = world_saves.snapshots(world)
        except Exception as error:   # noqa: BLE001
            self.pack_failed[str(uuid.UUID(hex=world.key))] = pack_error_text(error)
            return
        if not items:
            return
        newest = items[-1]
        if newest.held:
            self._hold(world)
            return
        self.held.discard(world.key)
        seq, when = self.sent.get(world.key, (0, None))
        now = self.now()
        # A failed copy waits RETRY while the world runs; the final save after a stop never waits that long.
        if newest.seq <= seq or now < (self.not_before if running else self.final_not_before):
            if not running and newest.seq <= seq:
                self.last_world = None   # the final save is packed already: it goes out as a seed
                world_id = str(uuid.UUID(hex=world.key))
                if self.packed.get(world_id, (0, 0)) >= (world.managed_epoch, newest.seq):
                    self._final_packed(world_id, world, (newest.seq, newest.reason, newest.created_at))
                if not self.paused:
                    self._seed_packed(world_id)
            return
        if running and when is not None and now - when < MIN_GAP:
            return
        world_id = str(uuid.UUID(hex=world.key))
        epoch = world.managed_epoch
        folder = self.folder / world_id
        transport = None if not running else self.transport   # a stopped world's copy goes out as a seed
        self.busy = True

        def work():
            folder.mkdir(parents=True, exist_ok=True)
            travelling = getattr(self.engine, "travelling", None)   # same settings as a handover package
            carried = getattr(self.engine, "travelling_secret", None)
            mods = getattr(self.engine, "travelling_mods", None)
            ini = getattr(self.engine, "travelling_ini", None)
            package = world_handoff.export_package(world, newest, folder, world_id=world_id, host_epoch=epoch,
                                                   play=travelling(world.key) if callable(travelling) else None,
                                                   secret=carried(world.key) if callable(carried) else None,
                                                   mods=mods(world.key) if callable(mods) else None,
                                                   ini_lines=ini(world.key) if callable(ini) else None)
            for item in folder.iterdir():  # newest only
                if item != package.path and item.name.endswith((world_handoff.SUFFIX, ".partial")):
                    item.unlink(missing_ok=True)
            if transport is None:
                return package, None
            try:
                result = transport.offer_file(world_id, str(package.path))
                if not isinstance(result, dict) or result.get("sha256") != package.sha256:
                    raise HandoffError("The shared world copy didn’t match.")
            except Exception as error:
                return package, error
            return package, None

        def done(result, error):
            self.busy = False
            package, offer_error = result if result is not None else (None, None)
            was_final = world_id in self.finals   # it ran here and just stopped (not a backlog world after a restart)
            went_back = package is not None and world.key in self.back
            if package is None:
                self.pack_failed[world_id] = pack_error_text(error)
            else:
                self.pack_failed.pop(world_id, None)
                self.wanted.pop(world_id, None)
                self.latest[world_id] = fingerprint(package)
                self.paths[world_id] = package.path
                self.packed[world_id] = (package.host_epoch, package.seq)
                self.sent[world.key] = (package.seq, self.now())
                self.back.discard(world.key)
                self._note(world_id, "saved", "During play" if running else "Went back" if went_back else "Save and stop",
                           sha256=package.sha256, title=world.title)
                self._note(world_id, "packaged", world_handoff_size(package.size), sha256=package.sha256)
                if running and transport is not None and offer_error is None and error is None:
                    self._note(world_id, "offered", "To every crew PC in the world", sha256=package.sha256)
                self._report(world_id, final=not running)
                if not running and self.packed[world_id] >= (epoch, newest.seq):
                    # the heartbeat may say "stopped" now, with this save
                    self._final_packed(world_id, world, (newest.seq, newest.reason, newest.created_at))
                    self.final_trouble.pop(world_id, None)
                if not running and self.transport is not None and not self.paused:
                    self.seed(world_id, package.path, package.sha256, package.size, package.created_at,
                              push=was_final or went_back, why="Went back" if went_back else "Save and stop")
                    return
            error = error or offer_error
            if error is not None:
                log.warning("Crew copy failed (%s)", type(error).__name__)
                if running:
                    self.not_before = self.now() + RETRY
                else:
                    self.final_not_before = self.now() + FINAL_RETRY
                    self.final_trouble.setdefault(world_id, self.now())
                if package is None:
                    self.sent.pop(world.key, None)
                else:   # packed but not shared: offer the same copy again after the pause
                    self.sent[world.key] = (package.seq - 1, None)
                self._set(ReplicaState(world_id, self.state.last_sent if self.state.world == world_id else None,
                                       self.state.seq if self.state.world == world_id else None, self._targets(world_id),
                                       "Couldn’t share a copy of your world with your crew. Connect tries again."))
                return
            if transport is None:
                return
            self._set(ReplicaState(world_id, self.clock(), package.seq, self._targets(world_id)))

        self.spawn(work, done)

    # Crew checkpoints (2.14): the running world's newest good save, every CHECKPOINT_SECONDS ---------------------

    def _checkpoints_on(self):
        try:
            on = self.checkpoints() is True
        except Exception:   # noqa: BLE001 - a switch never breaks a tick
            on = False
        if on != self._gate_said:
            self._gate_said = on
            log.info("Crew checkpoints: %s", "on" if on else "off (sharever.app doesn't take them yet)")
        return on

    def _checkpoint(self, world):
        """While ``world`` runs: every CHECKPOINT_SECONDS, pack its newest snapshot as a checkpoint and offer it to
        the crew PCs on the world's network, at low priority (never while a stopped world's save is being offered).
        A held newest snapshot is never sent and nothing older goes instead. Crash protection off: nothing."""
        if not self._checkpoints_on() or self.transport is None or self.paused:
            return
        key, now = world.key, self.now()
        if key not in self.checkpoint_at:   # its first look at this run: a save gone back to that no other PC has goes now
            self.checkpoint_at[key] = now - CHECKPOINT_SECONDS if self._unshared_back(world) else now
        since = self.checkpoint_at[key]
        if now - since < CHECKPOINT_SECONDS:
            return
        if any(seed.state == "sending" for seed in self.seeds.values()):
            return   # low priority: a stopped world's save goes first
        self.checkpoint_at[key] = now
        world_id = str(uuid.UUID(hex=key))
        epoch = world.managed_epoch
        folder = self.folder / world_id / CHECKPOINT_DIR
        already = self.checkpoint_seq.get(world_id, 0)
        protection = getattr(self.engine, "crash_protection", None)
        transport = self.transport
        self.busy = True

        def work():
            if callable(protection) and protection(key) is False:
                return "off", None
            from . import world_saves
            items = world_saves.snapshots(world)
            if not items:
                return "none", None
            newest = items[-1]
            if newest.held:
                return "held", None
            if newest.seq <= already:
                return "same", None
            folder.mkdir(parents=True, exist_ok=True)
            travelling = getattr(self.engine, "travelling", None)
            carried = getattr(self.engine, "travelling_secret", None)
            mods = getattr(self.engine, "travelling_mods", None)
            ini = getattr(self.engine, "travelling_ini", None)
            package = world_handoff.export_package(world, newest, folder, world_id=world_id, host_epoch=epoch,
                                                   play=travelling(key) if callable(travelling) else None,
                                                   secret=carried(key) if callable(carried) else None,
                                                   mods=mods(key) if callable(mods) else None,
                                                   ini_lines=ini(key) if callable(ini) else None, kind="checkpoint")
            for item in folder.iterdir():   # the newest checkpoint only
                if item != package.path and item.name.endswith((world_handoff.SUFFIX, ".partial")):
                    item.unlink(missing_ok=True)
            result = transport.offer_file(world_id, str(package.path))
            if not isinstance(result, dict) or result.get("sha256") != package.sha256:
                raise HandoffError("The shared world copy didn’t match.")
            return "sent", package

        def done(result, error):
            self.busy = False
            if error is not None:
                log.warning("Crew checkpoint not sent (%s); Connect tries again in a few minutes", type(error).__name__)
                self.checkpoint_at[key] = self.now() - CHECKPOINT_SECONDS + RETRY
                return
            state, package = result
            if state == "held":
                log.warning("Crew checkpoint skipped: the newest save looks damaged and is held (code D8)")
            elif state == "sent":
                self.checkpoint_seq[world_id] = package.seq
                self.checkpoint_latest[world_id] = {**fingerprint(package), "seq": package.seq}
                log.info("Crew checkpoint sent to the crew PCs (%d MB)", max(1, round(package.size / 2**20)))
                if self.reports is not None:
                    try:
                        self.reports.source(world_id, fingerprint(package), kind="checkpoint", seq=package.seq)
                    except Exception:   # noqa: BLE001
                        log.exception("A checkpoint report couldn’t be queued")

        self.spawn(work, done)

    def _unshared_back(self, world):
        """True when ``world`` runs from a save the player went back to that wasn't packed for the crew before the start.
        Should this PC go off now, the crew would go on from the save the player left."""
        seq = getattr(self.engine, "put_back", {}).get(world.key)
        return type(seq) is int and self.packed.get(str(uuid.UUID(hex=world.key)), (0, 0))[1] < seq

    def _hold(self, world):
        """The world's newest snapshot is held: pack nothing, seed nothing, mark no final save. Its stop
        doesn't wait for it either (``finals``), so sharever.app isn't told "stopping" for good."""
        world_id = str(uuid.UUID(hex=world.key))
        if world.key not in self.held:
            log.warning("Crew copy held: the newest save looks damaged (code D8)")
        self.held.add(world.key)
        self.last_world = None
        self._clear_final(world_id)

    def release(self, world_key):
        """A held copy of ``world_key`` was cleared ("It's fine, share it"): pack it at the next tick."""
        self.held.discard(world_key)
        self._seqs.pop(world_key, None)
        if world_key != self.last_world and world_key not in self.backlog:
            self.backlog.append(world_key)

    def went_back(self, world_key):
        """The player went back to an earlier save of the stopped ``world_key``: that save goes to the crew like the last
        one of a Save and stop (packed at the next tick, reported, offered once to the PCs online). Without this the crew
        kept the undone save as the newest one, and a start on their PC brought it back for everybody (29 Dec)."""
        self.back.add(world_key)
        self.release(world_key)

    def unsent(self, world_id):
        """True while the newest save of a stopped world this PC hosted last isn't packed yet, so neither sharever.app
        nor the crew knows of it (a save gone back to a moment ago). Reads names and manifests only."""
        world_id = str(world_id).lower()
        world = self.engine.worlds.get(uuid.UUID(world_id).hex)
        if (not self.recovered or world is None or not getattr(world, "studio", False)
                or not getattr(world, "managed_epoch", None) or getattr(self.engine, "run", None) is not None):
            return False
        retired = getattr(self.engine, "_epoch_retired", None)
        if world.key in self.held or callable(retired) and retired(world_id, world.managed_epoch):
            return False
        newest = self._newest_seq(world)
        packed = self.packed.get(world_id)
        return bool(newest and packed and packed[0] == world.managed_epoch and packed[1] < newest)

    def newer_than(self, world_id, latest):
        """This PC's own last save of ``world_id`` when it is newer than ``latest``, the one sharever.app names, else None.
        Within one host epoch every save comes from one PC, and this one keeps only its newest package: another save of
        the same epoch is an older one of this PC (sharever.app hasn't taken the newer report yet)."""
        world_id = str(world_id).lower()
        mine = self.latest.get(world_id)
        world = self.engine.worlds.get(uuid.UUID(world_id).hex)
        if (not isinstance(latest, dict) or not latest.get("sha256") or mine is None or world is None
                or str(latest["sha256"]).lower() == mine.get("sha256")
                or not mine.get("hostEpoch") or latest.get("hostEpoch") != mine["hostEpoch"]
                or getattr(world, "managed_epoch", None) != mine["hostEpoch"]
                or world.key in self.held
                or self.packed.get(world_id) != (mine["hostEpoch"], self._newest_seq(world))):
            return None
        return mine if self.package_for(world_id, mine["sha256"]) is not None else None

    def want(self, world_id, again=False):
        """A leave or a delete waits for ``world_id``'s newest save to be packed (save_guard): queue it like the
        backlog after a restart, so a save made while the world was stopped (Go back to this save) goes out too.
        ``again``: its package here is gone, damaged or from an older host epoch, so pack that save anew. No disk
        work here; tick packs it when no world runs. False when the world isn't on this PC."""
        world_id = str(world_id).lower()
        key = uuid.UUID(world_id).hex
        if key not in self.engine.worlds:
            return False
        if again:
            self.sent.pop(key, None)
        if key != self.last_world and key not in self.backlog:
            self.backlog.append(key)
        if getattr(self.engine, "run", None) is not None:
            self.wanted[world_id] = self.now()   # another world runs: its wait counts from when that one stops
        else:
            self.wanted.setdefault(world_id, self.now())
        return True

    def transferring(self, world_id):
        """True while a PC fetches ``world_id``'s save from this one right now (a slow upload isn't a failed one)."""
        seed = self.sending(world_id)
        return seed is not None and self._taking(seed)

    # Seeds: a stopped world's last save, offered until a crew PC has it ---------------------------

    def seed(self, world_id, path, sha256, size, saved_at=None, *, push=True, why="Save and stop"):
        """A stopped world's last save, kept ready on this PC (Seed). ``push``: right after Save and stop it is
        offered once to every crew PC that may host and is online now (PUSH_WINDOW); otherwise (after a
        restart) this PC only holds it and sends it to a crew PC that asks for it with Start. Replaces an
        older seed of the world."""
        world_id = str(world_id).lower()
        current = self.seeds.get(world_id)
        if current is not None and current.sha256 == sha256:
            return
        if current is not None:
            self._unseed(current)
        push = push and self.done.get(world_id) != sha256
        seed = Seed(world_id, Path(path), sha256, size, saved_at, corr=uuid.uuid4().hex,
                    mode="push" if push else "hold", everyone=push,
                    state="sending" if push else "held")   # a held save isn't being sent: never "connecting…"
        self.seeds[world_id] = seed
        if seed.mode == "push" and self.log is not None:
            begin = getattr(self.log, "begin", None)
            if callable(begin):
                begin(world_id, "host", sha256)
            self._note(world_id, "saved", why, sha256=sha256)
            self._note(world_id, "packaged", world_handoff_size(size), sha256=sha256)
        with correlation(seed.corr, world=world_id):
            log.info("Save %s kept ready (%s)", sha256[:12], "one send to the crew PCs online now"
                     if seed.mode == "push" else "sent when a crew PC asks")
        self._report(world_id, final=True)
        self._seed_changed()

    def _note(self, world_id, step, detail="", **extra):
        if self.log is not None:
            try:
                self.log.note(world_id, step, detail, side="host", **extra)
            except Exception:   # noqa: BLE001  the panel never stops a copy
                log.exception("A handover step couldn’t be noted")

    def send_now(self, world_id):
        """Send this PC's newest save of ``world_id`` to every crew PC that may host it, now (Try again after
        the send at Save and stop failed). False when there is nothing to send."""
        return self.send_to(world_id, ()) == ""

    def sending(self, world_id):
        """The send under way for ``world_id`` (a Seed being offered or offered), or None."""
        seed = self.seeds.get(str(world_id).lower())
        return seed if seed is not None and seed.state in ("sending", "sent") else None

    def send_to(self, world_id, device_ids, names=()):
        """"Send save to…": offer this PC's newest save of ``world_id`` to the chosen PCs (every crew PC that may
        host it when ``device_ids`` is empty). Returns "" when it started, else why it couldn't, in plain words.

        One send per world at a time. The package is checked (SHA-256 and size) before it is offered, and the
        receiving PC checks it again before it keeps it; it never takes it over a newer save of its own."""
        world_id = str(world_id).lower()
        if self.transport is None:
            return "Sharever Network isn’t available on this PC."
        if self.sending(world_id) is not None:
            return "This save is being sent already. Cancel that first, or wait until it’s done."
        latest = self.latest.get(world_id)
        path = self.package_for(world_id, (latest or {}).get("sha256"))
        if latest is None or path is None:
            return "There’s no save of this world on this PC to send."
        if self._gone(world_id):
            return "Another PC hosts this world now, so this save is out of date."
        current = self.seeds.pop(world_id, None)
        if current is not None:
            self._unseed(current)
        to = tuple(dict.fromkeys(str(d) for d in device_ids))[:16]
        seed = Seed(world_id, Path(path), latest["sha256"], latest["sizeBytes"], latest.get("savedAt"),
                    to=to, names=tuple(str(n) for n in names)[:16], corr=uuid.uuid4().hex, mode="manual",
                    everyone=not to)
        self.done.pop(world_id, None)
        self.lost.pop(world_id, None)
        self.seeds[world_id] = seed
        if self.log is not None:
            begin = getattr(self.log, "begin", None)
            if callable(begin):
                begin(world_id, "host", seed.sha256)
        with correlation(seed.corr, world=world_id):
            log.info("Send save started by the player: save %s, %d bytes, to %s", seed.sha256[:12], seed.size,
                     f"{len(seed.to)} chosen PC(s)" if seed.to else "every crew PC that may host")
        self._note(world_id, "saved", "", sha256=seed.sha256)
        self._note(world_id, "packaged", world_handoff_size(seed.size), sha256=seed.sha256)
        self._report(world_id, final=True)
        self._seed_changed()
        return ""

    def cancel_send(self, world_id):
        """Stop a send at once: nothing more leaves this PC. The save stays here, ready for a crew PC that asks
        with Start. True when a send was under way."""
        world_id = str(world_id).lower()
        seed = self.seeds.get(world_id)
        if seed is None or seed.state not in ("sending", "sent"):
            return False
        self._unseed(seed)
        with correlation(seed.corr, world=world_id):
            log.info("Send save cancelled by the player")
        self._note(world_id, "failed", "Cancelled. Nothing more is sent. (code T18)", sha256=seed.sha256)
        self.seeds[world_id] = Seed(world_id, seed.path, seed.sha256, seed.size, seed.saved_at,
                                    corr=uuid.uuid4().hex, mode="hold", state="held", next_try=self.now() + HOLD_RETRY)
        self._seed_changed()
        return True

    def retry_send(self, world_id):
        """Try again: the same save to the same PCs. "" when it started, else why not."""
        world_id = str(world_id).lower()
        seed = self.seeds.get(world_id)
        if seed is not None and seed.mode == "manual" and seed.state == "failed":
            to, names = seed.to, seed.names
            self.seeds.pop(world_id, None)
            return self.send_to(world_id, to, names)
        return self.send_to(world_id, ())

    def _report(self, world_id, final):
        """Queue the world's newest package for sharever.app (role "source"): only then do crew PCs see it.
        While sharever.app takes crew checkpoints (2.14) the report also names the package's snapshot seq."""
        latest = self.latest.get(world_id)
        if self.reports is not None and latest is not None:
            try:
                packed = self.packed.get(world_id)
                if packed and packed[0] == latest.get("hostEpoch") and self._checkpoints_quiet():
                    self.reports.source(world_id, latest, final=final, seq=packed[1])
                    return
                self.reports.source(world_id, latest, final=final)
            except Exception:   # noqa: BLE001
                log.exception("A save report couldn’t be queued")

    def _checkpoints_quiet(self):
        try:
            return self.checkpoints() is True
        except Exception:   # noqa: BLE001
            return False

    def confirmed(self, world_id, sha256, theirs=False):
        """sharever.app lists a crew copy with this SHA-256: a crew PC has the save. This PC keeps holding it (a
        third PC may still ask for it with Start) until another PC hosts the world. ``theirs``: that PC is known to
        be someone else's, not another PC of this account (save_guard.confirmation)."""
        world_id = str(world_id).lower()
        seed = self.seeds.get(world_id)
        if sha256 and (self.latest.get(world_id) or {}).get("sha256") == sha256:
            if self.done.get(world_id) != sha256 or self.lost.get(world_id) == sha256:
                self._note(world_id, "confirmed", "A crew PC checked it and can host from it", sha256=sha256)
            keep = getattr(self.log, "keep_confirmed", None)
            if callable(keep):
                keep(world_id, sha256, theirs is True)
        self.done[world_id] = sha256
        self.lost.pop(world_id, None)
        if seed is not None and seed.sha256 != sha256 and sha256 is not None:
            return
        if seed is not None and seed.state in ("sent", "failed") and seed.mode != "hold":
            seed.mode, seed.everyone, seed.to, seed.names = "hold", False, (), ()
            seed.state = "sending" if seed.opened else "held"   # narrow the offer to nobody: requests only
        self._seed_changed()

    def not_there_now(self, world_id, sha256):
        """sharever.app's list, read just now, no longer counts a crew PC as having this confirmed save: that PC left
        the world, was removed, or has another save since. Only what Connect says changes ("crew has a copy ✓" was true
        once): nothing is sent, and the crew gets the save with Start or Send save to…, as any held one. True when this
        is news."""
        world_id = str(world_id).lower()
        if not sha256 or self.done.get(world_id) != sha256 or self.lost.get(world_id) == sha256:
            return False
        self.lost[world_id] = sha256
        log.info("No crew PC is listed with the last save of %s any more", world_id)
        self._seed_changed()
        return True

    def drop(self, world_id, left=False):
        """Another PC hosts the world now: its old save isn't needed anymore. ``left``: the world was deleted or this
        account isn't in it any more, so its network is left at once (sharever.app only refuses this PC there)."""
        seed = self.seeds.pop(str(world_id).lower(), None)
        if seed is not None:
            self._unseed(seed, left)
            self._seed_changed()

    def forget(self, world_id):
        """Delete forever: nothing of the world is offered, reported or waited for any more. Its files are the caller's
        (save_tools.forget_saves)."""
        world_id = str(world_id).lower()
        self.drop(world_id, left=True)
        for known in (self.latest, self.paths, self.packed, self.done, self.lost):
            known.pop(world_id, None)
        key = uuid.UUID(world_id).hex
        self.sent.pop(key, None)
        self.backlog = [item for item in self.backlog if item != key]
        self._clear_final(world_id)
        self._seed_changed()

    def copy_state(self, world_id):
        """("sending" | "sent" | "held" | "failed" | "confirmed" | "lost", text) of a stopped world's last save, or
        (None, "") when this PC holds none. Text: who it goes to, or the plain reason it stopped. "confirmed": a crew
        PC had it at sharever.app's last answer in this run of Connect; "lost": it had, and a later answer says that
        none has now."""
        world_id = str(world_id).lower()
        seed = self.seeds.get(world_id)
        latest = self.latest.get(world_id)
        if latest is not None and self.done.get(world_id) == latest.get("sha256"):
            if self.lost.get(world_id) == latest.get("sha256"):
                return "lost", ""
            return "confirmed", ""    # a crew PC has it (a send started later clears this)
        if seed is not None and seed.state in ("sending", "sent", "failed"):
            return seed.state, seed.error
        if seed is not None:
            return "held", ""
        return None, ""

    def seed_tick(self, running_world=None):
        """Drive each seed (UI thread; network work through ``spawn``, one at a time).

        Nothing is retried on a timer: a send happens at Save and stop (once), with Send save to…, or when a
        crew PC asks for the save with Start. A seed only rejoins the world's network quietly so that
        such a request can reach it (HOLD_RETRY)."""
        self._drop_gone(running_world)
        if self.busy or self.transport is None:
            return
        now = self.now()
        for world_id, seed in list(self.seeds.items()):
            if running_world is not None and running_world == uuid.UUID(world_id).hex:
                self.drop(world_id)   # it runs here again: the host session offers its copies
                continue
            if not seed.path.is_file():
                self.seeds.pop(world_id, None)
                self._unseed(seed)
                self._seed_changed()
                continue
            if seed.state == "sent" and not self._sent_tick(seed, now):
                continue
            joined = getattr(self.transport, "joined", None)
            if seed.opened and seed.state == "held" and callable(joined) and not joined(seed.world_id):
                seed.opened, seed.next_try = False, now   # its held turn ended: rejoin at the next turn
            if seed.state in ("sent", "held", "failed") and seed.opened and self._asked(seed):
                pass   # a crew PC asked for it with Start: offer it to that PC too (below)
            elif (seed.state in ("held", "failed") and seed.mode in ("hold", "manual") and not seed.opened
                  and now >= seed.next_try):
                pass   # rejoin quietly so a request can reach this PC
            elif seed.state != "sending":
                continue
            self._offer(seed)
            return   # one at a time

    def _drop_gone(self, running_world):
        """Nobody needs a save from here when another PC took the world over, it was deleted, or this account isn't
        in it any more: not offered, and sharever.app isn't asked who has it. The save itself stays on this PC."""
        for world_id, seed in list(self.seeds.items()):
            if self._gone(world_id):
                self.drop(world_id, left=self._deleted(world_id))
            elif self.listed(world_id, seed.made) is False:
                self.unlisted.add(world_id)
                self.drop(world_id, left=True)
        for world_id in [world_id for world_id in self.unlisted if self.listed(world_id) is True]:
            self.unlisted.discard(world_id)   # it came back
            if world_id not in self.seeds and running_world != uuid.UUID(world_id).hex:
                self._seed_packed(world_id)

    def _sent_tick(self, seed, now):
        """An offered seed: end the push window or a manual send's wait. True when it must be offered anew."""
        if self._taking(seed):
            seed.taken_at = now
            return True   # a PC takes it now: requests may still widen it
        if seed.taken_at is not None and now - seed.taken_at <= RESUME_GRACE and not self._delivered(seed):
            return True   # a download paused midway: keep serving it so it resumes (F6, 0.4.9)
        window = PUSH_WINDOW if seed.mode == "push" else OFFER_WAIT
        if seed.offered_at is None or now - seed.offered_at <= window:
            return True
        delivered = self._delivered(seed)
        if seed.mode == "manual" and not delivered and seed.to:
            self._fail(seed, "None of the chosen PCs took the save. Make sure Sharever Connect is open on them, "
                             "then try again. (code T17)")
            return False
        with correlation(seed.corr, world=seed.world_id):
            log.info("Send window over (%s): the save is now sent only to a crew PC that asks for it",
                     "delivered" if delivered else "nobody took it")
        if seed.mode == "push" and not delivered:
            self._note(seed.world_id, "held", HELD, sha256=seed.sha256)   # calm: no toast, no red step
        seed.mode, seed.everyone, seed.to, seed.names = "hold", False, (), ()
        seed.state = "sending"   # offer it anew to nobody: requests only
        return True

    def _offer(self, seed):
        self.busy = True
        transport = self.transport
        asked = self._asked(seed)
        if seed.state == "failed":
            # A failed send is never tried again on its own: it only rejoins for requests (F5, 0.4.9).
            if asked:   # a crew PC asked with Start: it gets the save, as any held one
                seed.mode, seed.everyone, seed.to, seed.names = "hold", False, (), ()
            to = list(asked) or [NOBODY]
            if asked:
                seed.to = tuple(asked)
        else:
            if asked:
                seed.to = tuple(dict.fromkeys((*seed.to, *asked)))[:16]
            to = None if seed.everyone else (list(seed.to) or [NOBODY])

        def work():
            with correlation(seed.corr, world=seed.world_id):
                return offer()

        def offer():
            opened = getattr(transport, "open_world", None)
            held = to == [NOBODY]
            try:
                joined = opened(seed.world_id, held=True) if callable(opened) and held else (
                    opened(seed.world_id) if callable(opened) else True)
            except TypeError:   # a transport without held sessions
                joined = opened(seed.world_id)
            if joined is False:
                visiting = getattr(transport, "visiting", None)
                if held and not (callable(visiting) and visiting()):
                    return "turn"   # its turn comes: other held saves use the free slots right now
                return "waiting" if not callable(visiting) or visiting() else "busy"
            seed.opened = True
            ready = getattr(transport, "wait_ready", None)
            if callable(ready):
                # Sharever Network starts and joins the world first: an offer made before that failed at once
                # (0.4.8: "couldn't offer" right after every network restart).
                answer = ready(seed.world_id, cancelled=lambda: self.seeds.get(seed.world_id) is not seed)
                if answer == "cancelled":
                    return "cancelled"
                if answer != "ready":
                    raise NotReady()
            if not seed.verified:
                digest, length = world_handoff.file_digest(seed.path)
                if digest != seed.sha256 or length != seed.size:
                    raise PackageDamaged("The save on this PC changed or is damaged. Connect tries again.")
                seed.verified = True
                log.info("Send save: package checked, SHA-256 and size match")
            if to is None:
                result = transport.offer_file(seed.world_id, str(seed.path))
            else:
                result = transport.offer_file(seed.world_id, str(seed.path), to=to)
            if not isinstance(result, dict) or result.get("sha256") != seed.sha256:
                raise HandoffError("The shared world copy didn’t match.")
            log.info("Save %s offered to %s", seed.sha256[:12], "every crew PC that may host" if to is None else
                     ("nobody until a crew PC asks" if to == [NOBODY] else f"{len(to)} PC(s)"))
            return "offered"

        def done(state, error):
            self.busy = False
            if self.seeds.get(seed.world_id) is not seed or state == "cancelled":
                return
            if error is not None:
                with correlation(seed.corr, world=seed.world_id):
                    log.warning("Save offer failed (%s: %s)", type(error).__name__, str(error)[:200])
                if isinstance(error, PackageDamaged):
                    self._set_aside(seed)
                visiting = getattr(transport, "visiting", None)
                if isinstance(error, NotReady) and callable(visiting) and visiting():
                    state, error = "waiting", None   # a visit began meanwhile: say so, not T11 (F7, 0.4.9)
                else:
                    self._not_offered(seed, send_error_text(error))
                    return
            if state == "turn":
                seed.opened = False
                seed.next_try = self.now() + 15   # quietly: it rejoins when its turn comes
                return
            if state in ("waiting", "busy"):
                self._not_offered(seed, "This PC is visiting another world. Leave it, then send the save. (code T15)"
                                  if state == "waiting" else
                                  "Sharever Network is busy with other worlds right now. Try again in a minute. "
                                  "(code T16)")
                return
            if to == [NOBODY]:
                if seed.state != "failed":   # a failed send keeps its words and Try again while it holds
                    seed.state = "held"
            else:
                first = seed.offered_at is None
                seed.state, seed.error = "sent", ""
                if first:
                    seed.offered_at = self.now()
                    self._note(seed.world_id, "reported", "", sha256=seed.sha256)
                if asked:
                    self._note(seed.world_id, "offered", "Asked for with Start on a crew PC", sha256=seed.sha256)
                elif first:
                    self._note(seed.world_id, "offered", ("To " + ", ".join(seed.names)) if seed.names else
                               "To the crew PCs online now", sha256=seed.sha256, names=seed.names)
            self._seed_changed()

        self.spawn(work, done)

    def _set_aside(self, seed):
        """The package isn't the file that was packed: it is kept beside the good ones under another name, never
        sent, and the world's newest save is packed again."""
        try:
            os.replace(seed.path, seed.path.with_name("damaged-package.bak"))
        except OSError:
            log.warning("A damaged save package couldn’t be set aside")
        self.pack_failed.pop(seed.world_id, None)
        self.want(seed.world_id, again=True)

    def _not_offered(self, seed, reason):
        """The offer didn't go out. A send (Send save to…) stops with ``reason`` and Try again. The one send at
        Save and stop ends with NOT_SENT. A held save only rejoins later, quietly (HOLD_RETRY)."""
        seed.opened = False
        if seed.mode == "manual":
            self._fail(seed, reason)
            return
        if seed.mode == "push":
            seed.mode, seed.everyone, seed.state = "hold", False, "held"
            self._note(seed.world_id, "held", HELD, sha256=seed.sha256)
            with correlation(seed.corr, world=seed.world_id):
                log.info("Holding the save: couldn't offer it now (%s). Crew PCs get it with Start.", reason)
        elif seed.state == "sending":
            seed.state = "held"
            with correlation(seed.corr, world=seed.world_id):
                log.info("Holding the save: couldn't join the world's network now (%s). Trying again later.", reason)
        seed.next_try = self.now() + HOLD_RETRY
        self._seed_changed()

    def _asked(self, seed):
        """Device ids of crew PCs that asked for this seed's save (Start pressed there) and don't have it offered."""
        reader = getattr(self.transport, "requests", None)
        if not callable(reader) or seed.everyone:
            return ()
        try:
            items = reader() or []
        except Exception:   # noqa: BLE001
            return ()
        return tuple(item["deviceId"] for item in items if str(item.get("sha256") or "").lower() == seed.sha256
                     and seed.world_id in (item.get("worlds") or []) and item["deviceId"] not in seed.to)[:16]

    def _fail(self, seed, text):
        """A send stopped: plain words, Try again in the panel, nothing retried on its own. The save stays
        held: the PC rejoins quietly (HOLD_RETRY), so a crew PC can still ask for it with Start (F5, 0.4.9)."""
        seed.state, seed.error, seed.next_try = "failed", text, self.now() + HOLD_RETRY
        seed.opened = False
        with correlation(seed.corr, world=seed.world_id):
            log.info("Send save failed: %s", text)
        self._note(seed.world_id, "failed", text, sha256=seed.sha256)
        self._seed_changed()

    def _transfers_of(self, seed):
        try:
            transfers = self.transport.status().get("transfers") or []
        except Exception:   # noqa: BLE001
            return []
        return [item for item in transfers if isinstance(item, dict) and item.get("direction") == "send"
                and str(item.get("sha256") or "").lower() == seed.sha256]

    def _taking(self, seed):
        """True while a PC fetches the seed's file through Sharever Network now."""
        return any(item.get("state") == "sending" for item in self._transfers_of(seed))

    def _delivered(self, seed):
        return any(type(item.get("timesServed")) is int and item["timesServed"] >= 1 for item in self._transfers_of(seed))

    def _gone(self, world_id):
        """True when another PC hosts ``world_id`` now (this PC's epoch is retired) or the site deleted it."""
        latest = self.latest.get(world_id) or {}
        retired = getattr(self.engine, "_epoch_retired", None)
        try:
            return bool((callable(retired) and latest.get("hostEpoch") and retired(world_id, latest["hostEpoch"]))
                        or self._deleted(world_id))
        except Exception:   # noqa: BLE001
            return False

    def _deleted(self, world_id):
        deleted = getattr(self.engine, "web_deleted", None)
        try:
            return callable(deleted) and deleted(world_id) is True
        except Exception:   # noqa: BLE001
            return False

    def _seed_packed(self, world_id):
        """Seed the package already packed for ``world_id`` (its newest), when there is one."""
        latest = self.latest.get(world_id)
        if latest is None or self.transport is None or self.done.get(world_id) == latest["sha256"]:
            return
        try:
            packages = sorted((self.folder / world_id).glob("*" + world_handoff.SUFFIX))
        except OSError:
            return
        for path in packages:
            try:
                if path.stat().st_size == latest["sizeBytes"]:
                    self.seed(world_id, path, latest["sha256"], latest["sizeBytes"], latest.get("savedAt"), push=False)
                    return
            except OSError:
                continue

    def _unseed(self, seed, left=False):
        if not seed.opened or self.transport is None:
            return
        closed = (getattr(self.transport, "leave_world", None) if left else None) or getattr(
            self.transport, "close_world", None)
        cancel = getattr(self.transport, "cancel_transfer", None)
        try:
            if callable(cancel):
                cancel(seed.sha256)
            if callable(closed):
                closed(seed.world_id)
        except Exception:
            log.warning("Sharever Network kept a copy session open")

    def _seed_changed(self):
        try:
            self.on_change(self.state)
        except Exception:
            log.exception("Replica state could not be shown")

    def recover(self):
        """Read back the newest package of each world from disk (on a thread): after Connect restarts,
        the heartbeat reports the latest save again and no copy is packed twice. Then queue every
        stopped web world hosted here, so a last save that never went out still does."""
        self.recovered = True
        self.reading = True
        self.busy = True
        folder = self.folder
        worlds = dict(self.engine.worlds)

        def held_now(key):
            """True when ``key``'s newest snapshot is held (read on the thread)."""
            world = worlds.get(key)
            if world is None:
                return False
            try:
                from . import world_saves
                items = world_saves.snapshots(world)
            except Exception:   # noqa: BLE001
                return False
            return bool(items) and items[-1].held

        def work():
            found = {}
            try:
                folders = [item for item in folder.iterdir() if item.is_dir()] if folder.is_dir() else []
            except OSError:
                folders = []
            for world_folder in folders[:64]:
                packages = []
                for item in world_folder.glob("*" + world_handoff.SUFFIX):
                    try:
                        _, epoch, seq = item.name[:-len(world_handoff.SUFFIX)].rsplit("-", 2)
                        packages.append((int(epoch.lstrip("e")), int(seq.lstrip("s")), item))
                    except ValueError:
                        continue
                for _, _, path in sorted(packages, reverse=True)[:1]:
                    try:
                        package = world_handoff.read_package(path)
                    except HandoffError:
                        continue
                    if package.world_id == world_folder.name.lower() and package.kind != "checkpoint":
                        found[package.world_id] = package   # checkpoints (their own folder) are never read back
            return {world_id: (package, held_now(package.key)) for world_id, package in found.items()}

        def done(found, error):
            self.busy = self.reading = False
            if error is not None:
                log.warning("Crew copies on disk couldn’t be read (%s)", type(error).__name__)
            held = {package.key for package, hold in (found or {}).values() if hold}
            found = {world_id: package for world_id, (package, _) in (found or {}).items()}
            self.held |= held
            for world_id, package in found.items():
                if world_id not in self.latest:
                    self.latest[world_id] = fingerprint(package)
                    self.paths[world_id] = package.path
                    self.packed[world_id] = (package.host_epoch, package.seq)
                key = package.key
                if self.sent.get(key, (0, None))[0] < package.seq:
                    self.sent[key] = (package.seq, None)
            running = getattr(self.engine.run, "world", None)
            pending = {uuid.UUID(world_id).hex for world_id in self.finals}
            self.backlog = [key for key, world in sorted(self.engine.worlds.items(), key=lambda item: (
                                item[0] not in pending, item[0]))   # a final save still to pack goes first
                            if key != running and getattr(world, "studio", False) and getattr(world, "managed_epoch", None)
                            ][:32]
            # A stopped world's last save that may never have reached the crew (Connect was closed while it
            # went out): offer it again until sharever.app lists a crew copy of it.
            retired = getattr(self.engine, "_epoch_retired", None)
            for world_id, package in found.items():
                world = self.engine.worlds.get(package.key)
                if (world is None or package.key == running or package.key in held or not getattr(world, "studio", False)
                        or getattr(world, "managed_epoch", None) != package.host_epoch
                        or (callable(retired) and retired(world_id, package.host_epoch))):
                    continue
                self.seed(world_id, package.path, package.sha256, package.size, package.created_at, push=False)

        self.spawn(work, done)

    def final_pending(self, world_id):
        """True while a world that ran here has stopped but its newest snapshot isn't packed yet: until then
        sharever.app hears "stopping", never "stopped" with an older save. Read from disk, so it holds after
        Connect restarts (quit, update, Windows shutdown, crash) too, and it never gives up on a timer."""
        world_id = str(world_id).lower()
        if world_id not in self.finals:
            return False
        key = uuid.UUID(world_id).hex
        run = getattr(self.engine, "run", None)
        if run is not None and getattr(run, "world", None) == key:
            return False   # it still runs: the process state says so itself
        world = self.engine.worlds.get(key)
        retired = getattr(self.engine, "_epoch_retired", None)
        deleted = getattr(self.engine, "web_deleted", None)
        try:
            gone = (world is None or not getattr(world, "managed_epoch", None)
                    or (callable(retired) and retired(world_id, world.managed_epoch))
                    or (callable(deleted) and deleted(world_id) is True))
        except Exception:   # noqa: BLE001
            gone = False
        if gone:
            self._clear_final(world_id)   # another PC hosts it now, or it was deleted: nothing to wait for
            return False
        newest = self._newest_seq(world)
        if newest is None:
            # Its snapshots can't be read right now: wait rather than report an older save, but not for good.
            return not self._final_gave_up(world_id)
        if newest == 0 or self.packed.get(world_id, (0, 0)) >= (world.managed_epoch, newest):
            if self.recovered and not self.busy:
                self._final_packed(world_id, world)
            return newest != 0 and world_id not in self.latest
        if self.recovered and key != self.last_world and key not in self.backlog:
            self.backlog.append(key)   # e.g. restored while stopped: pack it, so "stopped" can go out
        if world_id in self.final_trouble and self._final_gave_up(world_id):
            return False
        return True

    def _final_gave_up(self, world_id):
        """A final save that keeps failing (disk full, a snapshot that can't be read) for FINAL_GIVE_UP: Connect
        stops waiting, so sharever.app hears "stopped" with the last save that went out, and says so on
        screen (0.4.8: it said "stopping" for good, and crew PCs waited for ever)."""
        first = self.final_trouble.setdefault(world_id, self.now())
        if self.now() - first < FINAL_GIVE_UP:
            return False
        self.final_trouble.pop(world_id, None)
        self._clear_final(world_id)
        self._set(ReplicaState(world_id, self.state.last_sent if self.state.world == world_id else None,
                               self.state.seq if self.state.world == world_id else None, self._targets(world_id),
                               "Connect couldn’t send this world’s last save to your crew. They go on from the one "
                               "before. Check free space on this PC."))
        return True
    def final_ready(self, world_id, epoch):
        """True when this PC's reported latest save of ``world_id`` is its newest snapshot at host epoch
        ``epoch``: the final save after a stop (contract 2.12, finalSave)."""
        world_id = str(world_id).lower()
        world = self.engine.worlds.get(uuid.UUID(world_id).hex)
        latest = self.latest.get(world_id)
        if world is None or latest is None or latest.get("hostEpoch") != epoch or self.final_pending(world_id):
            return False
        newest = self._newest_seq(world)
        # Only the save Save and stop kept, packed after the world ran here: never one after a crash (its newest
        # save is from during play), nor an older save the world ran on from again.
        return (bool(newest) and self.packed.get(world_id) == (epoch, newest)
                and self.final_marks.get(world_id) == (epoch, newest))

    def _final_packed(self, world_id, world, newest=None):
        """The newest save of a world that ran here is packed: its stop waits no more (``finals``). When that save
        is the one Save and stop kept ("pre-stop"), it is the world's final save (``final_marks``)."""
        if world_id in self.finals:
            seq, reason, created = newest if newest is not None else self._newest(world)
            packed = self.packed.get(world_id)
            since = self.final_since.get(world_id)
            try:
                made = datetime.fromisoformat(str(created).replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                made = None
            # Kept by Save and stop after this run began: an older "pre-stop" (the run before, then a crash
            # with no save) never counts.
            if (reason == "pre-stop" and seq and packed == (world.managed_epoch, seq) and since is not None
                    and made is not None and made >= since - 1):
                self.final_marks[world_id] = packed
                self._save_finals()
        self._clear_final(world_id)

    def _newest_seq(self, world):
        """The newest complete snapshot's seq of ``world`` (0 for none, None when unreadable). Cached briefly."""
        return self._newest(world)[0]

    def _newest(self, world):
        """(seq, reason, created_at) of the newest complete snapshot of ``world``: (0, None, None) for none,
        (None, None, None) when unreadable. Cached briefly."""
        cached = self._seqs.get(world.key)
        now = self.now()
        if cached is not None and 0 <= now - cached[0] < SEQ_CACHE:
            return cached[1:]
        try:
            from . import world_saves
            items = world_saves.snapshots(world)
        except Exception:   # noqa: BLE001
            return None, None, None
        newest = (items[-1].seq, items[-1].reason, items[-1].created_at) if items else (0, None, None)
        self._seqs[world.key] = (now, *newest)
        return newest

    def _mark_final(self, world_id):
        """The world runs here: its stop waits for the final save, and no earlier save counts as final."""
        changed = self.final_marks.pop(world_id, None) is not None
        if world_id not in self.finals:
            self.finals[world_id] = True
            changed = True
        if world_id not in self.final_since:
            self.final_since[world_id] = self.clock()
            changed = True
        if changed:
            self._save_finals()

    def _clear_final(self, world_id):
        since = self.final_since.pop(world_id, None)
        if self.finals.pop(world_id, None) is not None or since is not None:
            self._save_finals()

    def _load_finals(self):
        try:
            data = json.loads((self.folder / FINALS).read_text(encoding="utf-8"))
            ids = data.get("worlds") if isinstance(data, dict) and data.get("version") == 1 else []
            for item in ids[:64] if isinstance(ids, list) else []:
                self.finals[str(uuid.UUID(str(item)))] = True
            marks = data.get("final") if isinstance(data, dict) and data.get("version") == 1 else None
            for item, mark in list(marks.items())[:64] if isinstance(marks, dict) else []:
                if (isinstance(mark, list) and len(mark) == 2 and all(type(n) is int and n >= 0 for n in mark)):
                    self.final_marks[str(uuid.UUID(str(item)))] = (mark[0], mark[1])
            since = data.get("since") if isinstance(data, dict) and data.get("version") == 1 else None
            for item, when in list(since.items())[:64] if isinstance(since, dict) else []:
                world_id = str(uuid.UUID(str(item)))
                if world_id in self.finals and type(when) in (int, float) and when > 0:
                    self.final_since[world_id] = float(when)
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save_finals(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            staged = self.folder / (FINALS + ".tmp")
            marks = {world: list(mark) for world, mark in sorted(self.final_marks.items())[:64]}
            since = {world: when for world, when in sorted(self.final_since.items())[:64]}
            staged.write_text(json.dumps({"version": 1, "worlds": sorted(self.finals)[:64], "final": marks,
                                          "since": since}), encoding="utf-8")
            os.replace(staged, self.folder / FINALS)
        except OSError:
            log.warning("Couldn’t note which worlds still wait for their final save")

    def package_for(self, world_id, sha256):
        """The path of this PC's own package of ``world_id`` with ``sha256`` (a save it made as host), or None.
        Cheap: the fingerprint it kept and the file's size; the caller verifies the file before using it."""
        world_id = str(world_id).lower()
        latest = self.latest.get(world_id)
        if latest is None or not sha256 or latest.get("sha256") != str(sha256).lower():
            return None
        path = self.paths.get(world_id)
        candidates = [path] if path is not None else []
        try:
            found = list((self.folder / world_id).glob("*" + world_handoff.SUFFIX))
        except OSError:
            found = []
        if path is None and len(found) == 1:   # only the newest package is kept per world
            candidates = found
        for item in candidates:
            try:
                if Path(item).is_file() and Path(item).stat().st_size == latest["sizeBytes"]:
                    return Path(item)
            except OSError:
                continue
        return None

    def latest_save(self, world_id, epoch):
        """The fingerprint of this PC's newest package of ``world_id`` at host epoch ``epoch``, or None."""
        latest = self.latest.get(str(world_id).lower())
        if latest is not None and latest.get("sha256") == (self.checkpoint_latest.get(str(world_id).lower())
                                                           or {}).get("sha256"):
            return None   # 2.14: a checkpoint is never the heartbeat's latestSave (it never gets here anyway)
        return dict(latest) if latest is not None and latest["hostEpoch"] == epoch else None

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


def reported_replicas(store, sender=None):
    """Heartbeat ``reported.replicas``: every verified copy this PC holds, by world id (the newest per world),
    including its own latest save of a world it hosts or hosted (contract 2.12: a former host lists it too)."""
    out = dict(store.fingerprints())
    checkpoints = getattr(sender, "checkpoint_latest", None) or {}
    for world_id, latest in sorted(((getattr(sender, "latest", None) or {}).items())):
        if len(out) >= 50 and world_id not in out:
            break
        if not latest or not latest.get("savedAt"):
            continue
        if latest.get("sha256") == (checkpoints.get(world_id) or {}).get("sha256"):
            continue   # 2.14: a checkpoint is never reported as a copy (it never gets here anyway)
        current = out.get(world_id)
        if current is None or (latest["hostEpoch"], str(latest["savedAt"])) > (current["hostEpoch"],
                                                                              str(current["savedAt"])):
            out[world_id] = {key: latest[key] for key in ("sha256", "sizeBytes", "hostEpoch", "savedAt")}
    return out


def world_handoff_size(size):
    from .handover_log import size_words
    return size_words(size)


def fingerprint(package, saved_at=None):
    """What sharever.app compares to tell whether a crew copy is the newest save (contract 2.7)."""
    return {"sha256": package.sha256, "sizeBytes": package.size, "hostEpoch": package.host_epoch,
            "savedAt": saved_at or package.created_at}


class ReplicaStore:
    """Copies of crew worlds received on this PC: the KEEP newest per world. Never imported on their own."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def accept(self, world_id, path, sha256=None, size=None, *, latest=False):
        """Verify a received package and keep it if it is the newest copy of ``world_id``.

        ``latest``: sharever.app names this copy the world's latest save. It then replaces a kept copy of the
        same host epoch and seq with another SHA-256 (a package packed twice by an older Connect).
        Returns the kept path. Refuses (StaleHandoff) a copy that isn't newer by host epoch and seq;
        the received file is removed either way unless it was kept. Older copies beyond KEEP go.
        """
        path = Path(path)
        try:
            package = world_handoff.read_package(path, sha256=sha256, size=size)
            if package.world_id != str(uuid.UUID(world_id)):
                raise HandoffError("This world copy belongs to a different world.")
            if package.kind == "checkpoint":
                return self._keep_checkpoint(package, path)
            current = self.newest(package.world_id)
            twin = (latest and current is not None and current["sha256"] != package.sha256
                    and (package.host_epoch, package.seq) == (current["hostEpoch"], current["seq"]))
            if (current is not None and not twin
                    and (package.host_epoch, package.seq) <= (current["hostEpoch"], current["seq"])):
                raise StaleHandoff("This PC already has the same or a newer copy of this world.")
            folder = self.folder / package.world_id
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{package.seq:06d}-e{package.host_epoch}-{package.sha256[:16]}{world_handoff.SUFFIX}"
            shutil.move(str(path), target)
            entry = {"seq": package.seq, "hostEpoch": package.host_epoch, "sha256": package.sha256,
                     "size": package.size, "savedAt": package.created_at, "file": target.name,
                     "title": package.title[:80], "map": package.map[:80]}
            older = [item for item in self._index(folder) if item["file"] != target.name
                     and not (twin and (item["hostEpoch"], item["seq"]) == (package.host_epoch, package.seq))]
            kept = [entry, *older][:KEEP]
            staged = folder / (INDEX + ".tmp")
            staged.write_text(json.dumps({"version": 2, "worldId": package.world_id, "copies": kept}), encoding="utf-8")
            os.replace(staged, folder / INDEX)
            names = {item["file"] for item in kept}
            for item in folder.iterdir():
                if item.name.endswith(world_handoff.SUFFIX) and item.name not in names:
                    item.unlink(missing_ok=True)
                    log.info("Crew copy removed: a newer one arrived, the newest %d stay", KEEP)
            held = self.checkpoint(package.world_id, any_age=True)
            if held is not None and (held["hostEpoch"], held["seq"]) <= (package.host_epoch, package.seq):
                self._drop_checkpoint(folder)   # a newer final save is here: the checkpoint isn't needed anymore
            return target
        finally:
            if path.exists():
                path.unlink(missing_ok=True)

    # Crew checkpoints (2.14): kept apart from the final saves, the newest only, never reported as a crew copy ----

    def _keep_checkpoint(self, package, path):
        """Keep a received checkpoint when it is newer than this PC's newest final copy and its kept checkpoint."""
        current = self.newest(package.world_id)
        held = self.checkpoint(package.world_id, any_age=True)
        rank = (package.host_epoch, package.seq)
        if ((current is not None and rank <= (current["hostEpoch"], current["seq"]))
                or (held is not None and rank <= (held["hostEpoch"], held["seq"]))):
            raise StaleHandoff("This PC already has the same or a newer save of this world.")
        folder = self.folder / package.world_id / CHECKPOINT_DIR
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{package.seq:06d}-e{package.host_epoch}-{package.sha256[:16]}{world_handoff.SUFFIX}"
        shutil.move(str(path), target)
        entry = {"seq": package.seq, "hostEpoch": package.host_epoch, "sha256": package.sha256, "size": package.size,
                 "savedAt": package.created_at, "file": target.name}
        staged = folder / (CHECKPOINT_INDEX + ".tmp")
        staged.write_text(json.dumps({"version": 1, "worldId": package.world_id, "checkpoint": entry}),
                          encoding="utf-8")
        os.replace(staged, folder / CHECKPOINT_INDEX)
        for item in folder.iterdir():
            if item.name.endswith(world_handoff.SUFFIX) and item.name != target.name:
                item.unlink(missing_ok=True)
        log.info("Crew checkpoint kept on this PC")
        return target

    def checkpoint(self, world_id, *, any_age=False):
        """{"seq", "hostEpoch", "sha256", "size", "savedAt", "path"} of the crew checkpoint kept here, only when it is
        newer than the newest final copy (``any_age``: whatever its age), else None."""
        folder = self.folder / str(uuid.UUID(world_id)) / CHECKPOINT_DIR
        try:
            data = json.loads((folder / CHECKPOINT_INDEX).read_text(encoding="utf-8"))
            item = data["checkpoint"] if isinstance(data, dict) and data.get("version") == 1 else None
            name = item["file"]
            if (not isinstance(name, str) or "/" in name or "\\" in name or ".." in name
                    or type(item["seq"]) is not int or type(item["hostEpoch"]) is not int
                    or type(item["size"]) is not int or not isinstance(item["sha256"], str)):
                return None
            path = folder / name
            if not path.is_file() or path.stat().st_size != item["size"]:
                return None
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if not any_age:
            current = self.newest(world_id)
            if current is not None and (item["hostEpoch"], item["seq"]) <= (current["hostEpoch"], current["seq"]):
                return None
        return {"seq": item["seq"], "hostEpoch": item["hostEpoch"], "sha256": item["sha256"], "size": item["size"],
                "savedAt": item.get("savedAt") if isinstance(item.get("savedAt"), str) else None, "path": path}

    def forget_checkpoint(self, world_id):
        """Remove the crew checkpoint kept here: Clear and start here made it this PC's save of the world."""
        self._drop_checkpoint(self.folder / str(uuid.UUID(world_id)))

    @staticmethod
    def _drop_checkpoint(folder):
        target = folder / CHECKPOINT_DIR
        try:
            for item in target.iterdir():
                item.unlink(missing_ok=True)
            target.rmdir()
        except OSError:
            pass

    @staticmethod
    def _index(folder):
        """The kept copies of one world, newest first. Entries whose file is missing or changed size are left out."""
        try:
            index = json.loads((folder / INDEX).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(index, dict):
            return []
        if index.get("version") == 1:   # 0.3.8 before crew hosting: one copy
            index = {"copies": [{key: index.get(key) for key in ("seq", "hostEpoch", "sha256", "size", "file")}]}
        elif index.get("version") != 2:
            return []
        copies = []
        for item in index.get("copies") or ():
            try:
                name = item["file"]
                if (not isinstance(name, str) or "/" in name or "\\" in name or ".." in name
                        or type(item["seq"]) is not int or type(item["hostEpoch"]) is not int
                        or type(item["size"]) is not int or not isinstance(item["sha256"], str)):
                    continue
                path = folder / name
                if path.is_file() and path.stat().st_size == item["size"]:
                    copies.append({**item, **{key: item.get(key) if isinstance(item.get(key), str) else None
                                              for key in ("savedAt", "title", "map")}})
            except (KeyError, TypeError, OSError):
                continue
        return copies

    def newest(self, world_id):
        """{"seq", "hostEpoch", "sha256", "size", "savedAt", "path"} of the newest kept copy, or None."""
        folder = self.folder / str(uuid.UUID(world_id))
        copies = self._index(folder)
        if not copies:
            return None
        item = copies[0]
        return {"seq": item["seq"], "hostEpoch": item["hostEpoch"], "sha256": item["sha256"], "size": item["size"],
                "savedAt": item["savedAt"], "title": item["title"], "map": item["map"], "path": folder / item["file"]}

    def copies(self, world_id):
        """Every kept copy of ``world_id``, newest first: [{"seq", "hostEpoch", "sha256", "size", "file", ...}]."""
        return self._index(self.folder / str(uuid.UUID(world_id)))

    def promote(self, world_id, sha256):
        """Restore previous save: the kept copy with ``sha256`` becomes the newest again, after every byte of it
        was checked. Nothing is deleted. Raises HandoffError when it isn't intact (nothing changes then)."""
        folder = self.folder / str(uuid.UUID(world_id))
        items = self._index(folder)
        chosen = next((item for item in items if item["sha256"] == str(sha256).lower()), None)
        if chosen is None:
            raise HandoffError("That copy isn’t kept on this PC any more.")
        if world_handoff.file_digest(folder / chosen["file"]) != (chosen["sha256"], chosen["size"]):
            raise HandoffError("That copy is damaged too.")
        kept = [chosen, *(item for item in items if item is not chosen)]
        staged = folder / (INDEX + ".tmp")
        staged.write_text(json.dumps({"version": 2, "worldId": str(uuid.UUID(world_id)), "copies": kept}),
                          encoding="utf-8")
        os.replace(staged, folder / INDEX)   # one step: the index is either the old one or the new one

    def worlds(self):
        """World ids with a kept copy on this PC."""
        try:
            names = [item.name for item in self.folder.iterdir() if item.is_dir()]
        except OSError:
            return ()
        found = []
        for name in sorted(names):
            try:
                world_id = str(uuid.UUID(name))
            except ValueError:
                continue
            if world_id == name and self.newest(world_id) is not None:
                found.append(world_id)
        return tuple(found)

    def fingerprints(self):
        """Heartbeat ``reported.replicas`` (contract 2.7): the newest copy of each world, by world id."""
        out = {}
        for world_id in self.worlds()[:50]:
            item = self.newest(world_id)
            if item is not None and item["savedAt"]:
                out[world_id] = {"sha256": item["sha256"], "sizeBytes": item["size"], "hostEpoch": item["hostEpoch"],
                                 "savedAt": item["savedAt"]}
        return out

    def matching(self, world_id, sha256, size):
        """The kept copy when it is exactly the package with this SHA-256 and size, else None."""
        folder = self.folder / str(uuid.UUID(world_id))
        for item in self._index(folder):
            if item["sha256"] == sha256 and item["size"] == size:
                path = folder / item["file"]
                if world_handoff.file_digest(path) == (sha256, size):
                    return path
        return None
