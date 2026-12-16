"""Verified, versioned copies ("snapshots") of a local ARK world's save files.

Layout, under the world's managed root (World.install):

    worlds/<world key>/snapshots/<seq:06d>-<UTC yyyymmddThhmmssZ>/
        manifest.json
        <the world's .ark map, .arkprofile and .arktribe files>
    worlds/<world key>/snapshots/sequence.json   {"version": 1, "last": <seq>}
    worlds/<world key>/history.jsonl             one line per restore

The monotonic ``seq`` is the only ordering authority; file and folder times
are informational. A snapshot is built in a ``.partial`` folder, fsynced,
re-read and hash-verified, and only then renamed into place, so a folder
without the suffix always holds a complete, verified snapshot.
"""

import hashlib
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .ark_worlds import current_map_file, save_stamp
from .preparation_io import PrepareError, replace_file
from .server_preparation import _check_path, _plain

# Retention. Automatic copies (Connect's timer or ARK's own autosave) are
# thinned; manual, pre-stop, pre-restore, handoff and pre-import copies are kept until the disk cap.
# "handoff" is a copy received from another host (world_handoff); it keeps that host's seq.
KEEP_AUTOMATIC = 10            # newest automatic snapshots always kept
KEEP_DAILY_DAYS = 7            # plus the newest automatic snapshot of each of the last 7 UTC days
DISK_CAP_BYTES = 20 * 1024**3  # all snapshots of one world together, at most
# 0.4.9: every Save and stop kept a "pre-stop" copy with no limit but the 20 GB cap. Now the other copies are
# capped too: the newest KEEP_OTHER, those of the last day, and the newest of each kind. The disk cap is
# MIN_CAP_BYTES or CAP_SAVES copies of the newest save, whichever is more, never above DISK_CAP_BYTES.
KEEP_OTHER = 10
KEEP_RECENT_HOURS = 24
CAP_SAVES = 8
MIN_CAP_BYTES = 2 * 1024**3
TIDY_AUTOMATIC = 3             # Clean up old backups keeps this many automatic copies (and the newest of each kind)
AUTOMATIC = frozenset({"automatic", "autosave"})
# "fork": what a running host saved when another PC took the world over (0.4.8). Kept on this PC only: it is
# never packed, offered or started (the world's epoch here is retired), only shown under Details.
REASONS = frozenset({"manual", "pre-stop", "pre-restore", "handoff", "pre-import", "pre-delete", "fork"}) | AUTOMATIC

MANIFEST = "manifest.json"
_FOLDER = re.compile(r"([0-9]{6})-([0-9]{8}T[0-9]{6}Z)")
_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Snapshot:
    seq: int
    parent: int | None
    created_at: str
    reason: str
    map: str
    server_build: str | None
    size_bytes: int
    files: tuple  # ((name, size, sha256, mtime_ns), ...)
    path: Path

    def source_matches(self, stamp):
        """True when ``stamp`` (from save_stamp) describes exactly the files this snapshot copied."""
        return {(name.casefold(), size, mtime) for name, size, _, mtime in self.files} == {
            (name.casefold(), size, mtime) for name, size, mtime, _ in stamp}


def root(world):
    return Path(world.install) / "worlds" / world.key / "snapshots"


def _safe_dir(path):
    _check_path(path)
    if path.exists() and not path.is_dir():
        raise PrepareError("A world save folder is not a regular folder.")


# The only files a save copy holds: what save_stamp() packs from ARK's save folder (the map's .ark, the
# players' .arkprofile and the tribes' .arktribe). ARK's .bak / .profilebak / numbered .ark backups and
# Connect's sharever-world.json stay behind and never travel.
SAVE_KINDS = (".ark", ".arkprofile", ".arktribe")
# Windows device names, with any extension and in any case ("con.ark", "COM¹.arktribe"): opening one opens the
# device, not a file.
_DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|clock\$|com[0-9\u00b9\u00b2\u00b3]"
                     r"|lpt[0-9\u00b9\u00b2\u00b3])", re.IGNORECASE)
