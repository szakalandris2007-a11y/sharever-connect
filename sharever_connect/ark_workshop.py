"""Valve acquisition and bounded installation of Windows ASE Workshop packages."""

import errno
import hashlib
import io
import logging
import os
import re
import shutil
import struct
import threading
import time
import uuid
import zlib
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .ark_studio_config import MOD_ID
from .ark_worlds import read_record, write_record
from .game_discovery import ASE_CLIENT, safe_component
from .preparation_io import PrepareCancelled, PrepareError, check_cancel, move, run_tool
from .server_preparation import (STALL_TRIES, Progress, _bootstrap, _check_path, _drive, _plain, _require_space,
                                 steam_reason, steam_tool_path, with_retries)
from .steam_vdf import read_vdf

log = logging.getLogger(__name__)

GIB = 1024**3
MAX_MOD = 24 * GIB
_MAGIC = 0x9E2A83C1
_DESC_TAG = bytes.fromhex("33ff22ff0200000001")
_EXECUTABLE = {".exe", ".dll", ".sys", ".com", ".scr", ".bat", ".cmd", ".ps1", ".msi", ".vbs", ".lnk"}
# SteamCMD checks the files it downloaded (not "Verifying installation...", its look at itself when it starts)
_CHECKING = re.compile(r"\bvalidating\b|\bverifying (?:install|update)\b", re.I)
# Seconds SteamCMD may show no sign of work (no line, no byte more in its download folder, no file read or written:
# preparation_io.run_tool) before it is closed and started again. Checking a large mod on a slow drive reads all the
# time, so it never counts.
STALL_AFTER = 300
# No limit on how long a download that does get on may take: 4 GB at 1 MB/s is over an hour.
LONGEST = 24 * 3600
STALLED = ("The download made no progress for {minutes} minutes, {tries} times in a row. Check your internet "
           "connection, then try again: it continues where it stopped.")
# Between two sums a chunk this big is read: often enough to say how far a large file is, and to stop on Cancel.
_BLOCK = 1024**2


UNPACKING, COPYING = "Unpacking", "Copying from your Steam"

FILES_BUSY = ("Another program, often an antivirus, is using the mod’s files. Close ARK if it’s open, then try "
              "again.")


@contextmanager
def plain_errors(path):
    """Windows' own errors while a mod's files are written or moved (still there after move()'s tries) become a
    PrepareError with words to show. What an interrupted swap needs stays on disk: the next run finishes it."""
    try:
        yield
    except OSError as error:
        log.warning("A mod's files couldn't be written (code M50)", exc_info=True)
        if getattr(error, "winerror", None) in (39, 112) or error.errno == errno.ENOSPC:
            raise full_drive(path, 512 * 1024**2) from error
        busy = PrepareError(FILES_BUSY)
        busy.kind = "busy"
        raise busy from error


def mod_space(path, minimum):
    """Enough free space for a mod on the drive of ``path``, else PrepareError with the missing amount."""
    try:
        _require_space(path, minimum)
    except PrepareError as error:
        raise short_of_space(path, minimum) from error


def short_of_space(path, minimum):
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        free = 0
    error = PrepareError(space_words(_drive(path), minimum, free))
    error.kind = "space"
    return error


def full_drive(path, minimum):
    """Steam's tool stopped because the drive was full."""
    try:
        if shutil.disk_usage(path).free >= minimum:   # enough for Connect's own check, not for this mod
            error = PrepareError(f"Not enough free space on {_drive(path)} for this mod. Free up space there, then "
                                 "try again. (code P01)")
            error.kind = "space"
            return error
    except OSError:
        pass
    return short_of_space(path, minimum)


def space_words(drive, need, free, about=False):
    """ "Not enough free space on C:. The mods need about 12.3 GB there while they install, and 8.1 GB is free. Free
    up 4.2 GB, then try again. (code P01)" """
    whole = lambda size: f"{size / GIB:.1f} GB"   # noqa: E731
    return (f"Not enough free space on {drive}. The mods need {'about ' if about else ''}{whole(need)}, and {whole(free)} "
            f"is free. Free up {missing_words(need, free)}, then try again. (code P01)")


def missing_words(need, free):
    """ "4.2 GB": what is missing, rounded up."""
    return f"{max(1, -(-(need - free) * 10 // GIB)) / 10:.1f} GB"


def _read(stream, length):
    data = stream.read(length)
    if len(data) != length:
        raise PrepareError("The mod’s download is incomplete.")
    return data


