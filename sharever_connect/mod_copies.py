"""Mods this PC already has through the player's own Steam, for the server's own copy.

A PC that both plays and hosts needs a mod twice: Steam keeps it for the game, and the ARK server has its own Mods
folder. Steam's files are the very package that Steam's download tool would fetch for the server, so a complete and
current copy is taken from there instead of downloading gigabytes again.

Steam's folder is only ever read. No Qt. Blocking: worker threads only.
"""

import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .ark_studio_config import MOD_ID
from .game_discovery import ASE_CLIENT
from .preparation_io import PrepareError
from .steam_vdf import read_vdf

log = logging.getLogger(__name__)

_VERSION = re.compile(r"[1-9][0-9]{0,19}")
LOOK_AGAIN = 60.0      # seconds: where ARK is, or Steam's web that didn't answer
FRESH = 300.0          # seconds an answer of Steam's web about a mod's newest version is used


@dataclass(frozen=True)
class Copy:
    """Mod ``number`` in Steam's Workshop folder: its files in ``folder``, ``version`` as Steam's record names it,
    ``size`` bytes."""

    number: str
    folder: Path
    version: str
    size: int


def find_game(manual=()):
    """ARK: Survival Evolved's folder on this PC (public branch first), or None. ``manual``: the folders the player
    pointed at in Settings (Locate…): an ARK only found that way was found by Settings and by nothing else."""
    from .game_discovery import ASE_CLIENT, discover

    clients = [item for item in discover(manual=tuple(manual)).installations
               if item.kind == "client" and item.app_id == ASE_CLIENT]
    clients.sort(key=lambda item: item.branch != "public")
    return clients[0].root if clients else None


def find_workshop():
    """steamapps/workshop of the Steam library ARK is installed in, or None. Also for an ARK the player pointed at
    in Settings (Locate…): its mods are copies this PC has as well."""
    from .game_discovery import located
    game = find_game(located())
    return Path(game).parent.parent / "workshop" if game is not None else None


def ask_steam(number):
    """client_mods.ModInfo of mod ``number`` as Steam's web describes it now, or None."""
    from .client_mods import fetch_details
    return fetch_details((number,)).get(number)


class SteamCopies:
    """The complete, current copies in the player's Steam. One per process (``shared``)."""

    def __init__(self, workshop=None, ask=None, now=time.monotonic):
        self._find, self._ask, self.now = workshop, ask, now
        self.lock = threading.Lock()
        self.place, self.looked = None, None
        self.infos = {}           # mod id -> (when, ModInfo)
        self.silent_until = 0.0   # Steam's web didn't answer: not asked again for every mod of a world

    def workshop(self):
        with self.lock:
            now = self.now()
            if self.looked is None or now - self.looked >= LOOK_AGAIN:   # ARK can move to another drive meanwhile
                self.looked = now
                try:
                    self.place = (self._find or find_workshop)()
                except Exception:   # noqa: BLE001 - then every mod is downloaded, as before
                    self.place = None
                    log.info("Steam's Workshop folder couldn't be looked for (code M90)", exc_info=True)
            return self.place

    def newest(self, number):
        """ModInfo with the version and size Steam has now, or None while that isn't known."""
        now = self.now()
        with self.lock:
            when, info = self.infos.get(number, (None, None))
            if when is not None and now - when < FRESH:
                return info
            if now < self.silent_until:
                return None
        info = (self._ask or ask_steam)(number)
        with self.lock:
            if info is None or not getattr(info, "version", None):
                self.silent_until = self.now() + LOOK_AGAIN
                return None
            self.infos[number] = (self.now(), info)
        return info

    def listed(self, number):
        """(version, size) of mod ``number`` in Steam's own record, or None. Reads only that record."""
        return self.record().get(number) if MOD_ID.fullmatch(str(number)) else None

    def record(self):
        """{mod id: (version, size)} of what Steam's record says is installed here."""
        place = self.workshop()
        if place is None:
            return {}
        try:
            info = read_vdf(place / f"appworkshop_{ASE_CLIENT}.acf")["appworkshop"]
            items = info["workshopitemsinstalled"]
            if info.get("appid") != ASE_CLIENT:
                return {}
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            return {}   # no record, or Steam is writing it
        found = {}
        for number, item in items.items() if isinstance(items, dict) else ():
            version, size = (item.get("manifest"), item.get("size")) if isinstance(item, dict) else (None, None)
            if (MOD_ID.fullmatch(number) and _VERSION.fullmatch(str(version)) and re.fullmatch(r"[1-9][0-9]{0,14}",
                                                                                               str(size))):
                found[number] = (version, int(size))
        return found

    def find(self, number):
        """Copy when every byte Steam's record names is in the mod's folder, else None: Steam is still downloading or
        updating it, or files are missing."""
        from .ark_workshop import _listed
        listed = self.listed(number)
        if listed is None:
            return None
        version, size = listed
        place = self.workshop()
        if place is None:   # its drive went away since
            return None
        folder = place / "content" / ASE_CLIENT / number
        try:
            files = _listed(folder)
        except (OSError, PrepareError):
            return None
        here = sum(info.st_size for _path, info in files)
        if here != size:
            log.info("A mod's copy in Steam's folder isn't complete: %d of %d bytes (code M91)", here, size)
            return None
        return Copy(number, folder, version, size)

    def current(self, number):
        """find(), when it is also the version Steam has now."""
        listed = self.listed(number)
        if listed is None:
            return None
        info = self.newest(number)
        copy = self.find(number) if info is not None and info.version == listed[0] else None
        return copy if copy is not None and copy.version == info.version else None


shared = SteamCopies()
