"""Old versions of the ARK mods Connect installed, kept on this PC so a world can still be matched.

A world's host keeps the mod versions the world started with until it restarts. When this PC updates a mod,
or switches it to the version another world runs, the files that are replaced move here instead of being
deleted. A host that hasn't restarted yet can then still be matched: switching back is a move on the same
drive, and every kept file is checked against the fingerprint taken when it was installed before anything in
ARK's Mods folder moves.

Everything lives in ARK's ShooterGame/Saved/.sharever-mods, next to Connect's receipts: the same drive as the
Mods folder, so every move is a rename.

    store/<id>/<version>/content      the mod's folder as it was installed
    store/<id>/<version>/descriptor   its .mod file
    store/<id>/<version>/entry.json   {"id", "version", "sha", "size", "keptAt"}
    store/.incoming/<random>/         a keep under way: finished by one rename, dropped after a crash
    store.json                        {"limit": bytes}, once the player raised the limit
    kept-for/<world id>.json          {"worldId", "at", "mods": {id: version}}: the versions a world last ran
                                      well with on this PC (protect()); removed once the world is gone (forget())
    kept-lost.json                    {"lost": [{"id", "version", "worlds", "at"}]}: protected copies that failed
                                      their check and were removed, until the world runs well again

One old version per mod, plus the versions a world on this PC last ran well with: those are protected and never
deleted by Connect on its own, not by a newer kept version, not when the limit is reached, not when an update
runs without keeping old files. The other kept versions together stay under the limit (10 GB unless the player
raises it): one that doesn't fit isn't kept. Installed mods don't count. A swap in ARK's Mods folder uses the same intent record as every
other install (ark_workshop.Workshop.recover rolls a crashed one back), so a crash or a cancel never leaves a
mod half swapped and receipts always describe the files in place. Blocking: call from a worker thread.
"""

import logging
import os
import re
import functools
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .ark_studio_config import MOD_ID
from .ark_workshop import _cook, counter, descriptor, fingerprint, moved, reading, stat_signature
from .ark_worlds import read_record, write_record
from .preparation_io import PrepareCancelled, PrepareError, check_cancel, move
from .server_preparation import _check_path

log = logging.getLogger(__name__)

_LOCKS = {}
_LOCKS_LOCK = threading.Lock()


def _lock_for(root):
    """One lock per store folder, shared by every ModStore of it: Clear old files (its own thread) and a mods job
    never move or delete the same files at once (22 Dec review)."""
    key = os.path.normcase(os.path.abspath(root))
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(key, threading.RLock())


def _locked(method):
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with _lock_for(self.root):
            return method(self, *args, **kwargs)
    return run

GIB = 1024**3
LIMIT = 10 * GIB          # the old versions together, unless the player raised it (board 20)
MOST = 4096 * GIB         # the highest limit Connect accepts
STORE = "store"
INCOMING = ".incoming"
ENTRY = "entry.json"
KEEP = "keep.json"        # in an install job: the replaced files go to the store once the swap is done
_VERSION = re.compile(r"[1-9][0-9]{0,19}")
_SHA = re.compile(r"[a-f0-9]{64}")
_JOB = re.compile(r"mod-txn-[a-f0-9]{32}")
_HEX = re.compile(r"[a-f0-9]{32}")
_WORLD = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}")
KEPT_FOR = "kept-for"     # kept-for/<world id>.json: the versions each world last ran well with
LOST = "kept-lost.json"   # protected copies that failed their check (M36), shown on the world's Mods tab
MOST_LOST = 50
NOT_KEPT = "That version isn’t kept on this PC any more."
CHANGED = ("The kept copy of mod {number} changed on disk, so Connect removed it. ARK’s own mods are as they were.")


def size_of(root):
    """Bytes of every file under ``root`` (links not followed)."""
    total = 0
    try:
        for folder, _, names in os.walk(root, followlinks=False):
            for name in names:
                try:
                    total += (Path(folder) / name).lstat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


@dataclass(frozen=True)
class Kept:
    """One old version of a mod in the store."""

    id: str
    version: str
    sha: str
    size: int
    kept_at: float
    path: Path