def unpack_asset(source, output, cancel, tick=None):
    """Unreal's little-endian compressed chunk table, followed by zlib streams."""
    magic, chunk, packed, unpacked = struct.unpack("<4Q", _read(source, 32))
    count = (unpacked + chunk - 1) // chunk if chunk else 0
    if (magic != _MAGIC or not 1 <= chunk <= 4 * 1024**2 or not 1 <= count <= 200_000
            or not 0 < unpacked <= MAX_MOD or not 0 < packed <= MAX_MOD):
        raise PrepareError("The Workshop asset header is invalid.")
    table = [struct.unpack("<2Q", _read(source, 16)) for _ in range(count)]
    if sum(c for c, _ in table) != packed or sum(u for _, u in table) != unpacked:
        raise PrepareError("The Workshop chunk table is inconsistent.")
    for index, (compressed, expanded) in enumerate(table):
        check_cancel(cancel)
        expected = min(chunk, unpacked - index * chunk)
        if not 0 < compressed <= expected + 65_536 or expanded != expected:
            raise PrepareError("The Workshop asset chunk has an invalid size.")
        decompressor = zlib.decompressobj()
        try:
            block = decompressor.decompress(_read(source, compressed), expanded + 1)
        except zlib.error as error:
            raise PrepareError("One of the mod’s files is damaged.") from error
        if len(block) != expanded or not decompressor.eof or decompressor.unused_data or decompressor.unconsumed_tail:
            raise PrepareError("A Workshop asset did not decompress to the expected size.")
        output.write(block)
        if tick is not None:
            tick(len(block))
    if source.read(1):
        raise PrepareError("The Workshop asset has unexpected trailing data.")
    return unpacked


def _metadata(path):
    _check_path(path)
    with path.open("rb") as stream:
        data = stream.read(1024**2 + 1)
    if not data or len(data) > 1024**2:
        raise PrepareError("Invalid Workshop metadata size.")
    return data


def _unreal_string(stream):
    size, = struct.unpack("<i", _read(stream, 4))
    if not 1 <= abs(size) <= 16_384:
        raise PrepareError("Invalid Workshop metadata string.")
    wide = size < 0
    ending = b"\0\0" if wide else b"\0"
    data = _read(stream, abs(size) * len(ending))
    if not data.endswith(ending):
        raise PrepareError("Invalid Workshop metadata terminator.")
    value = data[:-len(ending)].decode("utf-16-le" if wide else "utf-8", errors="strict")
    if re.search(r"[\0\r\n]", value):
        raise PrepareError("Invalid Workshop metadata text.")
    return value, struct.pack("<i", size) + data


def descriptor(number, directory):
    content = io.BytesIO(_metadata(directory / "mod.info"))
    name, encoded_name = _unreal_string(content)
    count, = struct.unpack("<I", _read(content, 4))
    if not name or not 1 <= count <= 128:
        raise PrepareError("The Workshop item has no valid cooked map package.")
    maps = [_unreal_string(content) for _ in range(count)]
    if any(not value or ".." in value or "\\" in value or ":" in value for value, _ in maps):
        raise PrepareError("The Workshop item has an invalid map package name.")
    meta = _metadata(directory / "modmeta.info")
    contents = io.BytesIO(meta)
    pairs, = struct.unpack("<I", _read(contents, 4))
    if not 1 <= pairs <= 1024:
        raise PrepareError("The Workshop metadata table is invalid.")
    attributes = {}
    for _ in range(pairs):
        key, _ = _unreal_string(contents)
        value, _ = _unreal_string(contents)
        if key in attributes:
            raise PrepareError("The Workshop metadata has a duplicate key.")
        attributes[key] = value
    if contents.read(1) or attributes.get("ModType") not in ("1", None):
        raise PrepareError("This mod isn’t a standard ARK mod, so Connect can’t use it. Remove it on "
                           "the world’s Mods tab.")
    mod_path = f"../../../ShooterGame/Content/Mods/{number}".encode("ascii") + b"\0"
    return (struct.pack("<Q", int(number)) + encoded_name + struct.pack("<I", len(mod_path)) + mod_path
            + struct.pack("<I", count) + b"".join(encoded for _, encoded in maps) + _DESC_TAG + meta)


def _listed(root):
    """[(path as text, stat)] of every file under ``root``, each looked at once; a redirected path is refused."""
    _check_path(root)
    if not root.is_dir():
        raise PrepareError("Some mod files are missing. Start the world again so Connect can download them.")
    files = []

    def unreadable(error):
        raise PrepareError("A Workshop directory could not be read.") from error

    for folder, directories, names in os.walk(root, followlinks=False, onerror=unreadable):
        for component in directories:
            if not safe_component(component) or not _plain(os.lstat(os.path.join(folder, component))):
                raise PrepareError("The Workshop package contains a redirected or invalid path.")
        for component in names:
            path = os.path.join(folder, component)
            info = os.lstat(path)
            if not safe_component(component) or not _plain(info):
                raise PrepareError("The Workshop package contains a redirected or invalid path.")
            files.append((path, info))
        if len(files) > 150_000:
            raise PrepareError("The mod has too many files.")
    return files


