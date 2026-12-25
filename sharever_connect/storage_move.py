"""Another drive for Connect's server folder, with everything in it, and the ARK server files deleted from it.

The folder holds the ARK server (about 22 GB, Steam can bring it again), its mods, and what nobody can bring again: the
worlds' saves, their restore points and their settings (KEPT). So a move never renames or empties anything first:

1. everything is copied; every file of KEPT is read again from the new drive and compared by its SHA-256, every other
   file by its size. Then the old folder is looked at again, and what changed meanwhile is copied and checked once more,
   until nothing changed;
2. only then the new folder gets Connect's mark, and this PC's record says the worlds are there (``switch``);
3. only then the old folder is deleted, and never when a save in it isn't the one that was copied. Whatever stops a move
   before 2. leaves the old folder as it was.

``Note`` remembers a move on disk until nothing of it is left over (the half copy before 2., the old folder after it),
so a PC that lost power doesn't keep 40 GB nobody knows about. Links are never followed. Runs on hosting's worker, with no
world running."""

import hashlib
import json
import logging
import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

from .ark_worlds import read_record, write_record
from .game_discovery import APPS, ASE_SERVER, MANAGED_MARK, MANAGED_MARKER, managed_marker_matches
from .preparation_io import PrepareError, check_cancel, replace_file
from .server_preparation import GIB, RECEIPT, Progress, _check_path, check_place, install_lock, installed_here
from .uninstall import _is_link, _link_info, remove_tree, tree_size

log = logging.getLogger("sharever_connect.preparation")

KEPT = ("worlds", "configs", "studio", "server/ShooterGame/Saved")
SAVED = Path("server/ShooterGame/Saved")
MOVING = "sharever-moving.json"   # in a folder a move is still copying into: never Connect's server folder yet
COPIED = "sharever-copied.json"   # in the new folder while the old one is there: the saves of the old one as copied
LOCK = ".prepare.lock"
# SteamCMD writes the place of its own library in these; it makes them again at its next start.
OWN_PLACE = ("steamcmd/steamapps/libraryfolders.vdf", "steamcmd/config/libraryfolders.vdf")
OWN_FILES = (MANAGED_MARKER, RECEIPT, LOCK, MOVING, COPIED, *OWN_PLACE)
BLOCK = 4 * 1024**2
ROOM = 2 * GIB   # what has to stay free on the new drive
ROUNDS = 5
MOVE, CHECK, CLEAN = "Moving the server files", "Checking the copy", "Deleting the old copy"
DELETE = "Deleting the server files"
BUSY_FILE = "A file in the server folder is in use. Close ARK and other programs, then try again."
NO_WRITE = "Connect can’t write to the new folder. Choose another one."
TOO_LONG = "The new folder’s path is too long. Choose one with a shorter path."
IN_USE = "Some files in {} are in use. Connect deletes the old copy when it starts next time."
LATER = "The old copy in {} is still there. Connect deletes it when it starts next time."
CHANGED = "Something in {} changed after it was copied, so Connect left that folder as it is."


def _inside(path, folder):
    path, folder = (os.path.normcase(os.path.abspath(item)) for item in (path, folder))
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


def kept(relative):
    """True for a file nobody can download again."""
    return any(relative == part or relative.startswith(part + "/") for part in KEPT)


def listing(root, cancel=None, start=""):
    """({relative path with "/": (size, change time)} of every file that moves, the folders). ``start``: only what is
    in that folder of ``root``. The server holds 150,000 files: sizes and times come with a folder's listing, only what
    is KEPT is asked for one by one (Windows' listing can lag behind a file that is still written)."""
    files, folders, waiting = {}, [], [start] if not start or (root / start).is_dir() else []
    while waiting:
        if cancel is not None:
            check_cancel(cancel)
        inside = waiting.pop()
        try:
            with os.scandir(root / inside) as entries:
                for entry in entries:
                    relative = f"{inside}/{entry.name}" if inside else entry.name
                    info = entry.stat(follow_symlinks=False)
                    if _link_info(info):
                        raise PrepareError("The server folder contains a shortcut to another place, so nothing was "
                                           "moved.")
                    if stat.S_ISDIR(info.st_mode):
                        folders.append(relative)
                        waiting.append(relative)
                    elif relative not in OWN_FILES:
                        if kept(relative):
                            info = os.lstat(entry.path)
                        files[relative] = (info.st_size, info.st_mtime_ns)
        except OSError as error:
            raise PrepareError("Connect couldn’t read every file in the server folder, so nothing was "
                               "moved.") from error
    return files, folders


