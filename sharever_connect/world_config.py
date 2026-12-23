"""Each world on a shared ARK install owns its own server configuration.

Studio worlds (from sharever.app) and local worlds share one dedicated-server install, and ARK
reads one GameUserSettings.ini and one Game.ini from it. Saves are already separate per world
(AltSaveDirectoryName). This module keeps a copy of each world's INIs under ``install/configs``
and swaps the right pair onto disk, atomically, when a world is about to start or be configured:

* ``active.json`` names the owner of the INIs that are on disk now.
* Switching first stores the on-disk INIs as the current owner's copy and as a timestamped
  backup, then stages the target's copy, journals the switch, writes both files and reads them
  back. An interrupted switch is completed on the next call.
* A local world with no copy yet starts from the install's original (pre-Studio) settings.
  The Studio world with no copy starts from empty files when it is being configured, and is
  refused at start: the website applies its revision again.

Callers hold the install lock and have checked that ARK is not running from the install.
Workshop mods are never removed; only the INIs change.
"""

import os
import re
import time
import uuid
from pathlib import Path

from .ark_studio import _atomic, _digest, _raw
from .ark_studio_config import FILES
from .ark_worlds import read_record, write_record
from .preparation_io import PrepareError
from .server_preparation import _check_path

STUDIO = "studio"
SHARED = "shared"
BACKUPS_KEPT = 10
# Bans and in-game admins belong to the world too (contract v2.3). ARK reads both from the install.
BANS, ADMINS = "BanList.txt", "AllowedCheaterSteamIDs.txt"
ACCESS = {BANS: "ShooterGame/Binaries/Win64", ADMINS: "ShooterGame/Saved"}
NAMES = (*FILES, BANS, ADMINS)
_OWNER = re.compile(r"studio|shared|local-[0-9a-f]{32}")


def local_owner(key):
    owner = f"local-{key}"
    if not _OWNER.fullmatch(owner):
        raise PrepareError("Couldn’t find that world on this PC.")
    return owner


