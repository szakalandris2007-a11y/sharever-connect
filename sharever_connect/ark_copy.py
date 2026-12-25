"""Is ARK's own copy of a mod the one Steam has?

The player's Steam keeps a mod packed in steamapps/workshop/content/346110/<id>. ARK unpacks it into its own
Mods folder, but only while ARK is open, and it writes <id>.mod last. A server compares the unpacked copy, so
"Steam has it" and "there is a folder for it" say nothing yet: the folder may be from an older version or half
written. Seen on 24 December: Steam had 21 mods, ARK 17, and joining timed out.

look() compares names and times only, so it can run every minute. ARK gives every file the time it unpacked it, so
a file Steam wrote later was not unpacked yet. settle() reads files, and only where look() can't be sure: a file
Steam wrote again without changing it, and a file with the wrong size. Everything here only reads. Worker threads.
"""

import os
import struct
import zlib
from pathlib import Path

from .preparation_io import PrepareError, check_cancel

SAME = "same"              # ARK has exactly what Steam has (or Steam's files can't be read: nothing to compare)
ABSENT = "absent"          # ARK never unpacked it, or didn't finish
OLD = "old"                # Steam has newer files than ARK unpacked
DAMAGED = "damaged"        # ARK finished it, but files are missing or have another size: ARK leaves it like that
_MAGIC = 0x9E2A83C1
_BLOCK = 1024**2
KINDS = (".uasset", ".umap", ".info")


def _tree(root):
    """{relative path in lower case: (path, size, mtime_ns)} of every file under ``root``."""
    found, pending = {}, [(str(root), "")]
    while pending:
        folder, prefix = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                name = prefix + entry.name.casefold()
                if entry.is_dir(follow_symlinks=False):
                    pending.append((entry.path, name + "/"))
                elif entry.is_file(follow_symlinks=False):
                    info = entry.stat(follow_symlinks=False)
                    found[name] = (entry.path, info.st_size, info.st_mtime_ns)
    return found


def _source(content, number):
    """The folder ARK unpacks for Windows, or None when Steam's files aren't there."""
    windows = Path(content) / number / "WindowsNoEditor"
    return windows if windows.is_dir() else None


def _wanted(source):
    """{file ARK should have: (Steam's path, size, mtime_ns, packed)}."""
    wanted = {}
    for name, (path, size, changed) in _tree(source).items():
        if name.endswith(".z.uncompressed_size"):
            continue
        packed = name.endswith(".z")
        name = name[:-2] if packed else name
        if name.endswith(KINDS):   # anything else an author left in there doesn't decide whether ARK is ready
            wanted[name] = (path, size, changed, packed)
    return wanted


def _unpacked_size(path):
    with open(path, "rb") as file:
        head = file.read(32)
    if len(head) != 32:
        return None
    magic, _, _, size = struct.unpack("<4Q", head)
    return size if magic == _MAGIC else None


def _blocks(path, packed):
    """Steam's file as ARK would write it, in pieces."""
    with open(path, "rb") as file:
        if not packed:
            while block := file.read(_BLOCK):
                yield block
            return
        magic, chunk, _, size = struct.unpack("<4Q", file.read(32))
        if magic != _MAGIC or not 0 < chunk <= 4 * _BLOCK:
            raise ValueError("not a packed ARK file")
        count = (size + chunk - 1) // chunk
        if count > 200_000:
            raise ValueError("not a packed ARK file")
        table = [struct.unpack("<2Q", file.read(16)) for _ in range(count)]
        for small, big in table:
            if small > chunk + 65_536 or big > chunk:
                raise ValueError("not a packed ARK file")
            yield zlib.decompress(file.read(small), bufsize=big or 1)


def _equal(steam, packed, ark, cancel):
    try:
        with open(ark, "rb") as file:
            for block in _blocks(steam, packed):
                if cancel is not None:
                    check_cancel(cancel)
                if file.read(len(block)) != block:
                    return False
            return not file.read(1)
    except (ValueError, struct.error, zlib.error):
        return False


class ArkCopies:
    """The comparisons for one ARK and the Steam library it is in. What settle() read is remembered until a file
    of that mod changes."""

    def __init__(self, mods, content):
        self.mods, self.content = Path(mods), Path(content)
        self.settled = {}      # mod id -> (what the files looked like, SAME, OLD or DAMAGED)

    def _compare(self, number):
        """(state, signature, files settle() has to read). The state is the honest guess until it has."""
        marker = self.mods / f"{number}.mod"
        try:
            finished = marker.stat()
        except FileNotFoundError:
            return ABSENT, None, ()
        if not (self.mods / number).is_dir():
            return ABSENT, None, ()
        source = _source(self.content, number)
        if source is None:
            return SAME, None, ()
        wanted, have = _wanted(source), _tree(self.mods / number)
        newest = max((item[2] for item in wanted.values()), default=0)
        signature = (finished.st_mtime_ns, finished.st_size, newest, len(wanted), sum(i[1] for i in wanted.values()),
                     len(have), sum(i[1] for i in have.values()), max((i[2] for i in have.values()), default=0))
        missing = [name for name in wanted if name not in have]
        touched = [name for name in wanted if name in have and wanted[name][2] > have[name][2]]
        done = finished.st_mtime_ns >= newest
        if missing:
            return (DAMAGED if done else OLD), signature, ()
        read = tuple((name, wanted[name], have[name]) for name in wanted)
        if touched or not done:
            return OLD, signature, read
        return SAME, signature, read

    def look(self, number):
        """SAME, ABSENT, OLD or DAMAGED, from names and times (and what settle() found earlier)."""
        try:
            state, signature, _ = self._compare(number)
        except OSError:        # Steam or ARK is writing it right now
            return OLD
        known = self.settled.get(number)
        return known[1] if known is not None and signature is not None and known[0] == signature else state

    def needs_settling(self, number):
        try:
            _, signature, read = self._compare(number)
        except OSError:
            return False
        known = self.settled.get(number)
        return bool(read) and (known is None or known[0] != signature)

    def settle(self, number, cancel=None):
        """Read what look() can't tell, and remember it. Every file's size is compared; the contents only of the
        files Steam wrote after ARK unpacked them."""
        try:
            _, signature, read = self._compare(number)
            result = SAME
            for _name, (path, size, changed, packed), (ark, ark_size, ark_changed) in read:
                if cancel is not None:
                    check_cancel(cancel)
                later = changed > ark_changed
                if (_unpacked_size(path) if packed else size) != ark_size or (
                        later and not _equal(path, packed, ark, cancel)):
                    result = OLD if later else DAMAGED
                    if result == OLD:
                        break
        except (OSError, PrepareError):
            return None
        if read:
            self.settled[number] = (signature, result)
        return result