def _files(root):
    paths = [Path(path) for path, _info in _listed(root)]
    return sorted(paths, key=lambda path: path.relative_to(root).as_posix().casefold())


def _digest(path, cancel=None, tick=None):
    """SHA-256 of a file, block by block: ``tick(bytes)`` and ``cancel`` also work inside a file of gigabytes."""
    digest = hashlib.sha256()
    buffer = memoryview(bytearray(_BLOCK))
    with path.open("rb", buffering=0) as file:
        while count := file.readinto(buffer):
            digest.update(buffer[:count])
            if cancel is not None:
                check_cancel(cancel)
            if tick is not None:
                tick(count)
    return digest


def _hash(path):
    _check_path(path)
    return _digest(path).hexdigest()


def stat_signature(content, mod_file):
    """Sizes and change times of a mod's files: cheap to read, and different whenever a file changed. Each file is
    looked at once: a world's mods can be tens of thousands of files, and a report that says which mods run has
    ten seconds for all of them."""
    items = [(os.fspath(mod_file), mod_file.stat())]
    items += sorted(_listed(content), key=lambda item: item[0])
    seen = [(path, info.st_size, info.st_mtime_ns) for path, info in items]
    return hashlib.sha256(repr(seen).encode("utf-8")).hexdigest()


# What was read in full in this session, for every Workshop of one state folder: {mod id: (stat signature, receipt)}.
# A web start makes four of them (prepare, apply, start, launch), and each one read every mod file again.
_VERIFIED = {}
_VERIFIED_LOCK = threading.Lock()


def _verified(state):
    with _VERIFIED_LOCK:
        return _VERIFIED.setdefault(os.path.normcase(os.path.abspath(state)), {})


# Full fingerprints taken a moment ago, for the one case where reading every file again proves nothing new:
# the same files, moved into place by a rename. (content, mod file) -> (seal, fingerprint). See moved().
_SEALED = {}
_SEALED_LOCK = threading.Lock()
_SEALED_MOST = 8


def _key(content, mod_file):
    return os.path.normcase(os.path.abspath(content)), os.path.normcase(os.path.abspath(mod_file))


def _mark(name, info):
    """What says a file is the very same, unchanged file: its place in the mod, its size, its change time and
    the file system's own id for it (a rename on one drive keeps that id). None when the id isn't known."""
    if not info.st_ino:
        return None
    return name, info.st_size, info.st_mtime_ns, info.st_ino


def _seal(content, mod_file):
    """The marks of a mod's files as they are now, or None when they can't all be told."""
    info = mod_file.lstat()
    marks = [_mark("", info) if _plain(info) else None]
    for path in _files(content):
        info = path.lstat()
        marks.append(_mark(path.relative_to(content).as_posix(), info) if _plain(info) else None)
    return None if None in marks else marks


def moved(staged, targets):
    """``staged`` (content folder, mod file), fingerprinted in full a moment ago, were renamed to ``targets``.
    The next fingerprint(*targets) then reads the files again only if anything about them differs. Used once, then
    forgotten.

    Why that is as safe as reading them all again:

    - Damaged files. A rename moves a folder's entry on one drive; it reads and writes no file, so it can't damage
      one. What was read in full is what is there now, as long as it is the same files, unwritten since. That is
      what is compared: every name, size and change time, and the file system's own id of each file, taken before
      its bytes were read. A file that is swapped, added, missing, cut short or written to differs in one of them,
      and then everything is read again. (Windows also refuses to rename a folder while a program has a file in it
      open, so nothing can still be writing into it.) A file system without lasting ids (exFAT) always differs.
    - Redirected paths. The comparison walks the folder again and looks at every name in it, exactly as a full read
      does, so a link or a junction put there meanwhile is refused.
    - An interrupted swap. Nothing changes there: the intent is on disk before the first rename, the receipt is
      written only after this check, and recover() undoes a swap without one. After a restart nothing is
      remembered here, so every check reads the files."""
    with _SEALED_LOCK:
        known = _SEALED.pop(_key(*staged), None)
        if known is not None:
            _SEALED[_key(*targets)] = (known[0], known[1], True)


_READING = threading.local()


@contextmanager
def reading(tick):
    """While it is on, fingerprint() on this thread calls ``tick(bytes)`` as it reads."""
    _READING.tick = tick
    try:
        yield
    finally:
        _READING.tick = None