class WorldConfigs:
    def __init__(self, install):
        self.install = Path(install)
        self.config = self.install / "server/ShooterGame/Saved/Config/WindowsServer"
        server = self.install / "server"
        self.paths = [self.config / name for name in FILES] + [server / ACCESS[name] / name for name in (BANS, ADMINS)]
        self.root = self.install / "configs"
        self.active_path = self.root / "active.json"
        self.switch_path = self.root / "switch.json"
        self.staged = self.root / "switch"
        self.backups = self.root / "backups"

    # -- reading -------------------------------------------------------------------------------

    def _disk(self):
        return [_raw(path) for path in self.paths]

    def owner(self):
        """The owner of the on-disk INIs. Installs from before this module are attributed once."""
        record = read_record(self.active_path)
        if record is not None:
            owner = record.get("owner") if isinstance(record, dict) else None
            if (not isinstance(owner, str) or record.get("version") != 1 or not _OWNER.fullmatch(owner)):
                raise PrepareError("Connect couldn’t read which world’s settings are in use. Restart Connect and "
                                   "try again.")
            return owner
        applied = read_record(self.install / "studio/applied.json")
        if applied and applied.get("fingerprints") == list(map(_digest, self._disk()[:len(FILES)])):
            return STUDIO
        return SHARED

    def _copy_dir(self, owner):
        return self.root / owner

    def stored(self, owner):
        """The owner's verified copy as a list of bytes-or-None, or None when there is no copy."""
        directory = self._copy_dir(owner)
        record = read_record(directory / "copy.json")
        if record is None:
            return None
        digests = record["files"]
        if len(digests) not in (len(FILES), len(NAMES)):
            raise PrepareError("A saved world settings copy is damaged. Connect left it unchanged.")
        files = []
        for name, digest in zip(NAMES, [*digests, *[None] * (len(NAMES) - len(digests))]):
            data = _raw(directory / name)
            if _digest(data) != digest:
                raise PrepareError(f"The saved {name} for this world did not verify. Connect left it unchanged.")
            files.append(data)
        return files

    # -- writing -------------------------------------------------------------------------------

    def _write_copy(self, directory, files, extra=None):
        _check_path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        # The record goes last: a copy without one is incomplete and never read.
        (directory / "copy.json").unlink(missing_ok=True)
        for name, data in zip(NAMES, files, strict=True):
            _atomic(directory / name, data)
            if _digest(_raw(directory / name)) != _digest(data):
                raise PrepareError("Connect couldn’t confirm a copy of the world settings. Try again.")
        write_record(directory / "copy.json", {"version": 1, "files": list(map(_digest, files)), **(extra or {})})

    def _backup(self, owner, files):
        if all(data is None for data in files):
            return
        now = time.time_ns()
        # Names sort in time order; the suffix keeps two switches in one tick apart.
        name = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now // 10**9))}-{now % 10**9:09d}-{owner}-{uuid.uuid4().hex[:6]}"
        self._write_copy(self.backups / name, files, {"owner": owner})
        kept = sorted((item for item in self.backups.iterdir() if item.is_dir()), key=lambda item: item.name)
        for old in kept[:-BACKUPS_KEPT]:
            for item in old.iterdir():
                item.unlink()
            old.rmdir()

    def _set_active(self, owner):
        self.root.mkdir(parents=True, exist_ok=True)
        write_record(self.active_path, {"version": 1, "owner": owner})

    def _recover(self):
        record = read_record(self.switch_path)
        if record is None:
            return
        target = record.get("to")
        if not isinstance(target, str) or not _OWNER.fullmatch(target):
            raise PrepareError("Connect couldn’t finish switching to this world’s settings. Restart Connect and try "
                               "again.")
        files = self._staged_files(record["files"])
        self._finish(target, files)

    def _staged_files(self, digests):
        files = []
        for name, digest in zip(NAMES, digests, strict=True):
            data = _raw(self.staged / name)
            if _digest(data) != digest:
                raise PrepareError(f"The staged {name} did not verify. Connect left your settings unchanged.")
            files.append(data)
        return files

    def _finish(self, target, files):
        for path, data in zip(self.paths, files, strict=True):
            _check_path(path.parent)
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic(path, data)
        if list(map(_digest, self._disk())) != list(map(_digest, files)):
            raise PrepareError("Connect couldn’t confirm the world settings were saved correctly. Try again.")
        self._set_active(target)
        self.switch_path.unlink()
        for name in NAMES:
            (self.staged / name).unlink(missing_ok=True)

    def _baseline(self, target, current):
        """What a world with no copy yet starts from: the Studio world from nothing (the website
        defines it), a local world from the install's original settings."""
        if target == STUDIO:
            return [None] * len(NAMES)
        if current == SHARED:
            return self._disk()
        return self.stored(SHARED) or [None] * len(NAMES)

    def activate(self, target, *, empty_ok=False):
        """Put ``target``'s INIs on disk. Returns True when the files changed."""
        if not _OWNER.fullmatch(target) or target == SHARED:
            raise PrepareError("Couldn’t find that world on this PC.")
        if os.path.lexists(self.install / "studio/ini-pending.json"):
            raise PrepareError("Connect was interrupted while setting up this world. Start it again so Connect can "
                               "finish.")
        _check_path(self.root)
        self._recover()
        current = self.owner()
        if current == target:
            if not self.active_path.exists():
                self._set_active(target)
            return False
        files = self.stored(target)
        if files is None:
            if target == STUDIO and not empty_ok:
                raise PrepareError("This world’s settings aren’t on this PC yet. Start the world again.")
            files = self._baseline(target, current)
        disk = self._disk()
        self._write_copy(self._copy_dir(current), disk)
        self._backup(current, disk)
        # Stage, journal, then write: an interruption is completed from the staged copy.
        self.staged.mkdir(parents=True, exist_ok=True)
        for name, data in zip(NAMES, files, strict=True):
            _atomic(self.staged / name, data)
        write_record(self.switch_path, {"version": 1, "to": target, "files": list(map(_digest, files))})
        self._staged_files(list(map(_digest, files)))
        self._finish(target, files)
        return True

    # -- one world's access lists -------------------------------------------------------------

    def read_access(self, owner, name):
        """``owner``'s BanList.txt or AllowedCheaterSteamIDs.txt (bytes or None): from disk while
        its settings are on disk, otherwise from its copy."""
        index = NAMES.index(name)
        if index < len(FILES) or not _OWNER.fullmatch(owner):
            raise ValueError("Not an access list.")
        if self.switch_path.exists():
            raise PrepareError("Connect is switching world settings on this install. Try again in a moment.")
        if self.owner() == owner:
            return self._disk()[index]
        files = self.stored(owner)
        return files[index] if files is not None else None

    def write_access(self, owner, name, data):
        """Replace one of ``owner``'s access lists, on disk or in its copy (caller holds the lock)."""
        index = NAMES.index(name)
        if index < len(FILES) or not _OWNER.fullmatch(owner) or owner == SHARED:
            raise ValueError("Not an access list.")
        _check_path(self.root)
        self._recover()
        if self.owner() == owner:
            path = self.paths[index]
            _check_path(path.parent)
            path.parent.mkdir(parents=True, exist_ok=True)
            _atomic(path, data)
            if _digest(_raw(path)) != _digest(data):
                raise PrepareError("Connect couldn’t confirm the world’s player list was saved. Try again.")
            if not self.active_path.exists():
                self._set_active(owner)
            return
        files = self.stored(owner)
        if files is None:
            files = self._baseline(owner, self.owner())
        files[index] = data
        self._write_copy(self._copy_dir(owner), files)


