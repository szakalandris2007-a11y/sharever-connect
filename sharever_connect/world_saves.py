"""Verified, versioned copies ("snapshots") of a local ARK world's save files.

Layout, under the world's managed root (World.install):

    worlds/<world key>/snapshots/<seq:06d>-<UTC yyyymmddThhmmssZ>/
        manifest.json
        mods.json   the mods the host ran it with (save_mods; absent on older copies)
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

from . import creature_count, save_mods
from .ark_worlds import current_map_file, own_world_directory, save_stamp
from .preparation_io import PrepareError, replace_file
from .server_preparation import _check_path, _plain

# Retention. Automatic copies (Connect's timer or ARK's own autosave) are thinned into rotating restore points:
# the newest few (about half an hour: Crash protection saves every 5 minutes while people play), one per hour for the
# last day and one per day for the last week. A Save and stop copy ("pre-stop") is its day's point when it is the
# day's newest. The other kinds follow KEEP_OTHER below. All of these are under the disk cap (disk_cap). Copies the
# player made with Save now ("manual") stay, as they did in 0.4.6: only DISK_CAP_BYTES for the whole world limits
# them. (28 Dec: a world played for four days had 39 saves, too many to look through.)
# "handoff" is a copy received from another host (world_handoff); it keeps that host's seq.
KEEP_AUTOMATIC = 6             # newest automatic snapshots always kept
SAME_MOMENT = 120              # seconds: ARK's own autosave right beside a timed save counts as one, the newer stays
KEEP_HOURLY_HOURS = 24         # plus the newest automatic snapshot of each of the last 24 UTC hours
KEEP_DAILY_DAYS = 7            # plus the newest automatic or pre-stop snapshot of each of the last 7 UTC days
DISK_CAP_BYTES = 20 * 1024**3  # all snapshots of one world together, at most
# 0.4.9: every Save and stop kept a "pre-stop" copy with no limit but the 20 GB cap. Now the other copies are
# capped too: the newest KEEP_OTHER, those of the last day, and the newest of each kind. The disk cap is
# MIN_CAP_BYTES or CAP_SAVES copies of the newest save, whichever is more, never above DISK_CAP_BYTES.
KEEP_OTHER = 3
KEEP_RECENT_HOURS = 24
CAP_SAVES = 8
MIN_CAP_BYTES = 2 * 1024**3
TIDY_AUTOMATIC = 3             # Clean up old backups keeps this many automatic copies (and the newest of each kind)
HELD_KEPT = 3                  # held copies (they look damaged) kept for their owner to check, newest first ...
HELD_DAYS = 2                  # ... for this long once a newer good copy is there
AUTOMATIC = frozenset({"automatic", "autosave"})
# "fork": what a running host saved when another PC took the world over (0.4.8). Kept on this PC only: it is
# never packed, offered or started (the world's epoch here is retired), only shown under Details.
# "go-back": the save a player went back to (Go back to this save), kept again as the newest copy, so it has a
# higher seq than every copy and is the save shared next, never the "pre-restore" copy made just before it.
REASONS = frozenset({"manual", "pre-stop", "pre-restore", "handoff", "pre-import", "pre-delete", "fork",
                     "go-back"}) | AUTOMATIC
# Who was online when a timed or manual save was confirmed (manifest "players"), shown on its backup row. Local
# only and never logged. Older manifests have none.
PLAYERS_KEPT = 70
PLAYER_NAME_LIMIT = 64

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
    mods: save_mods.ModSet | None = None   # the mods it was made with (its mods.json), None when not noted
    # "held": the copy looks damaged next to the newest good one (see suspect_copy). Never packed, offered,
    # seeded or a final save until its owner clears it (set_held). Older manifests have no flag: not held.
    held: bool = False
    # Names of the players online when the save was confirmed (timed and manual saves while it ran), None when
    # not noted (older manifests, other kinds).
    players: tuple | None = None
    # A "go-back" copy: (seq, created_at) of the save that was gone back to. None on older manifests.
    back_to: tuple | None = None

    def source_matches(self, stamp):
        """True when ``stamp`` (from save_stamp) describes exactly the files this snapshot copied."""
        return {(name.casefold(), size, mtime) for name, size, _, mtime in self.files} == {
            (name.casefold(), size, mtime) for name, size, mtime, _ in stamp}

    def same_map(self, entry):
        """True when ``entry`` (ark_worlds.current_map_file) is the very world file this snapshot copied."""
        name, size, mtime = entry[0].casefold(), entry[1], entry[2]
        return any((item[0].casefold(), item[1], item[3]) == (name, size, mtime) for item in self.files)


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


def player_names(value):
    """``value`` (a manifest's "players", or names from ARK's player list) as a tuple of at most PLAYERS_KEPT
    plain one-line names of at most PLAYER_NAME_LIMIT characters; None when it isn't a list of names."""
    if not isinstance(value, (list, tuple)):
        return None
    names = []
    for name in value:
        if not isinstance(name, str):
            return None
        text = "".join(char for char in name if char.isprintable()).strip()[:PLAYER_NAME_LIMIT].strip()
        if text:
            names.append(text)
        if len(names) >= PLAYERS_KEPT:
            break
    return tuple(names)