_NOT_IN_NAMES = set('<>:"/\\|?*') | {chr(code) for code in range(32)} | {"\x7f"}
NAME_REFUSED = "R26"   # log code: a save copy named a file that isn't a save file


def _plain_name(name):
    """True for the name of a save file a world copy may hold: one plain Windows file name (no folder, no
    device, no trailing dot or space, nothing Windows forbids) of one of SAVE_KINDS."""
    if not isinstance(name, str) or not 1 <= len(name) <= 200:
        return False
    if any(char in _NOT_IN_NAMES for char in name) or name[-1] in ". " or name in (".", ".."):
        return False
    if _DEVICE.fullmatch(name.split(".", 1)[0].rstrip(" ")):
        return False
    stem, dot, kind = name.rpartition(".")
    return bool(dot) and bool(stem.strip(" .")) and "." + kind.casefold() in SAVE_KINDS


def refused_names(names):
    """The names among ``names`` a world copy may not hold (see _plain_name), for the log."""
    return [name for name in names if not _plain_name(name)]


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(_CHUNK):
            digest.update(block)
    return digest.hexdigest()


_MANIFESTS = {}   # (manifest path, its size and time, the world's key, slot and map) -> Snapshot
_MANIFESTS_KEPT = 512


def _read_manifest(folder, world, parents_checked=False, folder_info=None):
    """``folder``'s snapshot, or None. ``parents_checked``: the snapshots folder and everything above it were
    checked just now (snapshots() checks them once for all its folders), so only this folder and its manifest
    are. A complete snapshot never changes: one read already, the same size and time, isn't parsed again."""
    match = _FOLDER.fullmatch(folder.name)
    if not match:
        return None
    try:
        if parents_checked:
            # ``folder_info``: the folder's own lstat, as the directory listing already had it
            if not _plain(folder_info if folder_info is not None else folder.lstat()):
                raise PrepareError("A snapshot folder is a shortcut.")
            info = (folder / MANIFEST).lstat()
            if not _plain(info):
                raise PrepareError("A snapshot's manifest is a shortcut.")
        else:
            _check_path(folder / MANIFEST)
            info = (folder / MANIFEST).lstat()
        key = (str(folder), info.st_size, info.st_mtime_ns, world.key, world.slot, world.map)
        known = _MANIFESTS.get(key)
        if known is not None:
            return known
        with (folder / MANIFEST).open("rb") as source:
            data = json.loads(source.read(256 * 1024))
        files = tuple((item["name"], item["size"], item["sha256"], item["mtime_ns"]) for item in data["files"])
        snapshot = Snapshot(data["seq"], data["parent"], data["created_at"], data["reason"], data["map"],
                            data.get("server_build"), sum(item[1] for item in files), files, folder)
    except (OSError, ValueError, KeyError, TypeError, PrepareError):
        return None
    if (data.get("version") != 1 or data.get("world") != world.key or data.get("slot") != world.slot
            or snapshot.map != world.map or type(snapshot.seq) is not int or snapshot.seq != int(match[1])
            or snapshot.parent is not None and (type(snapshot.parent) is not int or snapshot.parent >= snapshot.seq)
            or snapshot.reason not in REASONS
            or not all(_plain_name(name) and type(size) is int and size > 0 and type(mtime) is int
                       and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                       for name, size, digest, mtime in files)
            or len({name.casefold() for name, *_ in files}) != len(files)
            or current_map_file(world, tuple((name, size, mtime, 0) for name, size, _, mtime in files)) is None):
        return None
    if len(_MANIFESTS) >= _MANIFESTS_KEPT:
        _MANIFESTS.clear()
    _MANIFESTS[key] = snapshot
    return snapshot