def _copy(source, target, cancel, tick, digest=None):
    """Copy one file with its change time. Returns its size. ``digest``: takes what was read, for the check of the
    copy."""
    try:
        reading = source.open("rb")
    except PermissionError as error:
        raise PrepareError(BUSY_FILE) from error
    size = 0
    with reading:
        info = os.fstat(reading.fileno())
        try:
            writing = target.open("wb")
        except PermissionError as error:
            raise PrepareError(NO_WRITE) from error
        with writing:
            while True:
                check_cancel(cancel)
                try:
                    block = reading.read(BLOCK)
                except PermissionError as error:   # another program holds a part of it
                    raise PrepareError(BUSY_FILE) from error
                if not block:
                    break
                writing.write(block)
                if digest is not None:
                    digest.update(block)
                size += len(block)
                tick(len(block))
            if digest is not None:
                writing.flush()
                os.fsync(writing.fileno())
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
    return size


def _sha(path, cancel):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(BLOCK):
            check_cancel(cancel)
            digest.update(block)
    return digest.hexdigest()


@dataclass(frozen=True)
class Move:
    old: Path
    new: Path
    switched: bool   # this PC uses ``new``: from now on only ``old`` may ever be deleted


class Note:
    """A move that isn't over yet, in Connect's own state folder."""

    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        """The Move, or None."""
        try:
            record = read_record(self.path)
            move = Move(Path(record["from"]), Path(record["to"]), record.get("switched") is True)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, PrepareError):
            return None
        return move if move.old.is_absolute() and move.new.is_absolute() else None

    def write(self, old, new, switched=False):
        write_record(self.path, {"version": 1, "from": str(old), "to": str(new), "switched": switched})

    def clear(self):
        self.path.unlink(missing_ok=True)


def _half(folder):
    """True for a copy that didn't get to its end."""
    return (folder / MOVING).is_file() and not managed_marker_matches(folder)


def _remove(folder):
    """Delete a server folder of Connect's, or a half copy: its mark says it is one. Returns what is still there.
    Connect's mark goes last, so a folder that is only half deleted is still known as Connect's. (Not in one go with
    remove_tree: that refuses a folder directly on a drive, which this one usually is.)"""
    if not os.path.lexists(folder):
        return []
    if folder == Path(folder.anchor) or _is_link(folder) or not folder.is_dir():
        return [folder]
    marks = [folder / name for name in (COPIED, MOVING, MANAGED_MARKER)]
    entries = sorted(folder.iterdir())
    if entries and not ((folder / MOVING).is_file() or managed_marker_matches(folder)):
        return [folder]   # not Connect's (any more): never touched
    (folder / RECEIPT).unlink(missing_ok=True)   # first: half of the files never count as a server
    left = []
    for entry in entries:
        if entry not in marks:
            left += remove_tree(entry, [folder])
    for mark in () if left else marks:
        left += remove_tree(mark, [folder])
    if not left:
        try:
            folder.rmdir()
        except OSError:
            log.info("An empty server folder is still open in another program (code P26)")
    return left


def new_folder(old, new, protected=()):
    """Check ``new`` before anything is copied; an earlier copy that didn't finish there is removed. PrepareError says
    why a folder can't be used."""
    if _inside(new, old) or _inside(old, new):
        raise PrepareError("Choose a folder that isn’t inside the one Connect uses now.")
    new = check_place(new, protected)
    if _half(new):
        _remove(new)
    if new.is_dir() and any(new.iterdir()):
        raise PrepareError("That folder isn’t empty. Choose another one.")
    return new