_MANIFESTS = {}   # (manifest path, its size and time, the world's key, slot and map) -> Snapshot
_MANIFESTS_KEPT = 512


def _back_to(noted):
    """(seq, created_at) as a "go-back" manifest notes it, or None when it has none or it can't be read."""
    if (isinstance(noted, dict) and type(noted.get("seq")) is int and isinstance(noted.get("created_at"), str)
            and len(noted["created_at"]) <= 40):
        return noted["seq"], noted["created_at"]
    return None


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
                            data.get("server_build"), sum(item[1] for item in files), files, folder,
                            save_mods.read(folder / save_mods.NAME), data.get("held") is True,
                            player_names(data.get("players")), _back_to(data.get("back_to")))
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


def newest_folder(folder):
    """The highest seq among the complete snapshot folders in ``folder`` (0 for none), readable or not: snapshots()
    leaves out the ones it can't read, and a newer save that can't be read must never count as "none"."""
    folder = Path(folder)
    if not folder.exists():
        return 0
    found = [int(match[1]) for entry in folder.iterdir() if (match := _FOLDER.fullmatch(entry.name))]
    return max(found, default=0)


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


def relabel(world, snapshot, reason):
    """Give an existing snapshot another reason (its files, seq and time stay): a Save and stop whose files a
    copy already holds makes that copy the "pre-stop" one. Returns True when the manifest changed."""
    if reason not in REASONS or snapshot.reason == reason:
        return False
    path = Path(snapshot.path) / MANIFEST
    _check_path(path)
    with path.open("rb") as source:
        data = json.loads(source.read(256 * 1024))
    if data.get("seq") != snapshot.seq or data.get("world") != world.key:
        return False
    data["reason"] = reason
    _write_json(path, data)
    return True


# A save that is complete but bad (power loss damaged ARK's .ark, and ARK went on with an empty or partial world):
# the live files, or a new automatic copy, next to the newest good copy. Codes for the log only.
SUSPECT_RATIO = 0.5
MAP_MISSING, MAP_EMPTY, MAP_SMALL, PLAYERS_GONE, WENT_BACK = "D1", "D2", "D3", "D4", "D5"
_PLAYER_KINDS = (".arkprofile", ".arktribe")


class SuspectSave(PrepareError):
    """Start refused: ARK's live save looks damaged next to the newest good copy (``seq``, ``created_at``).
    ``code`` is the rule that matched (D1-D5)."""

    def __init__(self, world, seq, created_at, code, studio=False):
        super().__init__("This save looks damaged. Start it from its newest good copy in Connect.")
        self.world, self.seq, self.created_at, self.code, self.studio = world, seq, created_at, code, studio


def good_copies(items):
    """The snapshots among ``items`` that aren't held, in the same order."""
    return [item for item in items if not item.held]


def _has_players(names):
    return any(name.casefold().endswith(_PLAYER_KINDS) for name in names)