def snapshots(world):
    """Complete snapshots of ``world``, oldest first (by seq). Unreadable folders are skipped."""
    folder = root(world)
    _safe_dir(folder)
    if not folder.exists():
        return []
    found = []
    # _safe_dir checked the folder and everything above it, once for all its snapshot folders; the listing
    # already carries each entry's own attributes (no further look at the disk for them).
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and _FOLDER.fullmatch(entry.name):
                snapshot = _read_manifest(Path(entry.path), world, parents_checked=True,
                                          folder_info=entry.stat(follow_symlinks=False))
                if snapshot is not None:
                    found.append(snapshot)
    return sorted(found, key=lambda item: item.seq)


def last_seq(world):
    """The highest seq this world's snapshots ever used here (0 for none). Reads only."""
    folder = root(world)
    _safe_dir(folder)
    if not folder.exists():
        return 0
    return _last(folder, snapshots(world))


def _last(folder, existing):
    state = folder / "sequence.json"
    last = 0
    try:
        with state.open("rb") as source:
            data = json.loads(source.read(4096))
        if data.get("version") == 1 and type(data.get("last")) is int and data["last"] >= 0:
            last = data["last"]
    except (OSError, ValueError, AttributeError):
        pass
    # Folder names count too, so a lost sequence file can never reuse a number.
    for entry in folder.iterdir():
        match = _FOLDER.fullmatch(entry.name.removesuffix(".partial"))
        if match:
            last = max(last, int(match[1]))
    return max(last, *(item.seq for item in existing), 0)


def _next_seq(folder, existing):
    seq = _last(folder, existing) + 1
    _write_json(folder / "sequence.json", {"version": 1, "last": seq})
    return seq


