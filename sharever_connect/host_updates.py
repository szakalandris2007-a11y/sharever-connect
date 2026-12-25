"""Mods part E: safe updates of the server mods of the worlds this PC hosts (boards 18 and 19).

Every web world on this PC runs from the same ARK server files, so a server mod is one folder for all of them,
and it only ever changes while no ARK server runs here. An update downloads Steam's newest version, stages and
checks it next to the Mods folder, then swaps it in with mod_store.publish: an intent record first, so a crash or
a cancel never leaves a mod half swapped (Workshop.recover rolls it back), and the files it replaces move to the
old-version store of the hosting folder (studio/store: the same drive, at most 10 GB unless the host raises the
limit). A world that doesn't start after an update goes back to them without a download (mod_store.restore).

What this PC chose for each world, and the last change of each server mod, live next to the mod receipts:

    studio/mod-updates.json   {"version": 1, "worlds": {world id: {"mode": "auto" | "ask", "held": {id: version}}}}
    studio/mod-history.json   {"version": 1, "mods": {id: {"from", "to", "at", "fromAt", "kept", "back", "proven"}}}

sharever.app can't store the choice yet, so it is this PC's own (the Mods tab says so). A mod a world holds (after
a roll back, or any mod of a world set to Ask first) stays exactly as installed, also when another world on this
PC starts, because the files are shared: StudioEngine.prepare asks kept_as_installed() before it asks Steam.

Blocking: call from a worker thread.
"""

import logging
import math
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import mod_copies
from .ark_studio_config import MOD_ID
from .ark_workshop import Workshop, plain_errors
from .ark_worlds import read_record, write_record
from .mod_room import DiskSizes, SteamCache
from .mod_store import GIB, MOST, ModStore, publish, restore, size_of
from .preparation_io import PrepareCancelled, PrepareError, check_cancel
from .server_preparation import _check_path, _drive, install_lock, lock_policy, start_waiting

log = logging.getLogger(__name__)

AUTO, ASK = "auto", "ask"     # Update between sessions (the default), Ask first
SETTINGS, HISTORY = "mod-updates.json", "mod-history.json"
MOST_WORLDS = 100
MOST_MODS = 150               # history entries kept: the most recent changes
UNPACKED = 2.5                # a mod takes about this many times its download size once unpacked (mod_sync)
TOOLS_ROOM = GIB              # Steam's download tool wants this much free (ark_workshop.acquire)
STEP = 5 * GIB                # a raised store limit grows in these steps (board 20, like mod_sync.room)
YIELDED = "A start needs the server files now."
_VERSION = re.compile(r"[1-9][0-9]{0,19}")
_JOB = re.compile(r"mod-txn-[a-f0-9]{32}")
_FILES = threading.Lock()     # both records are read, changed and written whole


