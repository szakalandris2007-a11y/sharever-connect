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
KEEP = 3                     # crew copies kept per world on a receiving PC
SEED_RETRY = 60              # seconds before a stopped world's copy is offered again when that failed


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
    state: str = "sending"     # "sending" | "sent" | "waiting" (this PC visits another world) | "failed"
    error: str = ""
    opened: bool = False
    next_try: float = 0.0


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

    A copy goes out after every save of a web world hosted here (ARK's autosave and Save now), at
    most one per MIN_GAP while it runs, and once more for the final save after it stopped. Each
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
        self.last_world = None  # key of the web world that ran here last: its final save still goes out
        self.not_before = 0.0
        self.paused = False    # the player turned crew copies off
        self.state = ReplicaState()
        self.recovered = False  # the packages already on disk were read back (after a restart)
        self.backlog = []       # keys of stopped web worlds hosted here whose last save may not have gone out
        self.seeds = {}         # world id -> Seed: stopped worlds' last saves still on their way to the crew
        self.done = {}          # world id -> sha256 of the last save a crew PC confirmed having
        self.reports = None     # save_reports.SaveReports: sharever.app learns of each package (worlds/snapshots)
        self.log = None         # handover_log.HandoverLog: each step, for the Save handover panel

    def _world(self, evidence):
        """(world, running) to copy now, or (None, False)."""
        run = self.engine.run
        running = (run is not None and evidence.process_running is True
                   and evidence.phase.name in ("READY", "PLAYING", "SAVING"))
        if running:
            key = run.world
        elif (run is None and evidence.process_running is not True and evidence.phase.name == "STOPPED"
              and (self.last_world is not None or self.backlog)):
            # Saved and stopped (STOPPED comes after the final copy is kept): that save still goes to the crew.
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
        if self.busy or self.paused:
            return
        if not self.recovered:
            self.recover()
            return
        world, running = self._world(evidence)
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
            if not running and newest.seq <= seq:
                self.last_world = None   # the final save is packed already: it goes out as a seed
                self._seed_packed(str(uuid.UUID(hex=world.key)))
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
            package = world_handoff.export_package(world, newest, folder, world_id=world_id, host_epoch=epoch,
                                                   play=travelling(world.key) if callable(travelling) else None,
                                                   secret=carried(world.key) if callable(carried) else None)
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
            if package is not None:
                self.latest[world_id] = fingerprint(package)
                self.sent[world.key] = (package.seq, self.now())
                self._note(world_id, "saved", "During play" if running else "Save and stop",
                           sha256=package.sha256, title=world.title)
                self._note(world_id, "packaged", world_handoff_size(package.size), sha256=package.sha256)
                if running and transport is not None and offer_error is None and error is None:
                    self._note(world_id, "offered", "To every crew PC in the world", sha256=package.sha256)
                self._report(world_id, final=not running)
                if not running and self.transport is not None:
                    self.seed(world_id, package.path, package.sha256, package.size, package.created_at)
                    return
            error = error or offer_error
            if error is not None:
                log.warning("Crew copy failed (%s)", type(error).__name__)
                self.not_before = self.now() + RETRY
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

    # Seeds: a stopped world's last save, offered until a crew PC has it ---------------------------

    def seed(self, world_id, path, sha256, size, saved_at=None):
        """Keep offering a stopped world's package to the crew (Seed). Replaces an older seed of it."""
        world_id = str(world_id).lower()
        if self.done.get(world_id) == sha256:
            return
        current = self.seeds.get(world_id)
        if current is not None and current.sha256 == sha256:
            return
        if current is not None:
            self._unseed(current)
        self.seeds[world_id] = Seed(world_id, Path(path), sha256, size, saved_at)
        self._report(world_id, final=True)
        self._seed_changed()

    def _note(self, world_id, step, detail="", **extra):
        if self.log is not None:
            try:
                self.log.note(world_id, step, detail, side="host", **extra)
            except Exception:   # noqa: BLE001  the panel never stops a copy
                log.exception("A handover step couldn’t be noted")

    def send_now(self, world_id):
        """"Send copy now": offer the world's last save to the crew again at once, and tell sharever.app
        about it again if that hadn't gone through. False when there is nothing to send."""
        world_id = str(world_id).lower()
        seed = self.seeds.get(world_id)
        if seed is not None:
            seed.state, seed.error, seed.next_try = "sending", "", 0.0
            self._note(world_id, "retry", "Sending the copy again now", sha256=seed.sha256)
            self._seed_changed()
        else:
            latest = self.latest.get(world_id)
            if latest is None:
                return False
            self.done.pop(world_id, None)
            self._seed_packed(world_id)
            if world_id not in self.seeds:
                return False
        self._report(world_id, final=True)
        return True

    def _report(self, world_id, final):
        """Queue the world's newest package for sharever.app (role "source"): only then do crew PCs see it."""
        latest = self.latest.get(world_id)
        if self.reports is not None and latest is not None:
            try:
                self.reports.source(world_id, latest, final=final)
            except Exception:   # noqa: BLE001
                log.exception("A save report couldn’t be queued")

    def confirmed(self, world_id, sha256):
        """sharever.app lists a crew copy with this SHA-256 (or a newer save made elsewhere): stop offering."""
        world_id = str(world_id).lower()
        seed = self.seeds.get(world_id)
        if sha256 and self.done.get(world_id) != sha256 and (self.latest.get(world_id) or {}).get("sha256") == sha256:
            self._note(world_id, "confirmed", "A crew PC verified it and can host from it", sha256=sha256)
        self.done[world_id] = sha256
        if seed is not None and (seed.sha256 == sha256 or sha256 is None):
            self._unseed(seed)
            self.seeds.pop(world_id, None)
            self._seed_changed()

    def drop(self, world_id):
        """Another PC hosts the world now: its old save isn't needed anymore."""
        seed = self.seeds.pop(str(world_id).lower(), None)
        if seed is not None:
            self._unseed(seed)
            self._seed_changed()

    def copy_state(self, world_id):
        """("sending" | "sent" | "waiting" | "failed" | "confirmed", error text) of a stopped world's last
        save, or (None, "") when nothing is on its way."""
        world_id = str(world_id).lower()
        seed = self.seeds.get(world_id)
        if seed is not None:
            return seed.state, seed.error
        latest = self.latest.get(world_id)
        if latest is not None and self.done.get(world_id) == latest.get("sha256"):
            return "confirmed", ""
        return None, ""

    def seed_tick(self, running_world=None):
        """Offer each seed from a guest session of its world. One world's network at a time: the others
        wait. Runs on the UI thread; the offer itself through ``spawn``."""
        if self.busy or self.transport is None:
            return
        now = self.now()
        for world_id, seed in list(self.seeds.items()):
            if running_world is not None and running_world == uuid.UUID(world_id).hex:
                self.drop(world_id)   # it runs here again: the host session offers its copies
                continue
            if seed.state == "sent" or now < seed.next_try:
                continue
            if not seed.path.is_file():
                self.seeds.pop(world_id, None)
                self._seed_changed()
                continue
            self.busy = True
            transport = self.transport

            def work(seed=seed):
                opened = getattr(transport, "open_world", None)
                if callable(opened) and opened(seed.world_id) is False:
                    return "waiting"
                result = transport.offer_file(seed.world_id, str(seed.path))
                if not isinstance(result, dict) or result.get("sha256") != seed.sha256:
                    raise HandoffError("The shared world copy didn’t match.")
                return "sent"

            def done(state, error, seed=seed):
                self.busy = False
                if self.seeds.get(seed.world_id) is not seed:
                    return
                if error is not None:
                    log.warning("Crew copy of a stopped world failed (%s)", type(error).__name__)
                    seed.state, seed.error = "failed", "Sharever Network couldn’t offer it. Connect tries again."
                    seed.next_try = self.now() + SEED_RETRY
                    self._note(seed.world_id, "failed", seed.error, sha256=seed.sha256)
                elif state == "waiting":
                    seed.state, seed.error = "waiting", "It goes out once you leave the world you’re visiting."
                    seed.next_try = self.now() + SEED_RETRY
                    self._note(seed.world_id, "failed", seed.error, sha256=seed.sha256)
                else:
                    seed.state, seed.error, seed.opened = "sent", "", True
                    self._note(seed.world_id, "offered", "Waiting for a crew PC to fetch it", sha256=seed.sha256)
                self._seed_changed()

            self.spawn(work, done)
            return   # one at a time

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
                    self.seed(world_id, path, latest["sha256"], latest["sizeBytes"], latest.get("savedAt"))
                    return
            except OSError:
                continue

    def _unseed(self, seed):
        if not seed.opened or self.transport is None:
            return
        closed = getattr(self.transport, "close_world", None)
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
        self.busy = True
        folder = self.folder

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
                    if package.world_id == world_folder.name.lower():
                        found[package.world_id] = package
            return found

        def done(found, error):
            self.busy = False
            if error is not None:
                log.warning("Crew copies on disk couldn’t be read (%s)", type(error).__name__)
            for world_id, package in (found or {}).items():
                self.latest.setdefault(world_id, fingerprint(package))
                key = package.key
                if self.sent.get(key, (0, None))[0] < package.seq:
                    self.sent[key] = (package.seq, None)
            running = getattr(self.engine.run, "world", None)
            self.backlog = [key for key, world in sorted(self.engine.worlds.items())
                            if key != running and getattr(world, "studio", False) and getattr(world, "managed_epoch", None)
                            ][:32]
            # A stopped world's last save that may never have reached the crew (Connect was closed while it
            # went out): offer it again until sharever.app lists a crew copy of it.
            retired = getattr(self.engine, "_epoch_retired", None)
            for world_id, package in (found or {}).items():
                world = self.engine.worlds.get(package.key)
                if (world is None or package.key == running or not getattr(world, "studio", False)
                        or getattr(world, "managed_epoch", None) != package.host_epoch
                        or (callable(retired) and retired(world_id, package.host_epoch))):
                    continue
                self.seed(world_id, package.path, package.sha256, package.size, package.created_at)

        self.spawn(work, done)

    def latest_save(self, world_id, epoch):
        """The fingerprint of this PC's newest package of ``world_id`` at host epoch ``epoch``, or None."""
        latest = self.latest.get(str(world_id).lower())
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

    def accept(self, world_id, path, sha256=None, size=None):
        """Verify a received package and keep it if it is the newest copy of ``world_id``.

        Returns the kept path. Refuses (StaleHandoff) a copy that isn't newer by host epoch and seq;
        the received file is removed either way unless it was kept. Older copies beyond KEEP go.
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
            entry = {"seq": package.seq, "hostEpoch": package.host_epoch, "sha256": package.sha256,
                     "size": package.size, "savedAt": package.created_at, "file": target.name,
                     "title": package.title[:80], "map": package.map[:80]}
            older = [item for item in self._index(folder) if item["file"] != target.name]
            kept = [entry, *older][:KEEP]
            staged = folder / (INDEX + ".tmp")
            staged.write_text(json.dumps({"version": 2, "worldId": package.world_id, "copies": kept}), encoding="utf-8")
            os.replace(staged, folder / INDEX)
            names = {item["file"] for item in kept}
            for item in folder.iterdir():
                if item.name.endswith(world_handoff.SUFFIX) and item.name not in names:
                    item.unlink(missing_ok=True)
            return target
        finally:
            if path.exists():
                path.unlink(missing_ok=True)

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