def _write_json(path, data):
    staged = path.with_name(path.name + ".tmp")
    try:
        with staged.open("w", encoding="utf-8") as target:
            json.dump(data, target, ensure_ascii=True, separators=(",", ":"))
            target.flush()
            os.fsync(target.fileno())
        replace_file(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def _copy(source, target, expected_size):
    with source.open("rb") as reader:
        return _copy_stream(reader, target, expected_size)


def _copy_stream(reader, target, expected_size):
    digest = hashlib.sha256()
    copied = 0
    with target.open("xb") as writer:
        while block := reader.read(_CHUNK):
            copied += len(block)
            if copied > expected_size:
                raise PrepareError("The world changed while Connect copied it. Try again.")
            digest.update(block)
            writer.write(block)
        writer.flush()
        os.fsync(writer.fileno())
    if copied != expected_size:
        raise PrepareError("The world changed while Connect copied it. Try again.")
    return digest.hexdigest()


def _remove_tree(path, base):
    """Delete a snapshot folder that is directly inside ``base`` and contains no links."""
    if path.parent != base or path.is_symlink():
        raise PrepareError("Refusing to remove a folder outside the world's snapshots.")
    for entry in path.iterdir():
        if entry.is_symlink() or not entry.is_file():
            raise PrepareError("A snapshot folder contains an unexpected item.")
    shutil.rmtree(path)


def _clean_partials(folder):
    for entry in folder.iterdir():
        if entry.name.endswith(".partial") and _FOLDER.fullmatch(entry.name.removesuffix(".partial")):
            try:
                _remove_tree(entry, folder)
            except (OSError, PrepareError):
                pass


def take(world, reason, *, server_build=None, stamp=None, now=None, thin=True):
    """Copy the world's current save files into a new verified snapshot.

    Returns (snapshot, created). When the newest snapshot already holds exactly
    these files (same names, sizes and modification times) nothing is copied and
    (newest, False) is returned.
    """
    if reason not in REASONS:
        raise ValueError("Unknown snapshot reason.")
    stamp = save_stamp(world) if stamp is None else stamp
    if current_map_file(world, stamp) is None:
        raise PrepareError("The world hasn’t been saved yet. Play for a bit or press Save, then try again.")
    if refused_names([name for name, *_ in stamp]):
        # Never packed, so never offered to another PC.
        raise PrepareError(f"The world contains an invalid save name. (code {NAME_REFUSED})")
    folder = root(world)
    _safe_dir(folder.parent)
    _safe_dir(folder)
    folder.mkdir(parents=True, exist_ok=True)
    _check_path(folder)
    _clean_partials(folder)
    existing = snapshots(world)
    if existing and existing[-1].source_matches(stamp):
        return existing[-1], False
    size = sum(entry[1] for entry in stamp)
    if shutil.disk_usage(folder).free < size + 512 * 1024**2:
        raise PrepareError("There isn’t enough free space to keep a copy of this save. Free some space and try "
                           "again.")
    seq = _next_seq(folder, existing)
    moment = now or datetime.now(timezone.utc)
    name = f"{seq:06d}-{moment.strftime('%Y%m%dT%H%M%SZ')}"
    staged = folder / (name + ".partial")
    staged.mkdir()
    try:
        files = []
        for entry, length, mtime, _ in stamp:
            source = world.directory / entry
            _check_path(source)
            files.append({"name": entry, "size": length, "sha256": _copy(source, staged / entry, length),
                          "mtime_ns": mtime})
        if save_stamp(world) != stamp:
            raise PrepareError("ARK saved the world again while Connect copied it. Try again.")
        manifest = {"version": 1, "world": world.key, "slot": world.slot, "map": world.map,
                    "server_build": server_build, "seq": seq,
                    "parent": existing[-1].seq if existing else None,
                    "created_at": moment.isoformat().replace("+00:00", "Z"), "reason": reason, "files": files}
        _write_json(staged / MANIFEST, manifest)
        for item in files:  # re-read what is on disk, not what was written
            if _hash(staged / item["name"]) != item["sha256"]:
                raise PrepareError("A world copy didn’t pass Connect’s check.")
        staged.rename(folder / name)
    except BaseException:
        try:
            _remove_tree(staged, folder)
        except (OSError, PrepareError):
            pass
        raise
    snapshot = _read_manifest(folder / name, world)
    if snapshot is None:
        raise PrepareError("A world copy didn’t pass Connect’s check.")
    if thin:
        prune(world)
    return snapshot, True


def receive(world, seq, files, open_file, *, reason="handoff", server_build=None, created_at=None, now=None):
    """Store save files that came from elsewhere as snapshot ``seq`` of ``world`` (no ARK files are touched).

    ``files`` are (name, size, sha256, mtime_ns); ``open_file(name)`` returns a binary stream of one.
    ``seq`` must be higher than every seq this world used here, so the received copy is the newest.
    Built and verified in a ``.partial`` folder like take(). Returns the Snapshot.
    """
    if reason not in REASONS:
        raise ValueError("Unknown snapshot reason.")
    if type(seq) is not int or seq < 1:
        raise PrepareError("The world copy has an invalid version number.")
    files = tuple(files)
    refused = refused_names([name for name, *_ in files])
    if refused:
        # Refused whole, before anything is written, not even a folder (security review L2).
        logging.getLogger("sharever_connect.world_saves").warning(
            "Received save refused (code %s): %d file name(s) a save can't have: %s", NAME_REFUSED, len(refused),
            ", ".join(repr(str(name)[:40]) for name in refused[:5]))
        raise PrepareError(f"The world copy holds a file that isn’t a save file, so Connect didn’t keep any of it. "
                           f"(code {NAME_REFUSED})")
    folder = root(world)
    _safe_dir(folder.parent)
    _safe_dir(folder)
    folder.mkdir(parents=True, exist_ok=True)
    _check_path(folder)
    _clean_partials(folder)
    existing = snapshots(world)
    if seq <= _last(folder, existing):
        raise PrepareError("This PC already has the same or a newer save of this world.")
    if (not files
            or len({name.casefold() for name, *_ in files}) != len(files)
            or current_map_file(world, tuple((name, size, mtime, 0) for name, size, _, mtime in files)) is None):
        raise PrepareError("The world copy doesn’t contain this world’s map.")
    if shutil.disk_usage(folder).free < sum(item[1] for item in files) + 512 * 1024**2:
        raise PrepareError("There isn’t enough free space to keep a copy of this save. Free some space and try "
                           "again.")
    moment = now or datetime.now(timezone.utc)
    name = f"{seq:06d}-{moment.strftime('%Y%m%dT%H%M%SZ')}"
    staged = folder / (name + ".partial")
    staged.mkdir()
    try:
        for entry, size, digest, _ in files:
            with open_file(entry) as reader:
                if _copy_stream(reader, staged / entry, size) != digest:
                    raise PrepareError("A world file didn’t pass Connect’s check.")
        manifest = {"version": 1, "world": world.key, "slot": world.slot, "map": world.map,
                    "server_build": server_build, "seq": seq,
                    "parent": existing[-1].seq if existing else None,
                    "created_at": created_at or moment.isoformat().replace("+00:00", "Z"), "reason": reason,
                    "files": [{"name": entry, "size": size, "sha256": digest, "mtime_ns": mtime}
                              for entry, size, digest, mtime in files]}
        _write_json(staged / MANIFEST, manifest)
        for entry, _, digest, _ in files:
            if _hash(staged / entry) != digest:
                raise PrepareError("A world copy didn’t pass Connect’s check.")
        _write_json(folder / "sequence.json", {"version": 1, "last": seq})
        staged.rename(folder / name)
    except BaseException:
        try:
            _remove_tree(staged, folder)
        except (OSError, PrepareError):
            pass
        raise
    snapshot = _read_manifest(folder / name, world)
    if snapshot is None:
        raise PrepareError("A world copy didn’t pass Connect’s check.")
    return snapshot


def _created(item):
    try:
        return datetime.fromisoformat(item.created_at.replace("Z", "+00:00"))
    except ValueError:
        return None


def disk_cap(ordered):
    """The most one world's snapshots may take together: about CAP_SAVES copies of its newest save."""
    newest = ordered[-1].size_bytes if ordered else 0
    return min(DISK_CAP_BYTES, max(MIN_CAP_BYTES, CAP_SAVES * newest))


def keep(items, now=None, tidy=False):
    """The seqs retention keeps. ``items`` are Snapshots, any order. ``tidy`` is Clean up old backups: only
    the newest copy, the newest of each kind and TIDY_AUTOMATIC automatic ones."""
    ordered = sorted(items, key=lambda item: item.seq)
    if not ordered:
        return set()
    now = now or datetime.now(timezone.utc)
    kept = {ordered[-1].seq}  # never the newest verified snapshot
    newest_of_kind = {}
    for item in ordered:
        newest_of_kind[item.reason] = item.seq
    kept.update(newest_of_kind.values())
    automatic = [item for item in ordered if item.reason in AUTOMATIC]
    other = [item for item in ordered if item.reason not in AUTOMATIC]
    if tidy:
        kept.update(item.seq for item in automatic[-TIDY_AUTOMATIC:])
        return kept
    kept.update(item.seq for item in automatic[-KEEP_AUTOMATIC:])
    days = {}
    for item in automatic:
        created = _created(item)
        if created is not None and 0 <= (now - created).days < KEEP_DAILY_DAYS:
            days[created.date()] = item.seq  # ascending seq: the last one wins
    kept.update(days.values())
    kept.update(item.seq for item in other[-KEEP_OTHER:])
    for item in other:
        created = _created(item)
        if created is not None and 0 <= (now - created).total_seconds() < KEEP_RECENT_HOURS * 3600:
            kept.add(item.seq)
    # Disk cap: drop the oldest kept snapshots until under the cap. Never the newest, and never the
    # newest "pre-import": this PC's own save from before a crew's or a handover's copy replaced it.
    imported = [item.seq for item in ordered if item.reason == "pre-import"]
    protected = {ordered[-1].seq, *imported[-1:]}
    cap = disk_cap(ordered)
    total = sum(item.size_bytes for item in ordered if item.seq in kept)
    for item in ordered[:-1]:
        if total <= cap:
            break
        if item.seq in kept and item.seq not in protected:
            kept.discard(item.seq)
            total -= item.size_bytes
    return kept


def prune(world, now=None, tidy=False):
    """Remove the snapshots retention doesn't keep. Returns the bytes freed."""
    items = snapshots(world)
    kept = keep(items, now, tidy)
    folder = root(world)
    freed = 0
    for item in items:
        if item.seq not in kept:
            _remove_tree(item.path, folder)
            freed += item.size_bytes
    return freed


def tidy(world, now=None):
    """Clean up old backups: keep the newest copy, the newest of each kind and the newest few automatic ones.
    Returns the bytes freed."""
    return prune(world, now, tidy=True)


def verify(snapshot):
    for name, size, digest, _ in snapshot.files:
        path = snapshot.path / name
        _check_path(path)
        if not path.is_file() or path.stat().st_size != size or _hash(path) != digest:
            raise PrepareError("This saved copy is damaged and can't be restored.")


_TAKE = object()


def restore(world, seq, *, server_build=None, kept=_TAKE):
    """Replace the world's save files with snapshot ``seq``. The server must be stopped by the caller.

    The current files are first kept as a "pre-restore" snapshot, unless the caller already kept
    them and passes that snapshot (or None when there were none) as ``kept``. Returns the restored Snapshot.
    """
    items = {item.seq: item for item in snapshots(world)}
    chosen = items.get(seq)
    if chosen is None:
        raise PrepareError("That saved copy could not be found.")
    verify(chosen)
    directory = world.directory
    _check_path(directory)
    current = save_stamp(world)
    before = None if kept is _TAKE else kept
    if current and kept is _TAKE:
        # No thinning yet: it could remove the very copy being restored.
        before, _ = take(world, "pre-restore", server_build=server_build, stamp=current, thin=False)
    staged = []
    try:
        for name, size, digest, _ in chosen.files:
            target = directory / (name + ".sharever-restore")
            _check_path(target)
            target.unlink(missing_ok=True)
            if _copy(chosen.path / name, target, size) != digest:
                raise PrepareError("A restored file didn’t pass Connect’s check.")
            staged.append((target, directory / name))
        wanted = {name.casefold() for name, *_ in chosen.files}
        for target, final in staged:
            _check_path(final)
            replace_file(target, final)
        # Saves that did not exist in the chosen copy (for example a newer
        # player's profile) are kept in the pre-restore snapshot, then removed.
        for name, *_ in current:
            if name.casefold() not in wanted:
                path = directory / name
                _check_path(path)
                path.unlink(missing_ok=True)
    finally:
        for target, _ in staged:
            target.unlink(missing_ok=True)
    after = save_stamp(world)
    if {name.casefold() for name, *_ in after} != wanted:
        raise PrepareError("The restored world files didn’t pass Connect’s check.")
    for name, size, digest, _ in chosen.files:
        if _hash(directory / name) != digest:
            raise PrepareError("The restored world files didn’t pass Connect’s check.")
    history = Path(world.install) / "worlds" / world.key / "history.jsonl"
    _check_path(history)
    with history.open("a", encoding="utf-8") as log:
        log.write(json.dumps({"event": "restore", "seq": seq, "pre_restore_seq": before.seq if before else None,
                              "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")},
                             separators=(",", ":")) + "\n")
        log.flush()
        os.fsync(log.fileno())
    prune(world)
    return chosen


def describe(snapshot):
    """A plain dict for UIs and diagnostics (no paths)."""
    return {"seq": snapshot.seq, "created_at": snapshot.created_at, "reason": snapshot.reason,
            "size_bytes": snapshot.size_bytes, "server_build": snapshot.server_build}