def fingerprint(content, mod_file, cancel=None):
    """SHA-256 over a mod's files (names and contents). Says how far it is through reading()."""
    tick = getattr(_READING, "tick", None)
    key = _key(content, mod_file)
    with _SEALED_LOCK:
        known = _SEALED.pop(key, None)
    if known is not None and known[2]:   # only right after moved(): every other call reads the files
        try:
            if _seal(content, mod_file) == known[0]:
                return known[1]   # the very files that were read in full before they were renamed here
        except OSError:
            pass
    digest = hashlib.sha256()
    info = mod_file.lstat() if os.path.lexists(mod_file) else None
    marks = [_mark("", info) if info is not None else None]   # taken before a file is read, never after
    _check_path(mod_file)
    digest.update(_digest(mod_file, cancel).digest())
    checked = set()
    for path in _files(content):   # checks the folder's own path, and every name in it for links
        if cancel is not None:
            check_cancel(cancel)
        if path.parent not in checked:
            # Each folder's whole path once, not once per file: for a mod with tens of thousands of files that
            # was most of the time an install took.
            _check_path(path.parent)
            checked.add(path.parent)
        info = path.lstat()
        if not _plain(info):
            raise PrepareError("Choose a normal folder on this PC, not a shortcut or a network folder.")
        relative = path.relative_to(content).as_posix()
        marks.append(_mark(relative, info))
        name = relative.encode("utf-8")
        digest.update(struct.pack("<I", len(name)) + name + _digest(path, cancel, tick).digest())
    for folder in checked:   # and once more at the end: none of them led elsewhere while its files were read
        _check_path(folder)
    sha = digest.hexdigest()
    with _SEALED_LOCK:
        _SEALED.pop(key, None)
        if None not in marks:
            while len(_SEALED) >= _SEALED_MOST:
                _SEALED.pop(next(iter(_SEALED)))
            _SEALED[key] = (marks, sha, False)
    return sha


def _cook(source, output, cancel, progress=None):
    """Unpack a downloaded Workshop item into ``output``. ``progress(done, total)`` in unpacked bytes, about
    four times a second and once at the end. Returns the unpacked size: what the mod takes on disk."""
    files = _files(source)
    expanded = 0
    destinations = []
    seen = set()
    assets = 0
    for path in files:
        name = path.relative_to(source)
        if name.name.casefold().endswith(".z.uncompressed_size"):
            continue
        compressed = name.suffix.casefold() == ".z"
        target = name.with_suffix("") if compressed else name
        folded = target.as_posix().casefold()
        if (not safe_component(target.name) or folded in seen or target.suffix.casefold() in _EXECUTABLE):
            raise PrepareError("The Workshop package contains unsafe or duplicate asset paths.")
        seen.add(folded)
        size = path.stat().st_size
        if compressed:
            with path.open("rb") as file:
                magic, _, _, size = struct.unpack("<4Q", _read(file, 32))
                if magic != _MAGIC:
                    raise PrepareError("Unrecognized Workshop compression.")
        expanded += size
        if expanded > MAX_MOD:
            raise PrepareError("The extracted Workshop package exceeds the supported size.")
        destinations.append((path, target, compressed, size))
        assets += target.suffix.casefold() in (".uasset", ".umap")
    if not assets:
        raise PrepareError("The mod has no Windows files, so the server can’t use it.")
    mod_space(output.parent, expanded + 512 * 1024**2)
    output.mkdir()
    tick = counter(progress, expanded) if progress is not None else None
    made = set()
    for path, target, compressed, size in destinations:
        check_cancel(cancel)
        target = output / target
        if target.parent not in made:
            target.parent.mkdir(parents=True, exist_ok=True)
            made.add(target.parent)
        with path.open("rb") as file, target.open("xb") as destination:
            if compressed:
                if unpack_asset(file, destination, cancel, tick) != size:
                    raise PrepareError("The Workshop package size changed during extraction.")
            else:
                _copy(file, destination, size, cancel, tick)
    if progress is not None:
        progress(expanded, expanded)
    return expanded


def counter(progress, total, every=0.25):
    """``tick(bytes)`` that adds up and calls ``progress(done, total)`` about four times a second."""
    done, told = 0, time.monotonic()

    def tick(count):
        nonlocal done, told
        done += count
        now = time.monotonic()
        if now - told >= every:
            told = now
            progress(min(done, total) if total else done, total)
    return tick


def _copy(source, output, size, cancel, tick=None):
    count = 0
    while block := source.read(1024**2):
        check_cancel(cancel)
        count += len(block)
        if count > size:
            raise PrepareError("The mod changed while Connect copied it.")
        output.write(block)
        if tick is not None:
            tick(len(block))
    if count != size:
        raise PrepareError("The mod changed while Connect copied it.")


def _bytes(folder):
    """What a mod's folder holds, for a percentage; None when it can't be read."""
    try:
        return sum(path.stat().st_size for path in _files(folder)) or None
    except (OSError, PrepareError):
        return None


LOOKING = "Checking the installed files"   # before a download: is the version here still intact?