def only_creatures_gone(path, good_path, same_run=False):
    """True when the much smaller map at ``path`` lost nothing but wild creatures since ``good_path``: after a wipe, or
    with many kinds switched off, a young world is a small file. Both files must be proven whole, the world's clock
    must not have gone back, and nearly every body, tame and structure of the good copy must still be there by its own
    name, each group by itself. Items are used up while playing, so at least half of them. Any doubt is False.

    ``same_run``: ARK wrote both in one go, without loading the world in between. A world breaks when it is loaded, so
    structures missing then were taken down by someone playing (26 Dec, 02:45: a wipe, and 160 of 550 pieces taken down
    within five minutes, was held). Characters and tames are still asked for, and there must have been some."""
    try:
        before, now = creature_count.kept(good_path), creature_count.kept(path)
    except (creature_count.Unreadable, MemoryError):
        return False
    if not now.game_time >= before.game_time:   # also when a damaged clock is no number at all
        return False
    built = () if same_run and (before.characters or before.tamed) else ("built",)
    for group in ("characters", "tamed", *built):
        had, has = getattr(before, group), getattr(now, group)
        gone = len(had - has)
        if had and (gone == len(had) or gone > max(1, len(had) // 10)):
            return False
    return now.items * 2 >= before.items


def suspect_copy(world, files, good, folder, since=None):
    """The rule code when save files ``files`` ((name, size, ...) entries) in ``folder`` look damaged next to snapshot
    ``good``, else "": the map missing or empty, under SUSPECT_RATIO of the good map's size (unless
    only_creatures_gone), or every profile and tribe gone. Reads both maps only when the size asks for it. ``since``:
    when the running world was started (seconds), None for one that doesn't run."""
    entry = current_map_file(world, files)
    if entry is None:
        return MAP_MISSING
    if entry[1] <= 0:
        return MAP_EMPTY
    base = current_map_file(world, good.files)
    if base is not None and entry[1] < base[1] * SUSPECT_RATIO and not only_creatures_gone(
            Path(folder) / entry[0], Path(good.path) / base[0], since is not None and base[3] / 1e9 >= since):
        return MAP_SMALL
    if _has_players(name for name, *_ in good.files) and not _has_players(name for name, *_ in files):
        return PLAYERS_GONE
    return ""


def live_files(world):
    """ARK's save files for ``world`` as (name, size, mtime_ns, inode), like save_stamp, but empty files are
    listed (size 0) instead of refused. Reads only."""
    own_world_directory(world, allow_create=False)
    files = []
    for path in world.directory.iterdir():
        if (path.name.casefold() != world.map.casefold() + ".ark"
                and path.suffix.casefold() not in _PLAYER_KINDS):
            continue
        _check_path(path)
        if not path.is_file():
            continue
        info = path.stat()
        files.append((path.name, info.st_size, info.st_mtime_ns, info.st_ino))
    return tuple(sorted(files))


def check_live(world):
    """(code, good snapshot) when ARK's live save looks damaged next to the newest snapshot that isn't held,
    else None. No good snapshot: None (never blocks). Besides suspect_copy's rules, the live map going back in
    time (older than the good copy's map and not the same file) counts too."""
    good = good_copies(snapshots(world))
    if not good:
        return None
    newest = good[-1]
    files = live_files(world)
    code = suspect_copy(world, files, newest, world.directory)
    if not code:
        entry = current_map_file(world, files)
        base = current_map_file(world, newest.files)
        if base is not None and entry[2] < base[3] and (
                entry[1] != base[1] or _hash(world.directory / entry[0]) != base[2]):
            code = WENT_BACK
    return (code, newest) if code else None


def set_held(world, seq, held):
    """Set or clear a snapshot's "held" flag in its manifest (atomic replace). Nothing else changes. Returns
    True when the manifest changed."""
    chosen = next((item for item in snapshots(world) if item.seq == seq), None)
    if chosen is None:
        raise PrepareError("Connect couldn’t find that saved copy.")
    if chosen.held == bool(held):
        return False
    path = Path(chosen.path) / MANIFEST
    _check_path(path)
    with path.open("rb") as source:
        data = json.loads(source.read(256 * 1024))
    if data.get("seq") != chosen.seq or data.get("world") != world.key:
        return False
    if held:
        data["held"] = True
    else:
        data.pop("held", None)
    _write_json(path, data)
    return True


def take(world, reason, *, server_build=None, stamp=None, now=None, thin=True, held=None, partial_ok=False,
         players=None, since=None, back_to=None):
    """Copy the world's current save files into a new verified snapshot.

    Returns (snapshot, created). When the newest snapshot already holds exactly
    these files (same names, sizes and modification times) nothing is copied and
    (newest, False) is returned.

    ``held``: None holds a new automatic copy that looks damaged next to the newest good one (suspect_copy);
    True holds it whatever its reason. ``partial_ok``: ``stamp`` leaves out empty files on purpose (a damaged
    save kept before a restore), so the check after the copy ignores them too. ``players``: the names of the
    players online at the save (see player_names), noted in the manifest as "players"; None notes nothing.
    ``since``: when the world now running was started (suspect_copy). ``back_to``: the Snapshot these files are, for
    a "go-back" copy (Snapshot.back_to).
    """
    if reason not in REASONS:
        raise ValueError("Unknown snapshot reason.")
    stamp = save_stamp(world) if stamp is None else stamp
    if current_map_file(world, stamp) is None:
        raise PrepareError("The world hasn’t been saved yet. Play for a bit or press Save, then try again.")
    if refused_names([name for name, *_ in stamp]):
        # Never packed, so never offered to another PC.
        raise PrepareError(f"The save has a name ARK can’t use. (code {NAME_REFUSED})")
    folder = root(world)
    _safe_dir(folder.parent)
    _safe_dir(folder)
    folder.mkdir(parents=True, exist_ok=True)
    _check_path(folder)
    _clean_partials(folder)
    existing = snapshots(world)
    if existing and existing[-1].source_matches(stamp):
        newest, good = existing[-1], good_copies(existing)
        if (newest.held and held is None and newest.reason in AUTOMATIC and good
                and not suspect_copy(world, newest.files, good[-1], newest.path, since)
                and set_held(world, newest.seq, False)):   # held by an older Connect for its size alone
            logging.getLogger("sharever_connect.world_saves").info(
                "World saves: a held copy lost only wild creatures, shared again")
            return snapshots(world)[-1], False
        return newest, False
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
        after = tuple(entry for entry in live_files(world) if entry[1] > 0) if partial_ok else save_stamp(world)
        if after != stamp:
            raise PrepareError("ARK saved the world again while Connect copied it. Try again.")
        # The mods the host ran it with, inside the folder: it appears with the copy, in the same rename.
        save_mods.keep(staged / save_mods.NAME, installed_mods(world))
        manifest = {"version": 1, "world": world.key, "slot": world.slot, "map": world.map,
                    "server_build": server_build, "seq": seq,
                    "parent": existing[-1].seq if existing else None,
                    "created_at": moment.isoformat().replace("+00:00", "Z"), "reason": reason, "files": files}
        hold = held is True
        if held is None and reason in AUTOMATIC:
            good = good_copies(existing)
            code = suspect_copy(world, stamp, good[-1], staged, since) if good else ""
            if code:
                hold = True
                logging.getLogger("sharever_connect.world_saves").warning(
                    "World saves: a new automatic copy looks damaged, held (code %s)", code)
        if hold:
            manifest["held"] = True
        names = player_names(players)
        if names is not None:
            manifest["players"] = list(names)
        if back_to is not None:
            manifest["back_to"] = {"seq": back_to.seq, "created_at": back_to.created_at}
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


def receive(world, seq, files, open_file, *, reason="handoff", server_build=None, created_at=None, now=None,
            mods=None):
    """Store save files that came from elsewhere as snapshot ``seq`` of ``world`` (no ARK files are touched).

    ``files`` are (name, size, sha256, mtime_ns); ``open_file(name)`` returns a binary stream of one.
    ``seq`` must be higher than every seq this world used here, so the received copy is the newest.
    Built and verified in a ``.partial`` folder like take(). ``mods``: the save_mods.ModSet it was made with
    (from the package), noted beside it. Returns the Snapshot.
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
        save_mods.keep(staged / save_mods.NAME, mods)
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


def installed_mods(world):
    """The mods the host last prepared and applied for ``world`` (save_mods.installed), or None. Never raises:
    noting them must never fail the save."""
    try:
        return save_mods.installed(world)
    except Exception:   # noqa: BLE001
        logging.getLogger("sharever_connect.world_saves").warning("The world's mods couldn't be read for its save",
                                                                  exc_info=True)
        return None


def _created(item):
    """A snapshot's "created_at" as an aware UTC datetime, or None."""
    try:
        created = datetime.fromisoformat(item.created_at.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created.astimezone(timezone.utc)


def disk_cap(ordered):
    """The most one world's snapshots may take together: about CAP_SAVES copies of its newest save."""
    newest = ordered[-1].size_bytes if ordered else 0
    return min(DISK_CAP_BYTES, max(MIN_CAP_BYTES, CAP_SAVES * newest))


def _before_limits(folder, items):
    """The seq of the newest copy made here before 0.5.0's limits, 0 for a world that is new since (noted once, at
    the first clean-up, when only the newest copy is 0.5.0's own). An update never takes older copies away."""
    note = folder / "before-limits"
    try:
        return int(note.read_text("ascii"))
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return items[-1].seq if items else 0   # unreadable: rather too many copies than too few
    before = items[-2].seq if len(items) > 1 else 0
    try:
        note.write_text(str(before), "ascii")
    except OSError:
        pass
    return before


def _newest_apart(automatic):
    """The seqs of the newest KEEP_AUTOMATIC copies. One made within SAME_MOMENT before the next one isn't counted or
    kept for itself: ARK's own autosave and Connect's timed save often come seconds apart. The one before the very
    newest stays until the next save: a new copy never takes the last one away at once."""
    chosen, last = [], None
    for item in reversed(automatic):
        created = _created(item)
        if last is not None and created is not None and 0 <= (last - created).total_seconds() < SAME_MOMENT:
            continue
        chosen.append(item.seq)
        last = created if len(chosen) > 1 else None
        if len(chosen) == KEEP_AUTOMATIC:
            break
    return chosen


def _held_long_enough(item, good, now):
    """True when a held copy waited HELD_DAYS for its owner and a newer good copy is there. An unknown time stays."""
    created = _created(item)
    return bool(created is not None and good and good[-1].seq > item.seq
                and (now - created).total_seconds() >= HELD_DAYS * 24 * 3600)


def keep(items, now=None, tidy=False, before=0):
    """The seqs retention keeps. ``items`` are Snapshots, any order. ``tidy`` is Clean up old backups: only
    the newest copy, the newest of each kind and TIDY_AUTOMATIC automatic ones.

    Rotating restore points, counting good (not held) automatic copies only: the newest KEEP_AUTOMATIC (two within
    SAME_MOMENT count as one), the newest of each of the last KEEP_HOURLY_HOURS UTC hours (this hour and the ones
    before it) and, together with pre-stop ones, the newest of each of the last KEEP_DAILY_DAYS UTC days. Held ones
    go after HELD_DAYS once a newer good copy is there. The disk cap then drops the oldest kept ones, never the newest
    and never a manual one; those go, oldest first, only when the world is over DISK_CAP_BYTES. Copies up to seq
    ``before`` (_before_limits) are treated as manual ones, except that old automatic ones still thin out."""
    ordered = sorted(items, key=lambda item: item.seq)
    if not ordered:
        return set()
    now = now or datetime.now(timezone.utc)
    kept = {ordered[-1].seq}  # never the newest verified snapshot
    # Held copies (they look damaged) never push good ones out: the newest good copy is always kept, the limits
    # below count good copies only, and the newest HELD_KEPT held ones wait for their owner.
    good = good_copies(ordered)
    held = [item for item in ordered if item.held]
    kept.update(item.seq for item in good[-1:])
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    kept.update(item.seq for item in held[-HELD_KEPT:] if not _held_long_enough(item, good, now))
    newest_of_kind = {}
    for item in good:
        newest_of_kind[item.reason] = item.seq
    kept.update(newest_of_kind.values())
    automatic = [item for item in good if item.reason in AUTOMATIC]
    other = [item for item in good if item.reason not in AUTOMATIC]
    if tidy:
        kept.update(item.seq for item in automatic[-TIDY_AUTOMATIC:])
        return kept
    kept.update(_newest_apart(automatic))
    this_hour = now.replace(minute=0, second=0, microsecond=0)
    hours, days = {}, {}
    for item in good:   # ascending seq: in each bucket the last one wins
        created = _created(item)
        if created is None or created > now or item.reason not in AUTOMATIC | {"pre-stop"}:
            continue
        hour = created.replace(minute=0, second=0, microsecond=0)
        if item.reason in AUTOMATIC and (this_hour - hour).total_seconds() < KEEP_HOURLY_HOURS * 3600:
            hours[hour] = item.seq
        if (now - created).days < KEEP_DAILY_DAYS:
            days[created.date()] = item.seq
    kept.update(hours.values())
    kept.update(days.values())
    manual = {item.seq for item in other if item.reason == "manual" or item.seq <= before}
    kept.update(manual)
    kept.update([item.seq for item in other if item.seq not in manual][-KEEP_OTHER:])
    for item in other:
        created = _created(item)
        if created is not None and 0 <= (now - created).total_seconds() < KEEP_RECENT_HOURS * 3600:
            kept.add(item.seq)
    # Disk cap: drop the oldest kept snapshots until under the cap. Never the newest, and never the
    # newest "pre-import": this PC's own save from before a crew's or a handover's copy replaced it.
    imported = [item.seq for item in good if item.reason == "pre-import"]
    protected = {ordered[-1].seq, *imported[-1:], *(item.seq for item in good[-1:])}
    spared_first = manual | {item.seq for item in ordered if item.seq <= before}
    for cap, spared in ((disk_cap(good or ordered), spared_first), (DISK_CAP_BYTES, set())):
        total = sum(item.size_bytes for item in ordered if item.seq in kept and item.seq not in spared)
        for item in ordered[:-1]:
            if total <= cap:
                break
            if item.seq in kept and item.seq not in protected and item.seq not in spared:
                kept.discard(item.seq)
                total -= item.size_bytes
    return kept


_SPARED = {}   # snapshots folder -> the seq a start on its way goes back to (spare)


def spare(world, seq):
    """Keep copy ``seq`` of ``world`` whatever retention says, while a start is on its way back to it (None: no longer)."""
    if seq is None:
        _SPARED.pop(str(root(world)), None)
    else:
        _SPARED[str(root(world))] = seq


def prune(world, now=None, tidy=False):
    """Remove the snapshots retention doesn't keep. Returns the bytes freed."""
    items = snapshots(world)
    folder = root(world)
    kept = keep(items, now, tidy, _before_limits(folder, items) if items else 0)
    freed = 0
    for item in items:
        if item.seq not in kept and item.seq != _SPARED.get(str(folder)):
            logging.getLogger("sharever_connect.world_saves").info(
                "Save copy removed: %s from %s (%s)", item.reason, item.created_at[:16],
                "Clean up old backups" if tidy else "over the limits")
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


def epoch_seconds(created_at):
    """A manifest's time as seconds since 1970. ValueError when it isn't one."""
    return datetime.fromisoformat(created_at.replace("Z", "+00:00")).timestamp()


def is_back_at(items, seq):
    """True when the newest of ``items`` (oldest first) is the copy made by going back to save ``seq``, or that save's own
    copy: the world is at that save already, unless its files changed since (Snapshot.source_matches)."""
    newest = items[-1] if items else None
    return newest is not None and newest.reason == "go-back" and (
        newest.seq == seq or (getattr(newest, "back_to", None) or (None,))[0] == seq)


_TAKE = object()


def restore(world, seq, *, server_build=None, kept=_TAKE, hold_before=False):
    """Replace the world's save files with snapshot ``seq``. The server must be stopped by the caller.

    The current files are first kept as a "pre-restore" snapshot, unless the caller already kept
    them and passes that snapshot (or None when there were none) as ``kept``. Returns the restored Snapshot.
    ``hold_before``: the current files look damaged, so that "pre-restore" copy is held (never shared).
    Empty save files (a damaged save) are left out of it; when no copy can be made (the map is missing or
    empty), save files the chosen copy lacks are put aside as "<name>.sharever-kept" instead of removed.
    """
    items = {item.seq: item for item in snapshots(world)}
    chosen = items.get(seq)
    if chosen is None:
        raise PrepareError("Connect couldn’t find that saved copy.")
    verify(chosen)
    directory = world.directory
    _check_path(directory)
    current = live_files(world)
    whole = tuple(entry for entry in current if entry[1] > 0)
    before = None if kept is _TAKE else kept
    if whole and kept is _TAKE and current_map_file(world, whole) is not None:
        # No thinning yet: it could remove the very copy being restored.
        before, _ = take(world, "pre-restore", server_build=server_build, stamp=whole, thin=False,
                         held=True if hold_before else False, partial_ok=len(whole) != len(current))
    aside = kept is _TAKE and before is None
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
        for name, size, *_ in current:
            if name.casefold() not in wanted:
                path = directory / name
                _check_path(path)
                if aside and size > 0:
                    kept_aside = directory / (name + ".sharever-kept")
                    _check_path(kept_aside)
                    replace_file(path, kept_aside)
                else:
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

