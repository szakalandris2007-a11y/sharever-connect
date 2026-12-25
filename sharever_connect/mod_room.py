"""Room for mods on the drives: what each mod takes unpacked, what a whole download needs at its peak, and what
Steam's download tool still keeps of downloads that didn't finish. No Qt. Blocking: worker threads only."""

import logging
import os
import re
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

from .ark_studio_config import MOD_ID
from .ark_worlds import read_record, write_record
from .game_discovery import ASE_CLIENT
from .preparation_io import PrepareError, replace_file
from .server_preparation import _check_path
from .steam_vdf import without_items

log = logging.getLogger(__name__)

GIB = 1024**3
TOOLS_ROOM = GIB          # Steam's download tool wants this much free next to its cache (ark_workshop.acquire)
ARK_ROOM = 512 * 1024**2  # and the staging folder this much beyond the mod itself (ark_workshop._cook)
# How many times its download size a mod takes once unpacked, for a mod whose real size was never measured here.
# Workshop files are packed: the owner's 2.9 GB mod became 4.2 GB (1.45 times), so 2.5 leaves room for mods that
# pack better. It is only ever used to check the free space, never shown as a mod's size.
UNPACKED = 2.5
_VERSION = re.compile(r"[1-9][0-9]{0,19}")


@dataclass(frozen=True)
class Short:
    """Not enough free space: ``need`` bytes on ``drive``, which has ``free``. ``downloads``: the drive of the
    download folder is the short one (another folder can fix it); otherwise ARK's own drive is."""

    need: int
    free: int
    drive: str
    downloads: bool
    about: bool = False         # the need is an estimate (unpacked size)


# What a mod takes on disk --------------------------------------------------------------------------------
class DiskSizes:
    """The size on disk of the mods unpacked on this PC, per mod and version (mod-sizes.json next to the receipts).
    Only measured sizes; a damaged file counts as empty and is written anew."""

    MODS, VERSIONS = 600, 2

    def __init__(self, state):
        self.path = Path(state) / "mod-sizes.json"
        self.lock = threading.Lock()
        self.known = None

    def _read(self):
        if self.known is None:
            known = {}
            try:
                record = read_record(self.path)
                mods = record.get("mods") if isinstance(record, dict) else None
                for number, sizes in (mods.items() if isinstance(mods, dict) else ()):
                    if MOD_ID.fullmatch(number) and isinstance(sizes, dict):
                        good = {version: size for version, size in sizes.items() if _VERSION.fullmatch(version)
                                and type(size) is int and size > 0}
                        if good:
                            known[number] = good
            except (OSError, ValueError, PrepareError):
                known = {}
            self.known = known
        return self.known

    def get(self, number, version):
        with self.lock:
            return self._read().get(number, {}).get(version)

    def note(self, number, version, size):
        if not (isinstance(version, str) and _VERSION.fullmatch(version) and type(size) is int and size > 0):
            return
        with self.lock:
            known = self._read()
            if known.get(number, {}).get(version) == size:
                return
            sizes = known.pop(number, {})
            sizes.pop(version, None)
            sizes[version] = size
            while len(sizes) > self.VERSIONS:
                sizes.pop(next(iter(sizes)))
            known[number] = sizes   # last: the ones measured longest ago go first
            while len(known) > self.MODS:
                known.pop(next(iter(known)))
            try:
                write_record(self.path, {"mods": known})
            except (OSError, ValueError, PrepareError):
                log.info("A mod's size on disk couldn't be noted (code M85)")


# What a download needs -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class Need:
    """One mod still to download. ``down``: its download size; ``here``: the part of it Steam's cache already has;
    ``disk``: its measured size unpacked, or None; ``frees``: what the version it replaces gives back once the new
    one is in place (0 when that version is kept)."""

    down: int
    here: int = 0
    disk: int | None = None
    frees: int = 0


def peaks(groups, same_drive, keeps=False):
    """(most bytes needed on the download drive, most on ARK's drive, whether an estimate is in it) at any moment.

    ``groups``: the mods in order, those downloaded in one session together. A group is all on the download drive
    first. Then, one at a time, each mod is unpacked to ARK's drive while its download and the version it replaces
    are both still there; once it is in place its download goes, and so does the old version unless it is kept. On
    one drive both sides count together. The rooms that Connect's own later checks ask for are part of it.
    ``keeps``: the downloads stay (a server's: its next update then fetches only what changed)."""
    tools = ark = most_tools = most_ark = 0
    about = False
    for group in groups:
        for mod in group:
            tools += max(0, mod.down - mod.here)
        most_tools = max(most_tools, tools + (ark if same_drive else 0))
        for mod in group:
            about |= mod.disk is None
            disk = mod.disk if mod.disk is not None else int(mod.down * UNPACKED)
            most_ark = max(most_ark, ark + disk + (tools if same_drive else 0))
            ark += disk - mod.frees
            tools -= 0 if keeps else mod.down
    if same_drive:
        most = max(most_tools + TOOLS_ROOM, most_ark + ARK_ROOM)
        return most, most, about
    return most_tools + TOOLS_ROOM, most_ark + ARK_ROOM, about