class Workshop:
    def __init__(self, install, state):
        self.install = install
        self.state = state
        self.content = install / "server/ShooterGame/Content/Mods"
        self.downloads = install / "steamcmd/steamapps/workshop"
        self.intent = state / "mod-pending.json"
        self.verified = _verified(state)   # mod id -> (stat signature, receipt): no full re-hash while nothing changed
        # Called about every 2 seconds while Steam downloads (progress for the UI). True when it saw the download
        # grow: with SteamCMD's own lines, that is what tells a working download from a stalled one.
        self.on_activity = None
        self.sleep = time.sleep   # between tries after Steam's connection dropped (tests make it instant)
        self.reporting = None     # acquire's ``report`` while it runs, for the steps inside _publish (tell())
        self.looking = ""         # the stage installed() reports while it reads a mod's files in full
        self.measured = lambda number, version, size: None   # a mod was unpacked: what it takes on disk
        self.fetched = {}         # mod id -> (folder, version) that prefetch() downloaded in this run of mods
        self.copies = None        # mod_copies.SteamCopies: mods the player's own Steam has are copied from there
        self.unpacking = UNPACKING   # the stage while files are written: UNPACKING, or COPYING from Steam's folder
        self.source_ok = lambda: None   # raises when the source changed while it was read

    def tell(self, stage, done=None, total=None, detail=""):
        """Say what the install is doing now ("Unpacking" with bytes, "Installing"), through acquire's report."""
        report = self.reporting
        if report is not None:
            report(Progress(stage, done, total, detail))

    def _receipt(self, number):
        return self.state / f"mod-{number}.json"

    def _targets(self, number):
        return self.content / number, self.content / (number + ".mod")

    def downloaded(self, number):
        manifest = self.downloads / f"appworkshop_{ASE_CLIENT}.acf"
        try:
            _check_path(manifest)
            info = read_vdf(manifest)["appworkshop"]
            item = info["workshopitemsinstalled"][number]
            version = item["manifest"]
            source = self.downloads / "content" / ASE_CLIENT / number
            if info.get("appid") != ASE_CLIENT or not re.fullmatch(r"[1-9][0-9]{0,19}", version):
                return None
            _check_path(source)
            return (source, version) if source.is_dir() else None
        except (OSError, KeyError, TypeError, ValueError):
            return None

    def installed(self, number, cancel=None):
        """The receipt of mod ``number`` when its installed files are exactly what was installed.

        The full SHA-256 check reads every file (often gigabytes), so it runs once per session and
        again only when a file's size or change time differs."""
        receipt = read_record(self._receipt(number))
        if receipt is None:
            self.verified.pop(number, None)
            return None
        try:
            signature = stat_signature(*self._targets(number))
        except (OSError, PrepareError):
            self.verified.pop(number, None)
            return None
        known = self.verified.get(number)
        if known is not None and known == (signature, receipt):
            return receipt
        tick = None
        if self.looking and self.reporting is not None:
            stage, size = self.looking, _bytes(self._targets(number)[0])
            tick = counter(lambda done, total: self.tell(stage, done, total, number), size)
        try:
            with reading(tick):
                sha = fingerprint(*self._targets(number), cancel=cancel)
            if sha == receipt["sha"]:
                self.verified[number] = (signature, receipt)
                return receipt
        except (OSError, KeyError):
            pass
        self.verified.pop(number, None)
        return None

    def _watched(self, number):
        """on_activity for a start, which has no job of its own to count: the start card's line says how much of
        mod ``number`` is down, "Downloading · 1.2 of 2.9 GB · about 3 min left". True when it grew."""
        from .mod_progress import DOWNLOAD, Pace, left_text, of_words, shown_size
        from .mod_room import SteamCache

        cache, pace = SteamCache(self.downloads), Pace()
        info = self.copies.newest(number) if self.copies is not None else None
        fresh = self.downloaded(number) is None   # an update downloads only what changed: its size isn't known
        size = info.size if info is not None and fresh else None
        most = None

        def look():
            nonlocal most
            here, now = cache.here(number, whole=False), time.monotonic()
            grew = most is not None and here > most
            if most is None:
                pace.mark(DOWNLOAD, now)
            elif grew:
                pace.moved(DOWNLOAD, here - most, now)
            most = max(most or 0, here)
            if not here or not grew:
                return grew
            if size:
                left = left_text(pace.update({DOWNLOAD: max(0, size - most)}, now))
                words = of_words(min(most, size), size) + (f" · {left}" if left else "")
            else:
                words = shown_size(most)
            self.tell(f"Downloading · {words}", min(most, size) if size else None, size, number)
            return True

        return look

    def _pacer(self, number=None):
        """run_tool's ``activity`` during a download: the free space, and on_activity (the UI's progress; a start
        has none, so mod ``number``'s own download is counted for its card)."""
        ready_at = 0.0
        look = self.on_activity or (self._watched(number) if number is not None and self.reporting else None)

        def verify_space():
            # About every 2 seconds, counted from the END of the last check, and never more than a third of the
            # time: ``on_activity`` measures Steam's download folder, which takes seconds for a large mod. Counted
            # from its start, a check that took over 2 seconds ran again at once, on every turn of run_tool's
            # loop (build26: one core busy, nothing read or written, the job stuck at "99%").
            nonlocal ready_at
            began = time.monotonic()
            grew = False
            if began >= ready_at:
                try:
                    mod_space(self.install, 512 * 1024**2)
                    if look is not None:
                        grew = look() is True
                finally:
                    ended = time.monotonic()
                    ready_at = ended + max(2.0, 2 * (ended - began))
            return grew   # bytes arrived: not silent, even when SteamCMD prints nothing for minutes

        return verify_space

    def prefetch(self, numbers, cancel, report):
        """Download several mods in ONE SteamCMD session (one sign-in instead of one per mod). Nothing is
        installed here: acquire() then takes each mod from ``fetched`` without running SteamCMD again.

        A mod counts only with SteamCMD's own "Success. Downloaded item <id>" line and its entry in Steam's
        record, exactly as acquire() asks for. Returns the ids that did; the others go through acquire() as
        before. Raises what stopped the session (cancel, ARK open, no space, a stall), with what was finished
        before it kept in ``fetched``."""
        self.fetched = {}
        numbers = tuple(dict.fromkeys(numbers))
        if len(numbers) < 2 or any(not isinstance(number, str) or not MOD_ID.fullmatch(number) for number in numbers):
            return ()
        self.recover(cancel)
        check_cancel(cancel)
        mod_space(self.install, 1024**3)
        _bootstrap(self.install, cancel, report)
        arguments = ["+@ShutdownOnFailedCommand", "1", "+@NoPromptForPassword", "1", "+login", "anonymous"]
        for number in numbers:
            try:
                known = read_record(self._receipt(number)) is not None
            except (OSError, ValueError, PrepareError):
                known = False
            # As in acquire: "validate" for a mod that isn't here yet, not for an update of one that is.
            arguments += ["+workshop_download_item", ASE_CLIENT, number, *(() if known else ("validate",))]
        arguments.append("+quit")
        succeeded = []

        def watch(line):
            match = re.match(r"Success\. Downloaded item ([0-9]{1,20})(?:\b|\s)", line, re.I)
            if match and match.group(1) in numbers and match.group(1) not in succeeded:
                succeeded.append(match.group(1))
            elif _CHECKING.search(line):
                report(Progress("Checking files"))
            elif re.match(r"Downloading item [0-9]", line, re.I):
                report(Progress("Downloading"))   # the next mod of the session

        report(Progress("Downloading", detail=", ".join(numbers)))
        try:
            with steam_tool_path(self.install) as root:
                run_tool(root / "steamcmd/steamcmd.exe", arguments, cancel, watch, timeout=LONGEST,
                         silent_timeout=STALL_AFTER, activity=self._pacer())
        finally:
            for number in succeeded:
                download = self.downloaded(number)
                if download is not None:
                    self.fetched[number] = download
        return tuple(self.fetched)

    def acquire(self, number, cancel, report):
        """Download mod ``number`` (or take what prefetch() brought) and install it. Returns its receipt. Raises
        PrepareError with words to show."""
        self.reporting = report
        try:
            with plain_errors(self.state):
                return self._acquire(number, cancel, report)
        finally:
            self.reporting = None

    def _acquire(self, number, cancel, report):
        if not isinstance(number, str) or not MOD_ID.fullmatch(number):
            raise PrepareError("Invalid Workshop item identifier.")
        self.recover(cancel)
        self.sweep()
        check_cancel(cancel)
        mod_space(self.install, 1024**3)
        # Installed and intact: ask Steam only whether there's a newer version (no "validate", which
        # re-reads every downloaded file). Nothing is downloaded or installed again when there isn't.
        self.looking = LOOKING
        try:
            prior = self.installed(number, cancel)
        finally:
            self.looking = ""
        if number not in self.fetched:   # a mod prefetch() brought is down already: nothing downloads now
            here = self._without_download(number, prior, cancel, report)
            if here is not None:
                return here
        _bootstrap(self.install, cancel, report)
        if number not in self.fetched:
            report(Progress("Checking for updates" if prior else "Downloading", detail=number))
        completed = False

        said = []   # SteamCMD's error lines, for a plain reason when it fails

        def watch(line):
            nonlocal completed
            completed |= bool(re.match(rf"Success\. Downloaded item {number}(?:\b|\s)", line, re.I))
            if line.startswith("ERROR!") or "state is 0x" in line or "failure" in line.lower():
                said.append(line[:200])
                del said[:-20]
            elif _CHECKING.search(line):
                report(Progress("Checking files", detail=number))

        def attempt():
            nonlocal completed
            completed = False
            said.clear()
            with steam_tool_path(self.install) as root:
                code = run_tool(root / "steamcmd/steamcmd.exe", [
                    "+@ShutdownOnFailedCommand", "1", "+@NoPromptForPassword", "1", "+login", "anonymous",
                    "+workshop_download_item", ASE_CLIENT, number, *(() if prior else ("validate",)), "+quit",
                ], cancel, watch, timeout=LONGEST, silent_timeout=STALL_AFTER, activity=self._pacer(number))
            download = self.downloaded(number)
            if code or not completed or download is None:
                kind, reason = steam_reason(said, self.install, 512 * 1024**2) if code or said else (None, "")
                if kind == "space":
                    error = full_drive(self.install, 512 * 1024**2)
                elif kind is not None:
                    error = PrepareError(f"Steam couldn’t download mod {number}. {reason}")
                else:
                    error = PrepareError(f"Steam couldn’t download mod {number}. Check that it’s still public on "
                                         "the Steam Workshop, then try again.")
                error.kind = kind
                raise error
            return download

        ready = self.fetched.pop(number, None)
        if ready is not None and ready == self.downloaded(number):
            source, version = ready   # prefetch() downloaded it in this run, with SteamCMD's own Success line
        else:
            # A dropped Steam connection (sleep, Wi-Fi) or a stall is tried again: SteamCMD continues where it
            # stopped (its files stay), after a wait that grows from 15 seconds: five tries at most, three when
            # it stood still each time.
            try:
                source, version = with_retries(attempt, cancel, report, sleep=self.sleep)
            except PrepareError as error:
                if getattr(error, "kind", None) != "stalled":
                    raise
                stalled = PrepareError(STALLED.format(minutes=max(1, round(STALL_AFTER / 60)), tries=STALL_TRIES))
                stalled.kind = "stalled"
                raise stalled from error
        if prior and prior["version"] == version:
            report(Progress("Up to date", detail=number))
            return prior
        if prior:
            prior = self.installed(number, cancel)   # files may have changed while Steam ran
            if prior and prior["version"] == version:
                return prior
        self._ours(number, prior)
        return self._publish(number, version, self._windows(number, source), cancel)

    def _ours(self, number, prior):
        """Files in mod ``number``'s place that Connect didn't put there are never replaced."""
        if any(os.path.lexists(path) for path in self._targets(number)) and prior is None:
            owner = read_record(self._receipt(number))
            if (not owner or owner.get("id") != number or not re.fullmatch(r"[a-f0-9]{64}", owner.get("sha", ""))
                    or not re.fullmatch(r"mod-txn-[a-f0-9]{32}", owner.get("job", ""))):
                raise PrepareError(f"Workshop item {number} conflicts with existing unverified server files.")

    @staticmethod
    def _windows(number, source):
        """The folder with the item's Windows files."""
        windows = source / "WindowsNoEditor"
        if windows.is_dir():
            return windows
        if not (source / "mod.info").is_file() or (source / "LinuxNoEditor").exists():
            raise PrepareError(f"Mod {number} has no Windows version, so the server can’t use it. Remove it on "
                               "the world’s Mods tab.")
        return source

    def _without_download(self, number, prior, cancel, report):
        """The receipt of mod ``number`` when nothing has to be downloaded for it: the player's own Steam has its
        newest version complete on this PC (copied from there; Steam's folder is only read), or such a copy is in
        place already and still the newest. None: Steam's download tool does it, as it always did."""
        copies = self.copies
        if copies is None:
            return None
        ours = self.downloaded(number) is not None
        listed = copies.listed(number)
        if listed is None and (prior is None or ours):
            return None
        info = copies.newest(number)
        if info is None:
            return None
        if prior is not None and prior["version"] == info.version:
            if ours:
                return None   # Steam's tool has it too and answers in seconds
            # It was copied before. Steam's tool knows nothing of it and would download all of it to compare.
            report(Progress("Up to date", detail=number))
            return prior
        copy = copies.current(number)
        if copy is None:
            return None
        self._ours(number, prior)

        def unchanged():
            if copies.find(number) != copy:
                raise PrepareError("Steam changed the mod while Connect copied it.")

        self.unpacking, self.source_ok = COPYING, unchanged
        try:
            receipt = self._publish(number, copy.version, self._windows(number, copy.folder), cancel)
            log.info("A mod was copied from the player's Steam, not downloaded: %d bytes (code M92)", copy.size)
            return receipt
        except PrepareCancelled:
            raise
        except (OSError, PrepareError) as error:
            if getattr(error, "kind", None) in ("space", "busy"):
                raise
            log.warning("A mod couldn't be copied from the player's Steam, so it is downloaded (code M93): %s", error)
            check_cancel(cancel)
            return None
        finally:
            self.unpacking, self.source_ok = UNPACKING, lambda: None

    def _publish(self, number, version, source, cancel):
        job = "mod-txn-" + uuid.uuid4().hex
        stage = self.state / job
        with TemporaryDirectory(prefix="mod-staging-", dir=self.state) as workspace:
            folder = Path(workspace)
            self.tell(self.unpacking, 0, None, number)
            size = _cook(source, folder / "content", cancel,
                         progress=lambda done, total: self.tell(self.unpacking, done, total, number))
            self.source_ok()
            payload = descriptor(number, folder / "content")
            with (folder / "descriptor").open("xb") as file:
                file.write(payload)
                file.flush()
                os.fsync(file.fileno())
            self.tell("Installing", 0, size, number)
            with reading(counter(lambda done, total: self.tell("Installing", done, total, number), size)):
                sha = fingerprint(folder / "content", folder / "descriptor", cancel=cancel)
            check_cancel(cancel)
            move(folder, stage, cancel)
        fresh = (stage / "content", stage / "descriptor")
        _check_path(self.content)
        self.content.mkdir(exist_ok=True)
        backups = stage / "backup"
        backups.mkdir()
        targets = self._targets(number)
        for target in targets:
            _check_path(target)
        had = [target.exists() for target in targets]
        write_record(self.intent, {"job": job, "id": number, "had": had})
        try:
            for index, (staged, target) in enumerate(zip(fresh, targets)):
                if had[index]:
                    move(target, backups / str(index), cancel)
                move(staged, target, cancel)
            actual = fingerprint(*self._targets(number), cancel=cancel)
            if sha != actual:
                raise PrepareError("The installed Workshop item did not match its staged files.")
            receipt = {"id": number, "version": version, "sha": sha, "job": job}
            write_record(self._receipt(number), receipt)
            self.intent.unlink()
            self.measured(number, version, size)
            return receipt
        except BaseException:
            self.recover()
            raise

    def unfinished(self):
        """The id of the mod whose files a swap was moving when Connect stopped, until recover() has undone it; None
        otherwise. Whatever is in the Mods folder under that id isn't a finished mod."""
        try:
            pending = read_record(self.intent)
            if not isinstance(pending, dict) or not isinstance(pending.get("id"), str):
                return None
            receipt = read_record(self._receipt(pending["id"])) if MOD_ID.fullmatch(pending["id"]) else None
        except (OSError, ValueError, PrepareError):
            return None
        done = isinstance(receipt, dict) and receipt.get("job") == pending.get("job")
        return None if done else pending["id"]

    def sweep(self):
        """Remove the half-unpacked folders a stop left (nothing refers to them; they can be gigabytes). Between
        jobs only."""
        try:
            _check_path(self.state)
            for path in self.state.glob("mod-staging-*"):
                _check_path(path)
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
        except (OSError, PrepareError):
            log.info("A half-unpacked mod couldn't be removed yet (code M83)")

    def recover(self, cancel=None):
        """Undo a swap that never finished, or forget the note of one that did. Every step can be done again, so a
        step Windows refuses (another program has a file open) leaves the rest for the next call: nothing is lost."""
        with plain_errors(self.state):
            self._recover(cancel)

    def _recover(self, cancel):
        pending = read_record(self.intent)
        if pending is None:
            return
        number, job = pending["id"], pending["job"]
        had = pending["had"]
        if (not MOD_ID.fullmatch(number) or not re.fullmatch(r"mod-txn-[a-f0-9]{32}", job)
                or not isinstance(had, list) or len(had) != 2 or any(type(value) is not bool for value in had)):
            raise PrepareError("The Workshop transaction record is invalid.")
        stage = self.state / job
        _check_path(stage)
        receipt = read_record(self._receipt(number))
        if receipt and receipt.get("job") == job:
            if not self.installed(number, cancel):
                # The swap was finished, but the files aren't what was written (a power cut). They go: the mod is
                # simply missing and downloads again. (Until build27 this was an error that stopped every later
                # install.) The receipt stays, without files it stands for nothing; mod_store.settle still needs
                # it to keep the version this one replaced.
                if cancel is not None:
                    check_cancel(cancel)
                log.warning("An installed mod's files were damaged when Connect stopped (code M84)")
                stage.mkdir(exist_ok=True)
                aside = stage / ("damaged-" + uuid.uuid4().hex)
                aside.mkdir()
                for index, target in enumerate(self._targets(number)):
                    _check_path(target)
                    if target.exists():
                        move(target, aside / str(index), cancel)
        else:
            for index, (name, target) in enumerate(zip(("content", "descriptor"), self._targets(number))):
                staged, backup = stage / name, stage / "backup" / str(index)
                for path in (staged, target, backup):
                    _check_path(path)
                if not staged.exists() and target.exists():
                    move(target, staged, cancel)
                if backup.exists():
                    if target.exists():
                        raise PrepareError("Workshop recovery found conflicting files.")
                    move(backup, target, cancel)
                if had[index] != target.exists():
                    raise PrepareError("Workshop recovery could not restore the previous item.")
        self.intent.unlink(missing_ok=True)