def copy_everything(old, new, cancel, report):
    """Step 1: ``new`` holds a checked copy of ``old``, without Connect's mark. Whoever calls it removes the copy when
    it raises."""
    files, folders = listing(old, cancel)
    total = sum(size for size, _ in files.values())
    free = shutil.disk_usage(new.parent).free
    if free < total + ROOM:
        raise PrepareError(f"The new drive has {free / GIB:.0f} GB free, but {(total + ROOM) / GIB:.0f} GB is needed. "
                           "Free up space there or choose another drive.")
    log.info("Moving the server folder: %d files, %.1f GB (code P20)", len(files), total / GIB)
    try:
        new.mkdir(exist_ok=True)
        write_record(new / MOVING, {"version": 1})
    except PermissionError as error:
        raise PrepareError(NO_WRITE) from error
    done, copied = 0, {}   # copied: {relative: (size, SHA-256 of a KEPT file)}

    def tick(size):
        nonlocal done
        done += size
        report(Progress(MOVE, min(done, total), total))

    def bring(names):
        for relative in names:
            check_cancel(cancel)
            digest, target = hashlib.sha256() if kept(relative) else None, new / relative
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                size = _copy(old / relative, target, cancel, tick, digest)
            except FileNotFoundError as error:
                if (old / relative).exists():
                    raise PrepareError(TOO_LONG) if os.name == "nt" and len(str(target)) > 250 else error
                continue   # gone since it was listed: the next look takes it out of the copy too
            copied[relative] = size, digest and digest.hexdigest()

    def check(names):
        for relative in names:
            check_cancel(cancel)
            size, sha = copied.get(relative, (None, None))
            if size is not None and (new / relative).stat().st_size != size:
                raise PrepareError("The copy on the new drive isn’t complete, so nothing was moved. Try again.")
            if sha is not None and _sha(new / relative, cancel) != sha:
                raise PrepareError("A save didn’t copy correctly, so nothing was moved. Try again, or choose "
                                   "another drive.")

    todo = list(files)
    for _round in range(ROUNDS):   # nothing should change while no world runs; what did is copied once more
        bring(todo)
        for folder in folders:   # an empty one too
            (new / folder).mkdir(parents=True, exist_ok=True)
        report(Progress(CHECK))
        check(todo)
        now, folders = listing(old, cancel)
        for relative in files.keys() - now.keys():
            (new / relative).unlink(missing_ok=True)
            copied.pop(relative, None)
        todo = [relative for relative, stamp in now.items() if files.get(relative) != stamp or relative not in copied]
        files = now
        if not todo:
            break
    else:
        raise PrepareError("The server folder kept changing, so nothing was moved. Try again in a few minutes.")
    (new / COPIED).write_text(json.dumps({"from": str(old), "kept": {
        relative: stamp for relative, stamp in files.items() if kept(relative)}}), encoding="utf-8")
    _deleted_worlds(old, new)


def _deleted_worlds(old, new):
    """A deleted world that can still come back names its folder: the new one from now on."""
    for note in (new / "worlds").glob("*/deleted.json"):
        try:
            record = read_record(note)
            world = record["world"]
            if Path(world["install"]) == old:
                world["install"] = str(new)
                write_record(note, record)
        except (OSError, ValueError, KeyError, TypeError, PrepareError):
            log.warning("A deleted world's note couldn't be read during the move (code P21)")


def _write(path, data):
    """``data`` in ``path``, whole or not at all."""
    staged = path.with_name(path.name + ".new")
    with staged.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    replace_file(staged, path)


def _in_use(root):
    from .ark_process import uses_executable
    return uses_executable(root / "server" / APPS[ASE_SERVER][1])


def move_storage(old, new, *, switch, used, note, protected=(), cancel, report):
    """Everything in ``old`` goes to ``new``. ``switch(folder)`` makes this PC use the new folder, by its real path;
    ``used(folder)`` says whether it uses one. Returns "" or what is left to say."""
    report(Progress(MOVE))
    clean_up(note, used)
    if note.read() is not None:   # one move at a time: what is left of the last one goes first
        raise PrepareError("The old copy from the last move is still in use. Restart this PC, then try again.")
    with install_lock(old):
        if _in_use(old):
            raise PrepareError("A world is running on this PC. Save and stop it first.")
        new = new_folder(old, new, protected)
        note.write(old, new)
        try:
            copy_everything(old, new, cancel, report)
            check_cancel(cancel)
            _write(new / MANAGED_MARKER, json.dumps(MANAGED_MARK).encode())   # Connect's server folder from here on
            (new / MOVING).unlink(missing_ok=True)
            switch(new)
        except BaseException:   # this PC still uses the old folder, which is as it was
            if not used(new) and not _remove(new):
                note.clear()
            raise
        try:
            note.write(old, new, switched=True)
        except OSError:
            log.warning("The note of the move couldn't be written (code P27)")
    log.info("The server folder is on the new drive now (code P22)")
    report(Progress(CLEAN))
    receipt = (old / RECEIPT).read_bytes() if (old / RECEIPT).is_file() else None
    try:
        words = clean_up(note, used)
    except Exception:   # noqa: BLE001 - the move is done: what is left over never makes it a failed one
        log.exception("The old server folder couldn't be deleted (code P23)")
        words = IN_USE.format(old)
    if receipt is not None:
        # Last, when the copy has had time to get to the drive: with power lost before that, the server files are
        # checked again instead of counting as checked.
        _write(new / RECEIPT, receipt)
    return words