def short_for(groups, tools_drive, tools_free, ark_drive, ark_free, keeps=False):
    """Short when a drive hasn't room for ``groups`` (peaks()), else None. A drive that can't be read counts as
    having room: Connect's checks along the way still stop in time."""
    groups = [group for group in groups if group]
    if not groups:
        return None
    same = tools_drive.casefold() == ark_drive.casefold()
    tools, ark, about = peaks(groups, same, keeps)
    if ark_free is not None and ark_free < ark:
        return Short(ark, ark_free, ark_drive, same, about)
    if tools_free is not None and tools_free < tools:
        return Short(tools, tools_free, tools_drive, True, about and same)
    return None


# What Steam's download tool keeps ------------------------------------------------------------------------
def folder_size(root):
    """Bytes of every file under ``root`` (folder links not followed). Each file is asked for its size itself:
    the size in a folder's listing lags behind for a file Steam is still writing."""
    total = 0
    pending = [root]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += os.stat(entry.path).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


class SteamCache:
    """Steam's Workshop cache in Connect's own folder (steamapps/workshop): downloads that wait to be installed or
    to be carried on. Each mod is content/346110/<id>, downloads/346110/<id> and an entry in Steam's record
    (appworkshop_346110.acf)."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.record = self.folder / f"appworkshop_{ASE_CLIENT}.acf"

    def _parts(self, number):
        return self.folder / "content" / ASE_CLIENT / number, self.folder / "downloads" / ASE_CLIENT / number

    def mods(self):
        """The ids of the mods something is kept of."""
        found = set()
        for side in ("content", "downloads"):
            try:
                with os.scandir(self.folder / side / ASE_CLIENT) as entries:
                    found |= {entry.name for entry in entries if MOD_ID.fullmatch(entry.name)
                              and entry.is_dir(follow_symlinks=False)}
            except OSError:
                continue
        return found

    def here(self, number, whole=True):
        """Bytes of mod ``number``'s download that are here. ``whole``: whether the finished copy counts (it is the
        version that is wanted); a download under way always does."""
        done, going = self._parts(number)
        return folder_size(going) + (folder_size(done) if whole else 0)

    def size(self):
        return folder_size(self.folder)

    def clear(self):
        """Everything goes: whatever was unfinished starts over."""
        try:
            _check_path(self.folder)
        except (OSError, PrepareError):
            return
        shutil.rmtree(self.folder, ignore_errors=True)

    def remove(self, number):
        """Mod ``number`` is installed: its part of the cache goes, every other mod's stays and can be carried on.

        Its entry leaves Steam's record first. Files without an entry are downloaded again; an entry without files
        would make Steam's tool answer "already here" for good. When the record can't be changed safely nothing is
        removed: the leftover shows in Settings."""
        if not self.mods() - {number}:
            self.clear()   # nothing else waits here
            return
        try:
            _check_path(self.folder)
            for part in self._parts(number):
                _check_path(part)
            if self.record.exists():
                data = self.record.read_bytes()
                text = data.decode("utf-8")
                fresh = without_items(text, ("workshopitemsinstalled", "workshopitemdetails"), number)
                if fresh != text:
                    staged = self.record.with_name(self.record.name + ".new")
                    staged.write_bytes(fresh.encode("utf-8"))
                    try:
                        replace_file(staged, self.record)
                    finally:
                        staged.unlink(missing_ok=True)
        except (OSError, ValueError, PrepareError):
            log.info("An installed mod's download stays in Steam's cache: its record couldn't be changed (code M86)")
            return
        for part in self._parts(number):
            shutil.rmtree(part, ignore_errors=True)
        try:
            for path in (self.folder / "downloads").iterdir():   # Steam's notes on a download under way
                if path.is_file() and re.search(rf"(?:^|_){number}(?:[._]|$)", path.name):
                    path.unlink(missing_ok=True)
        except OSError:
            pass