def _entry(path, number=None, version=None):
    """The Kept for a store folder (or a job folder carrying one), or None when anything is off."""
    try:
        record = read_record(path / ENTRY)
    except (OSError, ValueError, PrepareError):
        return None
    if not isinstance(record, dict):
        return None
    mod, kept_version, sha = record.get("id"), record.get("version"), record.get("sha")
    size, kept_at = record.get("size"), record.get("keptAt")
    if (not isinstance(mod, str) or not MOD_ID.fullmatch(mod) or not isinstance(kept_version, str)
            or not _VERSION.fullmatch(kept_version) or not isinstance(sha, str) or not _SHA.fullmatch(sha)
            or type(size) is not int or size < 0 or not isinstance(kept_at, (int, float)) or isinstance(kept_at, bool)):
        return None
    if (number is not None and mod != number) or (version is not None and kept_version != version):
        return None
    try:
        _check_path(path / "content")
        _check_path(path / "descriptor")
        if not (path / "content").is_dir() or not (path / "descriptor").is_file():
            return None
    except (OSError, PrepareError):
        return None
    return Kept(mod, kept_version, sha, size, float(kept_at), path)


class ModStore:
    """The old-version store in ARK's ``.sharever-mods`` folder (``state``)."""

    def __init__(self, state, now=time.time):
        self.state = Path(state)
        self.root = self.state / STORE
        self.settings = self.state / "store.json"
        self.now = now

    # The limit ---------------------------------------------------------------------------------------
    @property
    def limit(self):
        try:
            record = read_record(self.settings)
        except (OSError, ValueError, PrepareError):
            record = None
        value = record.get("limit") if isinstance(record, dict) else None
        return value if type(value) is int and LIMIT <= value <= MOST else LIMIT

    def set_limit(self, size):
        """Only ever on the player's own choice (board 20's "Raise the limit")."""
        if type(size) is not int or not LIMIT <= size <= MOST:
            raise ValueError("The limit is out of range.")
        self.state.mkdir(parents=True, exist_ok=True)
        write_record(self.settings, {"limit": size})

    # Reading -----------------------------------------------------------------------------------------
    def entries(self):
        """Every old version kept, checked, oldest first."""
        found = []
        try:
            _check_path(self.root)
            mods = sorted(os.listdir(self.root)) if self.root.is_dir() else []
        except (OSError, PrepareError):
            return []
        for number in mods:
            folder = self.root / number
            if not MOD_ID.fullmatch(number) or not folder.is_dir():
                continue
            try:
                versions = sorted(os.listdir(folder))
            except OSError:
                continue
            for version in versions:
                if _VERSION.fullmatch(version):
                    kept = _entry(folder / version, number, version)
                    if kept is not None:
                        found.append(kept)
        return sorted(found, key=lambda kept: (kept.kept_at, kept.id))

    def versions(self, number):
        """{version: Kept} of mod ``number``."""
        return {kept.version: kept for kept in self.entries() if kept.id == number}

    def get(self, number, version):
        if not MOD_ID.fullmatch(str(number)) or not _VERSION.fullmatch(str(version)):
            return None
        return _entry(self.root / number / version, number, version)

    def has(self, number, version):
        return self.get(number, version) is not None

    def used(self):
        return sum(kept.size for kept in self.entries())

    def protected(self):
        """{(mod id, version): (world id, …)}: the versions each world on this PC last ran well with (protect()).
        Read from kept-for/; a record that can't be read protects nothing."""
        folder = self.state / KEPT_FOR
        try:
            _check_path(folder)
            names = sorted(os.listdir(folder)) if folder.is_dir() else []
        except (OSError, PrepareError):
            return {}
        found = {}
        for name in names:
            world = name[:-5] if name.endswith(".json") else ""
            if not _WORLD.fullmatch(world):
                continue
            try:
                record = read_record(folder / name)
            except (OSError, ValueError, PrepareError):
                continue
            mods = record.get("mods") if isinstance(record, dict) and record.get("worldId") == world else None
            for number, version in (mods.items() if isinstance(mods, dict) else ()):
                if (isinstance(number, str) and MOD_ID.fullmatch(number) and isinstance(version, str)
                        and _VERSION.fullmatch(version)):
                    found.setdefault((number, version), []).append(world)
        return {key: tuple(worlds) for key, worlds in found.items()}

    def is_protected(self, number, version):
        return (number, version) in self.protected()

    def protected_worlds(self):
        """The world ids that have a kept-for record on this PC."""
        folder = self.state / KEPT_FOR
        try:
            _check_path(folder)
            names = os.listdir(folder) if folder.is_dir() else []
        except (OSError, PrepareError):
            return set()
        return {name[:-5] for name in names if name.endswith(".json") and _WORLD.fullmatch(name[:-5])}

    @_locked
    def forget(self, world_id):
        """World ``world_id`` is gone from this PC (deleted here, deleted on sharever.app, or another PC hosts it
        now): its versions are ordinary old versions again. Only ever on a definite answer. True when a record
        went."""
        if not isinstance(world_id, str) or not _WORLD.fullmatch(world_id):
            return False
        path = self.state / KEPT_FOR / f"{world_id}.json"
        _check_path(path)
        existed = os.path.lexists(path)
        path.unlink(missing_ok=True)
        self._drop_lost(world_id)
        if existed:
            log.info("A gone world's last known good mod versions are ordinary old versions now (code M37)")
        return existed

    def lost(self):
        """[{"id", "version", "worlds", "at"}]: protected copies that failed their check and were removed."""
        try:
            record = read_record(self.state / LOST)
        except (OSError, ValueError, PrepareError):
            return []
        items = record.get("lost") if isinstance(record, dict) else None
        found = []
        for item in items if isinstance(items, list) else ():
            if (isinstance(item, dict) and isinstance(item.get("id"), str) and MOD_ID.fullmatch(item["id"])
                    and isinstance(item.get("version"), str) and _VERSION.fullmatch(item["version"])
                    and isinstance(item.get("worlds"), list)
                    and all(isinstance(world, str) and _WORLD.fullmatch(world) for world in item["worlds"])
                    and isinstance(item.get("at"), (int, float)) and not isinstance(item.get("at"), bool)):
                found.append({"id": item["id"], "version": item["version"], "worlds": list(item["worlds"]),
                              "at": float(item["at"])})
        return found

    @_locked
    def note_lost(self, number, version):
        """A protected copy failed its fingerprint check and was removed (code M36): noted for the Mods tab."""
        worlds = list(self.protected().get((number, version), ()))
        if not worlds:
            return
        log.warning("A kept version a world last ran well with failed its check and was removed (code M36)")
        items = [item for item in self.lost() if (item["id"], item["version"]) != (number, version)]
        items.append({"id": number, "version": version, "worlds": worlds, "at": self.now()})
        self.state.mkdir(parents=True, exist_ok=True)
        write_record(self.state / LOST, {"lost": items[-MOST_LOST:]})

    def _drop_lost(self, world_id):
        items = self.lost()
        kept = [item for item in items if world_id not in item["worlds"]]
        if kept != items:
            write_record(self.state / LOST, {"lost": kept})

    @_locked
    def protect(self, world_id, versions):
        """World ``world_id`` ran well on this PC with ``versions`` ({mod id: version}): from now on these are its
        last known good versions, never deleted by Connect on its own. Replaces what the world had before (those
        versions are ordinary old versions again). One atomic write: a crash leaves the old record or the new."""
        if not isinstance(world_id, str) or not _WORLD.fullmatch(world_id):
            raise ValueError("Invalid world id.")
        mods = {number: version for number, version in dict(versions).items()
                if isinstance(number, str) and MOD_ID.fullmatch(number) and isinstance(version, str)
                and _VERSION.fullmatch(version)}
        folder = self.state / KEPT_FOR
        _check_path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        write_record(folder / f"{world_id}.json", {"worldId": world_id, "at": self.now(), "mods": mods})
        self._drop_lost(world_id)   # it ran well again: what was lost before no longer matters

    def projected(self, keep=(), take=(), guarded=None):
        """Bytes the store would hold after keeping ``keep`` ([(id, version, size)]: the files an update or a
        switch replaces) and handing out ``take`` ([(id, version)]: the versions switched back in). A kept
        version replaces the mod's older one unless that one is protected; a version already kept isn't kept
        twice. ``guarded``: protected() when the caller has it already."""
        guarded = self.protected() if guarded is None else guarded
        entries = {(kept.id, kept.version): kept for kept in self.entries()}
        for number, version in take:
            entries.pop((number, version), None)
        for number, version, size in keep:
            if (number, version) in entries:
                continue
            for key in [key for key in entries if key[0] == number and key not in guarded]:
                entries.pop(key)
            entries[(number, version)] = Kept(number, version, "0" * 64, max(0, int(size or 0)), 0.0, Path())
        return sum(kept.size for kept in entries.values())

    # Changing ----------------------------------------------------------------------------------------
    @_locked
    def keep(self, number, version, sha, content, mod_file):
        """Move a replaced version (its folder ``content`` and .mod file ``mod_file``, on this drive) into the
        store. The mod's older kept version goes, unless a world last ran well with it. Returns the Kept, or None
        when nothing was kept (that version is kept already, the record is off, or it would take the store over
        its limit): the caller removes the files then. A protected version is always kept, also over the limit.
        The limit only ever grows on the player's own choice (board 20)."""
        if (not MOD_ID.fullmatch(str(number)) or not _VERSION.fullmatch(str(version))
                or not _SHA.fullmatch(str(sha))):
            return None
        if self.has(number, version):
            return None
        for path in (self.root, content, mod_file):
            _check_path(path)
        if not content.is_dir() or not mod_file.is_file():
            return None
        size = size_of(content) + mod_file.stat().st_size
        guarded = self.protected()
        if (number, version) in guarded:
            log.info("Kept a version a world last ran well with (code M35)")
        elif self.projected(keep=[(number, version, size)], guarded=guarded) > self.limit:
            log.info("An old mod version wasn't kept: the store is at its limit (code M34)")
            return None
        incoming = self.root / INCOMING / uuid.uuid4().hex
        incoming.mkdir(parents=True)
        move(content, incoming / "content")
        move(mod_file, incoming / "descriptor")
        write_record(incoming / ENTRY, {"id": number, "version": version, "sha": sha, "size": size,
                                        "keptAt": self.now()})
        return self._place(incoming, number, version, guarded)

    def _place(self, folder, number, version, guarded=None):
        """Move a complete entry folder to store/<id>/<version>; the mod's other kept versions go, except the
        protected ones (a world last ran well with them). ``guarded``: protected() when the caller read it already
        in this operation (the kept-for records are read once an operation)."""
        guarded = self.protected() if guarded is None else guarded
        older = [kept for kept in self.entries() if kept.id == number and kept.version != version
                 and (kept.id, kept.version) not in guarded]
        target = self.root / number / version
        _check_path(target)
        if os.path.lexists(target):   # left by a crash half way: the newer copy wins
            shutil.rmtree(target, ignore_errors=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        move(folder, target)
        for kept in older:
            shutil.rmtree(kept.path, ignore_errors=True)
        log.info("Kept an old version of a mod (code M30): %d version(s) on this PC", len(self.entries()))
        return _entry(target, number, version)

    @_locked
    def take(self, number, version, stage):
        """Move a kept version to ``stage`` (a job folder in the state folder) for a switch. Returns its Kept."""
        kept = self.get(number, version)
        if kept is None:
            raise PrepareError(NOT_KEPT)
        _check_path(stage)
        move(kept.path, stage)
        try:
            kept.path.parent.rmdir()   # the mod's folder in the store, when that was its only version
        except OSError:
            pass
        return Kept(kept.id, kept.version, kept.sha, kept.size, kept.kept_at, stage)

    @_locked
    def put_back(self, stage):
        """A switch that didn't happen: the kept version goes back where it was. False when it can't."""
        kept = _entry(stage)
        if kept is None:
            return False
        for leftover in (stage / KEEP, stage / "backup"):
            try:
                if leftover.is_dir():
                    leftover.rmdir()   # only ever empty here: a rolled back swap moved its files back
                else:
                    leftover.unlink(missing_ok=True)
            except OSError:
                return False
        if self.has(kept.id, kept.version):
            shutil.rmtree(stage, ignore_errors=True)
            return True
        self._place(stage, kept.id, kept.version)
        return True

    @_locked
    def drop(self, number):
        """Remove the kept versions of mod ``number``, except the protected ones."""
        guarded = self.protected()
        for kept in self.entries():
            if kept.id == number and (kept.id, kept.version) not in guarded:
                shutil.rmtree(kept.path, ignore_errors=True)
        try:
            (self.root / number).rmdir()
        except OSError:
            pass

    @_locked
    def clear(self):
        """Remove every kept version (Settings: Clear old files): only ever on the player's own click. The
        versions a world last ran well with stay."""
        guarded = self.protected()
        for kept in self.entries():
            if (kept.id, kept.version) not in guarded:
                shutil.rmtree(kept.path, ignore_errors=True)
        shutil.rmtree(self.root / INCOMING, ignore_errors=True)
        try:
            for folder in self.root.iterdir():
                if folder.is_dir() and MOD_ID.fullmatch(folder.name):
                    try:
                        folder.rmdir()
                    except OSError:
                        pass
        except OSError:
            pass

    @_locked
    def recover(self, workshop):
        """Finish or undo what a crash interrupted. Call only between jobs, after ``workshop.recover()``:

        - a keep under way (store/.incoming): placed when it is complete, else removed;
        - a switch whose swap never committed (a job folder that still carries its entry.json): the kept
          version goes back into the store;
        - a committed update or switch whose replaced files weren't kept yet (keep.json): kept now.

        Job folders an unfinished intent still points to are left alone: Workshop.recover owns them."""
        incoming = self.root / INCOMING
        try:
            _check_path(incoming)   # never a link: what it points to is not Connect's to delete
            leftovers = list(incoming.iterdir()) if incoming.is_dir() else []
        except (OSError, PrepareError):
            leftovers = []
        for folder in leftovers:
            try:
                _check_path(folder)
                if not folder.is_dir():
                    continue
            except (OSError, PrepareError):
                continue
            kept = _entry(folder) if _HEX.fullmatch(folder.name) else None
            if kept is not None and not self.has(kept.id, kept.version):
                try:
                    self._place(folder, kept.id, kept.version)
                    continue
                except (OSError, PrepareError):
                    pass
            shutil.rmtree(folder, ignore_errors=True)
        if os.path.lexists(workshop.intent):
            return   # an install that Workshop.recover couldn't finish yet: its job folders stay as they are
        try:
            stages = sorted(path for path in workshop.state.glob("mod-txn-*") if path.is_dir())
        except OSError:
            stages = []
        for stage in stages:
            if not _JOB.fullmatch(stage.name):
                continue
            try:
                settle(workshop, self, stage)
            except (OSError, ValueError, PrepareError):
                log.warning("A kept mod version couldn't be put back after a stop (code M31)", exc_info=True)


def _receipt_job(workshop, number):
    try:
        receipt = read_record(workshop._receipt(number))
    except (OSError, ValueError, PrepareError):
        return None
    return receipt.get("job") if isinstance(receipt, dict) and receipt.get("id") == number else None


def settle(workshop, store, stage):
    """After a job folder's swap committed or rolled back: keep what keep.json names, or put a switch's kept
    version back. Leaves the folder itself for ClientMods.clean()."""
    record = None
    try:
        record = read_record(stage / KEEP)
    except (OSError, ValueError, PrepareError):
        record = None
    number = record.get("id") if isinstance(record, dict) else None
    if isinstance(number, str) and MOD_ID.fullmatch(number) and _receipt_job(workshop, number) == stage.name:
        backups = stage / "backup"
        if (backups / "0").is_dir() and (backups / "1").is_file():
            store.keep(number, str(record.get("version")), str(record.get("sha")), backups / "0", backups / "1")
        (stage / KEEP).unlink(missing_ok=True)
        return
    (stage / KEEP).unlink(missing_ok=True)
    if (stage / ENTRY).is_file():
        try:
            switched = read_record(stage / ENTRY).get("id")
        except (OSError, ValueError, PrepareError, AttributeError):
            switched = None
        if isinstance(switched, str) and MOD_ID.fullmatch(switched) and _receipt_job(workshop, switched) == stage.name:
            # the switch committed (its files are in ARK's Mods folder now): nothing goes back to the store
            (stage / ENTRY).unlink(missing_ok=True)
            return
        store.put_back(stage)


# Swapping files in ARK's Mods folder -----------------------------------------------------------------
def swap(workshop, number, version, sha, stage, guard, cancel, keep=None):
    """Put ``stage``'s files (content/ and descriptor, already checked to have fingerprint ``sha``) in place of
    mod ``number``. Exactly like ark_workshop.Workshop._publish: an intent record first, the old files into
    stage/backup, a check of the files in place, then the receipt. Anything going wrong rolls back.

    ``guard()`` runs right before the first file moves (ARK may have opened while the files were staged).
    ``keep`` is (version, sha) of the files being replaced, when they were exactly what Connect installed:
    keep.json says so, so that settle() keeps them in the store even after a crash."""
    targets = workshop._targets(number)
    fresh = (stage / "content", stage / "descriptor")
    _check_path(workshop.content)
    workshop.content.mkdir(exist_ok=True)
    for path in (*targets, *fresh):
        _check_path(path)
    backups = stage / "backup"
    backups.mkdir(exist_ok=True)
    had = [target.exists() for target in targets]
    if keep is not None and had[0] and had[1]:
        write_record(stage / KEEP, {"id": number, "version": keep[0], "sha": keep[1]})
    guard()
    check_cancel(cancel)
    write_record(workshop.intent, {"job": stage.name, "id": number, "had": had})
    try:
        for index, (staged, target) in enumerate(zip(fresh, targets)):
            if had[index]:
                move(target, backups / str(index), cancel)
            move(staged, target, cancel)
        # The staged files were read in full just before; renamed here, they are read again only if a name, a
        # size, a change time or a file's id differs (ark_workshop.moved).
        moved(fresh, targets)
        if fingerprint(*targets, cancel=cancel) != sha:
            raise PrepareError("The installed Workshop item did not match its staged files.")
        receipt = {"id": number, "version": version, "sha": sha, "job": stage.name}
        write_record(workshop._receipt(number), receipt)
        workshop.intent.unlink(missing_ok=True)
    except BaseException:
        workshop.recover()
        raise
    try:
        workshop.verified[number] = (stat_signature(*targets), receipt)   # just checked: no second full read
    except (OSError, PrepareError):
        pass
    return receipt


def _installed(workshop, number, cancel=None):
    """The receipt of mod ``number`` when the files in place are exactly what Connect installed, else None."""
    try:
        receipt = workshop.installed(number, cancel)
    except PrepareCancelled:
        raise
    except (OSError, ValueError, KeyError, TypeError, PrepareError):
        return None
    if (isinstance(receipt, dict) and receipt.get("id") == number and isinstance(receipt.get("version"), str)
            and _VERSION.fullmatch(receipt["version"]) and isinstance(receipt.get("sha"), str)
            and _SHA.fullmatch(receipt["sha"])):
        return receipt
    return None


def _guarded(store, number, guarded=None):
    """True when some version of mod ``number`` is protected: then even an update without keeping old files
    keeps the version it replaces if a world last ran well with it. ``guarded``: protected() read already."""
    try:
        return any(key[0] == number for key in (store.protected() if guarded is None else guarded))
    except (OSError, ValueError, PrepareError):
        return False


def _replaced(workshop, store, number, cancel, keep_old):
    """The receipt of the files an update or a switch replaces when they are to be kept: always with
    ``keep_old``, else only when a world last ran well with that version. The kept-for records are read once."""
    if keep_old:
        return _installed(workshop, number, cancel)
    try:
        guarded = store.protected()
    except (OSError, ValueError, PrepareError):
        guarded = {}
    if not _guarded(store, number, guarded):
        return None
    old = _installed(workshop, number, cancel)
    if old is not None and (number, old["version"]) not in guarded:
        return None
    return old


def publish(workshop, store, number, version, source, cancel, guard, keep_old=True):
    """ClientWorkshop._publish: stage the downloaded mod, then swap it in (swap()). With ``keep_old`` the
    version it replaces moves to the store, when it is exactly what Connect installed; without it only when a
    world last ran well with it (protected)."""
    guard()
    old = _replaced(workshop, store, number, cancel, keep_old)
    job = "mod-txn-" + uuid.uuid4().hex
    stage = workshop.state / job
    tell = getattr(workshop, "tell", None) or (lambda *args, **kwargs: None)
    with TemporaryDirectory(prefix="mod-staging-", dir=workshop.state) as workspace:
        folder = Path(workspace)
        stage_name = getattr(workshop, "unpacking", "Unpacking")
        tell(stage_name, 0, None, number)
        size = _cook(source, folder / "content", cancel,
                     progress=lambda done, total: tell(stage_name, done, total, number))
        getattr(workshop, "source_ok", lambda: None)()   # what was read is still what Steam's record names
        payload = descriptor(number, folder / "content")
        with (folder / "descriptor").open("xb") as file:
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        tell("Installing", 0, size, number)
        with reading(counter(lambda done, total: tell("Installing", done, total, number), size)):
            sha = fingerprint(folder / "content", folder / "descriptor", cancel=cancel)
        check_cancel(cancel)
        move(folder, stage, cancel)
    moved((folder / "content", folder / "descriptor"), (stage / "content", stage / "descriptor"))
    keep = (old["version"], old["sha"]) if old is not None and old["version"] != version else None
    receipt = swap(workshop, number, version, sha, stage, guard, cancel, keep)
    measured = getattr(workshop, "measured", None)
    if callable(measured):
        measured(number, version, size)
    _settle_now(workshop, store, stage)
    return receipt


def restore(workshop, store, number, version, cancel, guard, keep_old=True):
    """Switch mod ``number`` to the old ``version`` kept in the store: no download. The kept files are checked
    against their fingerprint before anything in ARK's Mods folder moves; the files they replace are kept in
    turn (with ``keep_old``, and always when a world last ran well with them), so switching back again is just
    as quick."""
    guard()
    workshop.recover(cancel)
    current = _installed(workshop, number, cancel)
    if current is not None and current["version"] == version:
        return current   # already in place
    old = current if keep_old or (current is not None and store.is_protected(number, current["version"])) \
        else None
    stage = workshop.state / ("mod-txn-" + uuid.uuid4().hex)
    kept = store.take(number, version, stage)
    try:
        matches = fingerprint(stage / "content", stage / "descriptor", cancel=cancel) == kept.sha
    except PrepareCancelled:
        store.put_back(stage)
        raise
    except (OSError, PrepareError):
        matches = False
    if not matches:
        shutil.rmtree(stage, ignore_errors=True)
        log.warning("A kept mod version failed its check and was removed (code M32)")
        try:
            store.note_lost(number, version)
        except (OSError, ValueError, PrepareError):
            log.warning("A lost kept version couldn't be noted (code M36)", exc_info=True)
        raise PrepareError(CHANGED.format(number=number))
    keep = (old["version"], old["sha"]) if old is not None else None
    try:
        receipt = swap(workshop, number, version, kept.sha, stage, guard, cancel, keep)
    except BaseException:
        if not os.path.lexists(workshop.intent):   # rolled back or nothing moved: the kept version goes back
            try:
                settle(workshop, store, stage)
            except (OSError, ValueError, PrepareError):
                log.warning("A kept mod version couldn't be put back (code M31)", exc_info=True)
        raise
    (stage / ENTRY).unlink(missing_ok=True)   # it describes the files now in place, not a kept version
    _settle_now(workshop, store, stage)
    return receipt


def _settle_now(workshop, store, stage):
    """Keep the replaced files right after a committed swap (a failure here only loses the old copy)."""
    try:
        settle(workshop, store, stage)
    except (OSError, ValueError, PrepareError):
        log.warning("The replaced mod files couldn't be kept (code M33)", exc_info=True)
    shutil.rmtree(stage, ignore_errors=True)