def left_over(note, used):
    """The folder a move left behind, or None. After the switch only ever the old one, and only while nothing uses it."""
    move = note.read()
    if move is None:
        return None
    if not move.switched:
        if _half(move.new) or (used(move.old) and not used(move.new)):
            return move.new
        if not used(move.new):
            return None
    return None if used(move.old) else move.old


def _saves_as_copied(old, new):
    """False when a save in ``old`` isn't one that was copied to ``new``: made or changed since."""
    try:
        record = json.loads((new / COPIED).read_text("utf-8"))
        known = {relative: tuple(stamp) for relative, stamp in record["kept"].items()}
        if Path(record["from"]) != old:
            return False
        found = {}
        for part in KEPT:
            found |= listing(old, start=part)[0]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, PrepareError):
        return False
    return all(known.get(relative) == stamp for relative, stamp in found.items())


def clean_up(note, used):
    """Delete what a move left behind. Returns "" or why it is still there; the note stays while a later try can do
    it."""
    folder = left_over(note, used)
    if folder is None:
        note.clear()
        return ""
    move = note.read()
    if folder == move.old and not managed_marker_matches(move.new):
        return IN_USE.format(folder)   # the new folder can't be seen now (its drive is away): the old copy waits
    if not folder.is_dir():
        if not Path(folder.anchor).is_dir():
            return IN_USE.format(folder)   # its drive is away
        note.clear()
        return ""
    if not (_half(folder) or managed_marker_matches(folder)):
        note.clear()   # not Connect's folder (any more): never touched
        return ""
    if _in_use(folder):
        return IN_USE.format(folder)
    if folder == move.old and not _saves_as_copied(folder, move.new):
        log.warning("The old server folder holds a save that wasn't copied: it stays (code P28)")
        note.clear()
        return CHANGED.format(folder)
    if folder == move.old and not move.switched:
        # Connect ended in the middle of the switch. Written down before the first file goes: were the old folder
        # picked again half empty, the new one would count as the one that is left over.
        try:
            note.write(move.old, move.new, switched=True)
        except OSError:
            log.warning("The note of the move couldn't be written: nothing is deleted yet (code P27)")
            return LATER.format(folder)
    left = _remove(folder)
    if left:
        log.warning("The old server folder isn't gone yet: %d files are in use (code P23)",
                    sum(1 for path in left if not path.is_dir()))
        return IN_USE.format(folder)
    if folder == move.old:
        (move.new / COPIED).unlink(missing_ok=True)
    note.clear()
    return ""


def server_size(root):
    """Bytes delete_server_files frees."""
    return sum(tree_size(path) for path in _downloadable(root))


def _downloadable(root):
    """What Steam can bring again: SteamCMD, and the ARK server with its mods, but never its Saved folder."""
    found = [root / "steamcmd"]
    for folder, spare in ((root / "server", "ShooterGame"), (root / "server/ShooterGame", "Saved")):
        try:
            found += [entry for entry in sorted(folder.iterdir()) if entry.name.casefold() != spare.casefold()]
        except OSError:
            pass
    return [path for path in found if os.path.lexists(path)]


def delete_server_files(root, report):
    """The ARK server files go, the worlds, their saves, restore points and settings stay. Connect downloads the server
    again when this PC hosts next."""
    report(Progress(DELETE))
    _check_path(root)
    if not managed_marker_matches(root):
        raise PrepareError("That folder isn’t Connect’s own server folder, so nothing was deleted.")
    with install_lock(root):
        if _in_use(root):
            raise PrepareError("A world is running on this PC. Save and stop it first.")
        log.info("Deleting the ARK server files; worlds and saves stay (code P24)")
        (root / RECEIPT).unlink(missing_ok=True)   # first: half of the files never count as a server
        left = []
        for path in _downloadable(root):
            left += remove_tree(path, [root])
    if left:
        raise PrepareError(BUSY_FILE)


def anything_here(root):
    """True when a move has something to bring: a whole server, or a world's files."""
    if installed_here(root):
        return True
    for folder in (root / "worlds", root / SAVED):
        try:
            if any(folder.iterdir()):
                return True
        except OSError:
            continue
    return False