ACCESS_LIMIT = 1000
_STEAM_ID = re.compile(r"(?<![0-9])7656119[0-9]{10}(?![0-9])")


def world_owner(world):
    return STUDIO if world.studio else local_owner(world.key)


def _steam_ids(data):
    if not data:
        return []
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", "replace")
    else:
        text = data.decode("utf-8-sig", "replace")
    return list(dict.fromkeys(_STEAM_ID.findall(text)))[:ACCESS_LIMIT]


def access_lists(world):
    """The world's bans and in-game admins as Steam ID lists, for a handover package."""
    configs, owner = WorldConfigs(world.install), world_owner(world)
    return {"bans": _steam_ids(configs.read_access(owner, BANS)),
            "admins": _steam_ids(configs.read_access(owner, ADMINS))}


def world_settings_text(world, index=0):
    """The world's own GameUserSettings.ini (``index`` 1: Game.ini) as text, read only: from disk while its
    settings are on disk, else its copy (a local world never started: the install's original). None when
    unreadable."""
    from .ark_studio_config import SAFE_INI_SIZE, decode_ini
    try:
        configs, owner = WorldConfigs(world.install), world_owner(world)
        if configs.switch_path.exists():
            return None
        current = configs.owner()
        if current == owner:
            raw = configs._disk()[index]
        else:
            files = configs.stored(owner)
            if files is None and not world.studio:
                files = configs._disk() if current == SHARED else configs.stored(SHARED)
            raw = files[index] if files is not None and len(files) > index else None
        if raw is None:
            return ""
        if len(raw) > SAFE_INI_SIZE:
            return None
        return decode_ini(raw)[0]
    except Exception:  # noqa: BLE001  display only: a damaged copy is reported where it is used
        return None


def restore_access(world, access):
    """Write a handover package's bans and admins as the world's own lists (caller holds the lock)."""
    configs, owner = WorldConfigs(world.install), world_owner(world)
    for name, key in ((BANS, "bans"), (ADMINS, "admins")):
        ids = access.get(key, [])
        configs.write_access(owner, name, id_lines(ids))


def id_lines(ids):
    """Steam IDs as ARK's one-per-line list file, or None (no file) for an empty list."""
    return "".join(f"{value}\r\n" for value in ids).encode("ascii") if ids else None