def _world_id(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except (ValueError, AttributeError, TypeError):
        return False


def _versions(value):
    """{mod id: version}, with only well-formed pairs."""
    if not isinstance(value, dict):
        return {}
    return {number: version for number, version in value.items()
            if isinstance(number, str) and MOD_ID.fullmatch(number) and isinstance(version, str)
            and _VERSION.fullmatch(version)}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def prepared_mods(state, world_id):
    """The mod ids a world was last prepared with on this PC (studio/prepared-<id>.json), in load order."""
    if not _world_id(world_id):
        return ()
    try:
        order = read_record(Path(state) / f"prepared-{world_id}.json")["plan"]["order"]
    except (OSError, ValueError, KeyError, TypeError, PrepareError):
        return ()
    if not isinstance(order, list):
        return ()
    return tuple(item for item in order if isinstance(item, str) and MOD_ID.fullmatch(item))


class Choices:
    """This PC's update choice for each world it hosts (board 18), and the mods a roll back holds."""

    def __init__(self, install):
        self.state = Path(install) / "studio"
        self.path = self.state / SETTINGS

    def worlds(self):
        try:
            record = read_record(self.path)
        except (OSError, ValueError, PrepareError):
            return {}
        worlds = record.get("worlds") if isinstance(record, dict) else None
        if not isinstance(worlds, dict):
            return {}
        return {world_id: {"mode": ASK if entry.get("mode") == ASK else AUTO, "held": _versions(entry.get("held"))}
                for world_id, entry in worlds.items() if _world_id(world_id) and isinstance(entry, dict)}

    def mode(self, world_id):
        return self.worlds().get(world_id, {}).get("mode", AUTO)

    def held(self, world_id):
        return dict(self.worlds().get(world_id, {}).get("held", {}))

    def set_mode(self, world_id, mode):
        if mode not in (AUTO, ASK):
            raise ValueError("Unknown update choice.")
        self._change(world_id, lambda entry: entry.update(mode=mode))

    def hold(self, world_id, versions):
        """After a roll back: these mods stay at these versions until the host presses Apply."""
        self._change(world_id, lambda entry: entry["held"].update(_versions(versions)))

    def release(self, numbers):
        """Apply brings ``numbers`` to Steam's newest on this PC: no world holds them back any more."""
        with _FILES:
            worlds = self.worlds()
            for entry in worlds.values():
                for number in numbers:
                    entry["held"].pop(number, None)
            self._write(worlds)

    def _change(self, world_id, change):
        if not _world_id(world_id):
            raise ValueError("Invalid world id.")
        with _FILES:
            worlds = self.worlds()
            entry = worlds.setdefault(world_id, {"mode": AUTO, "held": {}})
            change(entry)
            self._write(worlds)

    def _write(self, worlds):
        kept = {world_id: entry for world_id, entry in worlds.items() if entry != {"mode": AUTO, "held": {}}}
        self.state.mkdir(parents=True, exist_ok=True)
        write_record(self.path, {"version": 1, "worlds": dict(list(kept.items())[-MOST_WORLDS:])})

    def kept_as_installed(self, world_id, active=()):
        """The mod ids a start of ``world_id`` keeps exactly as installed instead of asking Steam: all of its mods
        when it is set to Ask first, and every mod another world on this PC holds or asks first for (the files
        are shared, so updating one for this world would update it for that one too)."""
        keep = set()
        for other, entry in self.worlds().items():
            keep.update(entry["held"])
            if entry["mode"] == ASK:
                keep.update((active or prepared_mods(self.state, other)) if other == world_id
                            else prepared_mods(self.state, other))
        return frozenset(number for number in keep if isinstance(number, str) and MOD_ID.fullmatch(number))


def kept_as_installed(install, world_id, active=()):
    """Choices.kept_as_installed for StudioEngine.prepare: a record that can't be read holds nothing back."""
    try:
        return Choices(install).kept_as_installed(world_id, active)
    except (OSError, ValueError, PrepareError):
        return frozenset()


class History:
    """The last version change of each server mod on this PC: What changed and Roll back read it."""

    def __init__(self, state, now=time.time):
        self.path = Path(state) / HISTORY
        self.now = now

    def entries(self):
        try:
            record = read_record(self.path)
        except (OSError, ValueError, PrepareError):
            return {}
        mods = record.get("mods") if isinstance(record, dict) else None
        if not isinstance(mods, dict):
            return {}
        found = {}
        for number, entry in mods.items():
            if (not isinstance(number, str) or not MOD_ID.fullmatch(number) or not isinstance(entry, dict)
                    or not _number(entry.get("at"))
                    or any(not isinstance(entry.get(key), str) or not _VERSION.fullmatch(entry[key])
                           for key in ("from", "to"))):
                continue
            found[number] = {"from": entry["from"], "to": entry["to"], "at": float(entry["at"]),
                             "fromAt": float(entry["fromAt"]) if _number(entry.get("fromAt")) else None,
                             "kept": entry.get("kept") is True, "back": entry.get("back") is True,
                             "proven": entry.get("proven") is True}
        return found

    def get(self, number):
        return self.entries().get(number)

    def record(self, number, old, new, *, kept, old_at=None, back=False):
        entry = {"from": old, "to": new, "at": self.now(), "fromAt": old_at if _number(old_at) else None,
                 "kept": bool(kept), "back": bool(back), "proven": False}
        self._change(lambda mods: mods.__setitem__(number, entry))

    def prove(self, numbers):
        """A world ran with these versions: a start that fails later isn't this change's doing."""
        numbers = set(numbers)
        if not numbers & {number for number, entry in self.entries().items() if not entry["proven"]}:
            return

        def change(mods):
            for number in numbers:
                if number in mods:
                    mods[number]["proven"] = True
        self._change(change)

    def _change(self, change):
        with _FILES:
            mods = self.entries()
            change(mods)
            newest = sorted(mods.items(), key=lambda item: item[1]["at"])[-MOST_MODS:]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_record(self.path, {"version": 1, "mods": dict(newest)})


def forget_world(install, world_id):
    """World ``world_id`` is gone from this PC for sure (deleted here or on sharever.app, or another PC hosts it
    now): its last known good mod versions are ordinary old versions again (ModStore.forget). Never raises."""
    try:
        return ModStore(Path(install) / "studio").forget(world_id)
    except (OSError, ValueError, PrepareError):
        log.warning("A gone world's kept mod versions couldn't be released (code M37)", exc_info=True)
        return False


def receipt_of(workshop, number):
    """(version, when its receipt was written) of mod ``number``, files not checked; (None, None) without one."""
    path = workshop._receipt(number)
    try:
        record = read_record(path)
        when = path.stat().st_mtime
    except (OSError, ValueError, PrepareError):
        return None, None
    version = record.get("version") if isinstance(record, dict) and record.get("id") == number else None
    return (version, when) if isinstance(version, str) and _VERSION.fullmatch(version) else (None, None)


class HostWorkshop(Workshop):
    """ark_workshop.Workshop for the server files of the hosting folder, with its old-version store: the version
    an update replaces moves to studio/store (unless ``keep_old`` is off or the store is full, and always when a
    world last ran well with it), and each change of version is noted in studio/mod-history.json for What changed
    and Roll back."""

    def __init__(self, install, state=None):
        install = Path(install)
        super().__init__(install, Path(state) if state is not None else install / "studio")
        self.store = ModStore(self.state)
        self.history = History(self.state)
        self.guard = lambda: None   # raises when the files must not move now (an ARK server runs, a start began)
        self.keep_old = True
        self.copies = mod_copies.shared   # the player's own Steam on this PC: a mod it has is copied, not downloaded
        self.sizes = DiskSizes(self.state)
        self.measured = self.sizes.note
        self.cache = SteamCache(self.downloads)

    def _publish(self, number, version, source, cancel):
        before = receipt_of(self, number)
        receipt = publish(self, self.store, number, version, source, cancel, self.guard, self.keep_old)
        self._note(number, before, receipt)
        return receipt

    def restore(self, number, version, cancel, keep_old=True):
        """The kept ``version`` back in place, no download (mod_store.restore)."""
        before = receipt_of(self, number)
        receipt = restore(self, self.store, number, version, cancel, self.guard, keep_old)
        self._note(number, before, receipt, back=True)
        return receipt

    def ran_fine(self, world_id, numbers):
        """World ``world_id`` reached Ready or Playing on this PC (HostUpdates.ran_fine) with its mods
        ``numbers``: their last changes are proven (History.prove), and the versions in place become the world's
        last known good ones, which the store never deletes on its own (ModStore.protect). Nothing moves while a
        server runs, so the receipts name exactly the files that ran."""
        self.history.prove(numbers)
        versions = {}
        for number in dict.fromkeys(numbers):
            if isinstance(number, str) and MOD_ID.fullmatch(number):
                version = receipt_of(self, number)[0]
                if version:
                    versions[number] = version
        try:
            self.store.protect(world_id, versions)
        except (OSError, ValueError, PrepareError):
            log.warning("A world's last known good mod versions couldn't be noted (code M35)", exc_info=True)

    def _note(self, number, before, receipt, back=False):
        old, old_at = before
        new = receipt.get("version") if isinstance(receipt, dict) else None
        if not old or not new or old == new:
            return
        try:
            self.history.record(number, old, new, kept=self.store.has(number, old), old_at=old_at, back=back)
        except (OSError, ValueError, PrepareError):
            log.warning("A server mod's version change couldn't be noted (code M59)", exc_info=True)

    def tidy(self):
        """Finish what a crash or a stop left, between jobs and under the server folder's lock: an interrupted
        swap is rolled back, then the old versions it carried go back to the store."""
        self.recover()
        self.store.recover(self)

    def clean(self):
        """Job folders of finished installs go (the base Workshop left the replaced files in them)."""
        if os.path.lexists(self.intent):
            return
        try:
            for path in self.state.glob("mod-txn-*"):
                if path.is_dir() and _JOB.fullmatch(path.name):
                    shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


@dataclass(frozen=True)
class Change:
    """A mod installed here whose newest version on Steam isn't the one in place."""

    id: str
    title: str
    old: str                  # the version in place (its receipt)
    new: str                  # Steam's newest
    size: int | None          # Steam's download size
    old_at: float | None      # when this PC installed the files in place
    new_at: int | None        # when the mod was last updated on the Workshop
    files: int = 0            # bytes the files in place take: what the store would keep


def changes(workshop, numbers, details, sizes=None):
    """The mods of ``numbers`` installed here whose newest version on Steam (``details``: {id: ModInfo}) isn't the
    one in place, in load order. A mod that isn't here isn't a change: a start or Get ready now gets it.
    ``sizes`` caches what each (id, version) in place takes on disk (reading a big mod's folder takes a while)."""
    sizes = {} if sizes is None else sizes
    found = []
    for number in dict.fromkeys(numbers):
        info = details.get(number) if isinstance(number, str) else None
        newest = getattr(info, "version", None)
        if not newest or not MOD_ID.fullmatch(number):
            continue
        old, when = receipt_of(workshop, number)
        targets = workshop._targets(number)
        if old is None or old == newest or not all(os.path.lexists(path) for path in targets):
            continue
        if (number, old) not in sizes:
            try:
                sizes[(number, old)] = size_of(targets[0]) + targets[1].stat().st_size
            except OSError:
                sizes[(number, old)] = 0
        found.append(Change(number, getattr(info, "title", "") or "", old, newest, getattr(info, "size", None), when,
                            getattr(info, "updated", None), sizes[(number, old)]))
    return found


@dataclass(frozen=True)
class Room:
    """Keeping the files an update replaces would take the store over its limit (board 20; mod_sync.Room)."""

    needed: int
    limit: int
    titles: tuple
    raise_to: int
    drive: str
    free: int | None
    kept_anyway: tuple = ()   # titles whose replaced version a world last ran well with: kept whatever the choice


@dataclass(frozen=True)
class Short:
    """The hosting folder's drive lacks room for the downloads and their unpacked files."""

    drive: str
    need: int
    free: int


def free_space(path):
    """(drive, free bytes) for the drive ``path`` is on (its nearest existing folder), or (drive, None)."""
    path = Path(path)
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return _drive(path), shutil.disk_usage(probe).free
    except OSError:
        return _drive(path), None


def room_for(store, found):
    """Room when keeping the files ``found`` replaces would take ``store`` over its limit, else None. A version
    a world last ran well with is kept whatever the host picks, so when only those are left there is nothing to
    ask."""
    keep = [(item.id, item.old, item.files) for item in found if item.files and not store.has(item.id, item.old)]
    if not keep:
        return None
    guarded = store.protected()
    needed, limit = store.projected(keep=keep, guarded=guarded), store.limit
    if needed <= limit or all((number, version) in guarded for number, version, _ in keep):
        return None
    raise_to = min(MOST, max(limit + STEP, -(-needed // STEP) * STEP))
    drive, free = free_space(store.state)
    titles = tuple(item.title or f"Mod {item.id}" for item in found if item.files)
    anyway = tuple(item.title or f"Mod {item.id}" for item in found if item.files and (item.id, item.old) in guarded)
    return Room(needed, limit, titles, raise_to, drive, free, anyway)


def space_for(install, store, found):
    """Short when the downloads ``found`` needs (and their unpacked files) don't fit on the hosting drive."""
    sizes = [item.size for item in found if item.size and not store.has(item.id, item.new)]
    if not sizes:
        return None
    need = int(sum(size * (1 + UNPACKED) for size in sizes)) + TOOLS_ROOM
    drive, free = free_space(install)
    return Short(drive, need, free) if free is not None and free < need else None


def guard_for(server_running, starting=lambda: False):
    """The check right before any file moves: never while an ARK server runs here or a start begins."""
    from .client_mods import SERVER_RUNNING

    def guard():
        if starting():
            raise PrepareCancelled(YIELDED)
        if server_running():
            raise PrepareError(SERVER_RUNNING)
    return guard


def _job(workshop, cancel, guard, work):
    root = workshop.install
    guard()
    if start_waiting(root):
        raise PrepareCancelled(YIELDED)
    workshop.guard = guard
    try:
        # A start that needs the folder sets ``cancel`` (yields): the job stops before the next file moves.
        with lock_policy("the mod update", yields=cancel), install_lock(root), plain_errors(workshop.state):
            _check_path(workshop.state)
            workshop.state.mkdir(exist_ok=True)
            workshop.tidy()
            try:
                return work()
            finally:
                workshop.clean()
    finally:
        workshop.guard = lambda: None


def _step_check(workshop, cancel, guard):
    check_cancel(cancel)
    if start_waiting(workshop.install):
        raise PrepareCancelled(YIELDED)
    guard()


def update(workshop, found, cancel, step, *, guard, changed, keep_old=True, report=lambda _update: None):
    """Update each Change in ``found`` to Steam's newest, one mod at a time, under the server folder's lock.

    ``step(index, change)`` is told before each mod. A version Steam's newest that the store keeps (a roll back
    before) goes back in place without a download; any other is downloaded (Workshop.acquire), staged, checked and
    swapped in by mod_store.publish, the replaced files kept unless ``keep_old`` is off. ``changed`` gets
    (id, old version, new version) for every mod that changed, as it happens, also when a later one fails."""
    def work():
        workshop.keep_old = keep_old
        try:
            for index, item in enumerate(found):
                _step_check(workshop, cancel, guard)
                step(index, item)
                old = receipt_of(workshop, item.id)[0]
                if item.new and workshop.store.has(item.id, item.new):
                    receipt = workshop.restore(item.id, item.new, cancel, keep_old=keep_old)
                else:
                    receipt = workshop.acquire(item.id, cancel, report)
                new = receipt.get("version") if isinstance(receipt, dict) else None
                if old and new and new != old:
                    changed.append((item.id, old, new))
                    log.info("Server mod updated between sessions (code M51): %d of %d", index + 1, len(found))
        finally:
            workshop.keep_old = True
            if changed:
                refresh_prepared(workshop, [number for number, _, _ in changed])
        return list(changed)
    return _job(workshop, cancel, guard, work)


def roll_back(workshop, versions, cancel, step, *, guard, changed):
    """Put back the kept ``versions`` ({id: version}): no download, the files checked against their fingerprint
    before anything moves (mod_store.restore). The newer files are kept in turn, so Apply brings them back just
    as quickly."""
    def work():
        try:
            for index, (number, version) in enumerate(versions.items()):
                _step_check(workshop, cancel, guard)
                step(index, number)
                old = receipt_of(workshop, number)[0]
                receipt = workshop.restore(number, version, cancel)
                new = receipt.get("version") if isinstance(receipt, dict) else None
                if old and new and new != old:
                    changed.append((number, old, new))
            log.info("Server mods rolled back (code M54): %d", len(changed))
        finally:
            if changed:
                refresh_prepared(workshop, [number for number, _, _ in changed])
        return list(changed)
    return _job(workshop, cancel, guard, work)


def refresh_prepared(workshop, numbers):
    """After an update or a roll back between sessions: each world's prepared receipt (studio/prepared-<id>.json)
    that lists one of ``numbers`` gets the receipts of the files now in place, so its next start doesn't ask Steam
    about every mod again. A receipt whose other mods changed meanwhile stays as it is: that start checks every
    mod, as before. Only receipts are compared here: the start itself checks every file against them
    (StudioEngine._require_prepared). Returns the world ids whose receipt was refreshed."""
    numbers = set(numbers)
    refreshed = []
    try:
        paths = sorted(workshop.state.glob("prepared-*.json"))
    except OSError:
        return refreshed
    for path in paths:
        world_id = path.name[len("prepared-"):-len(".json")]
        try:
            receipt = read_record(path)
            listed = receipt["mods"]
            if not isinstance(listed, list) or not numbers & {item.get("id") for item in listed}:
                continue
            fresh = []
            for item in listed:
                now = read_record(workshop._receipt(item["id"]))
                if (not isinstance(now, dict) or now.get("id") != item["id"]
                        or (item["id"] not in numbers and now != item)):
                    fresh = None
                    break
                fresh.append(now)
            if fresh is not None and fresh != listed:
                write_record(path, {**receipt, "mods": fresh})
                refreshed.append(world_id)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, PrepareError):
            continue
    return refreshed


def world_report(install, world_id):
    """(WorldReport, Scope) for a stopped world prepared on this PC, each mod as installed now; None otherwise.

    The command worker sends it like the report after a command (worlds/report), so sharever.app's
    worlds/host-mods tells the world's players the versions their next join needs."""
    from .ark_studio import StudioEngine
    from .ark_studio_config import Configuration, Preparation, Scope

    if not _world_id(world_id):
        return None
    try:
        plan = read_record(Path(install) / "studio" / f"prepared-{world_id}.json")["plan"]
        identity, revision, epoch = plan["scope"]
        scope = Scope(identity, revision, epoch)
        mods = tuple(plan["order"])
        if identity != world_id or any(not isinstance(item, str) or not MOD_ID.fullmatch(item) for item in mods):
            return None
        preparation = Preparation(scope, plan["map"], plan["branch"], mods)
        report = StudioEngine(install).world_report(Configuration(preparation, mods, (), ("", "")))
    except (OSError, ValueError, KeyError, TypeError, PrepareError):
        return None
    return report, scope
