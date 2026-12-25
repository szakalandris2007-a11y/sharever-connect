"""Smart Mod Sync: is this PC ready to join a world, against the mod versions its host has running?

The host's Connect reports which mods its server has, and in which version (worlds/host-mods). This PC
compares that with its own ARK Mods folder (Connect's receipts, Steam's own list) and with the old versions
it keeps (mod_store), and works out per mod what Get mods ready would do:

    READY    nothing: the same version, or Steam's or the player's own copy (left to them)
    HELD     nothing: it matches the host, and the newer version on Steam waits for the world's restart
    GET      it isn't on this PC: download it
    UPDATE   the host runs Steam's newest version and this PC has an older one: download it (the old one is kept)
    SWITCH   this PC keeps the host's version: switch back to it, no download
    RESTART  this PC has a newer version than the host and doesn't keep the host's: joining waits for a restart

A world that isn't running is compared with Steam's newest versions, which its next start uses. The world
card shows the outcome (views/mods_ready.py). Nothing here downloads or moves files by itself: Get mods ready
is always the player's own click, and the download runs as ClientModsModel's one job at a time.
"""

import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from PySide6.QtCore import QObject

from .background import read_later
from .client_mods import (ARK_OPEN, BUILT_IN, BY_CONNECT, BY_GAME, BY_STEAM, MISSING, READY as STATE_READY, REPAIR,
                          UPDATE as STATE_UPDATE, SteamItem)
from .game_discovery import ASE_CLIENT
from .mod_room import ARK_ROOM, TOOLS_ROOM, UNPACKED, Short
from .mod_store import GIB, LIMIT, MOST, size_of
from .server_preparation import _check_path, _drive
from .steam_vdf import read_vdf

log = logging.getLogger(__name__)

READY, HELD, GET, UPDATE, SWITCH, RESTART = "ready", "held", "get", "update", "switch", "restart"
GAME = "game"             # client_mods_qt.GAME: mods for playing on this PC
TODO = (GET, UPDATE, SWITCH)
# What the world card says (views/mods_ready.py words each one).
MISSING_CARD, GETTING, WAITING, STOPPED, SPACE, RESTARTS, HELD_CARD, READY_CARD, IDLE = (
    "missing", "getting", "waiting", "stopped", "space", "restart", "held", "ready", "idle")
STEAM_CARD = "steam"      # 0.5.0: mods the player's own Steam still has to get, or ARK still has to install
RUNNING = ("running", "starting")
HOST_REFRESH = 30.0       # seconds between reading a world's host report again
JUST_NOW = 30.0           # Join goes by a host report read at most this long ago
HOST_STALE = 600.0        # a host report older than this (no answer since) isn't trusted any more
LIST_REFRESH = 900.0      # seconds between checking that a followed list still exists
RECORD = "get-ready.json"     # in Connect's mods folder: a Get mods ready under way when Connect closed
LOCATION = "location.json"    # in Connect's mods folder: the folder the player chose for downloads
DOWNLOADS = "Sharever mod downloads"
_SPACE = re.compile(r"free space|disk space|disk full|code P01", re.I)
_DRIVE = re.compile(r"\bon ([A-Za-z]:)")


@dataclass(frozen=True)
class Local:
    """A mod in ARK's Mods folder: who put it there, its version when known, and its size (Connect's own)."""

    source: str | None
    version: str | None = None
    size: int | None = None


@dataclass(frozen=True)
class Scan:
    """What a look at this PC found (worker thread): the mods, the kept versions, the free space."""

    local: dict                 # mod id -> Local
    kept: dict                  # (mod id, version) -> size of the kept old version
    limit: int = LIMIT
    ark_drive: str = ""
    ark_free: int | None = None
    tools_drive: str = ""
    tools_free: int | None = None
    record: str | None = None   # world id of a Get mods ready that Connect was closed in the middle of
    at: float = 0.0
    protected: frozenset = frozenset()   # (mod id, version) a world last ran well with: always kept
    items: dict = field(default_factory=dict)   # through Steam: {mod id: SteamItem}, Steam's own record
    ark_open: bool = False


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    size: int | None            # download size (Steam's)
    action: str
    here: str | None = None     # the version on this PC
    host: str | None = None     # the version the host runs
    steam: str | None = None    # Steam's newest version
    source: str | None = None
    why: str = ""               # client_mods.DOWNLOAD, INSTALL or REPAIR


@dataclass(frozen=True)
class Stop:
    """Get mods ready stopped before the end: "cancelled", "ark" (ARK opened), "closed" (Connect closed
    meanwhile) or "error" with the reason."""

    reason: str
    detail: str = ""


@dataclass(frozen=True)
class Room:
    """Keeping the versions an update replaces would take the old-version store over its limit (board 20)."""

    needed: int
    limit: int
    titles: tuple
    raise_to: int
    drive: str
    free: int | None
    kept_anyway: tuple = ()     # titles whose replaced version a world last ran well with: kept whatever the choice


@dataclass(frozen=True)
class Readiness:
    """Everything the world card needs, worked out (views/mods_ready.py turns it into words)."""

    kind: str
    steps: tuple = ()
    todo: tuple = ()
    job: object = None
    stop: Stop | None = None
    short: Short | None = None
    running: bool = False
    reported: bool = False      # the host's own report of what it runs (worlds/host-mods, current)
    gone: bool = False          # the world's followed list no longer exists
    checked: float | None = None
    total: int = 0
    place: tuple | None = None  # steam_get.SteamGet.place(): the mod whose Steam page is open
    collection: bool = False    # the world names a Steam collection: one page there has all its mods
    in_steam: int = 0           # of todo: Steam has them (or is getting them), ARK hasn't installed them yet
    broken: tuple = ()          # of todo: ARK's own copy is damaged (client_mods.REPAIR)
    problem: str = ""           # why Steam's pages couldn't be opened
    steam_ids: frozenset = frozenset()   # the mods in_steam counts


def steam_versions(game_root):
    """{mod id: version} Steam itself keeps for ARK in this library (the player's subscriptions)."""
    steamapps = Path(game_root).parent.parent
    try:
        info = read_vdf(steamapps / "workshop" / f"appworkshop_{ASE_CLIENT}.acf")["appworkshop"]
        items = info.get("workshopitemsinstalled") or {}
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return {}
    found = {}
    for key, item in items.items() if isinstance(items, dict) else ():
        version = item.get("manifest") if isinstance(item, dict) else None
        if re.fullmatch(r"[0-9]{5,12}", str(key)):
            found[key] = version if isinstance(version, str) and re.fullmatch(r"[1-9][0-9]{0,19}", version) else None
    return found


def running_versions(host):
    """{mod id: version} the host runs now, from its current report; {} when there's none."""
    if host is None or not getattr(host, "current", False):
        return {}
    return {mod.id: mod.version for mod in host.mods if mod.state in ("active", "installed") and mod.version}


def plan_mods(states, host=None, local=None, details=None, kept=()):
    """(Step, …) for one world's mods. ``states``: client_mods.ModState (what Connect's own check says);
    ``host``: mods_api.HostMods or None; ``local``: {id: Local}; ``details``: {id: ModInfo}; ``kept``: the
    (id, version) pairs in the old-version store."""
    running = running_versions(host)
    local, details, kept = local or {}, details or {}, set(kept)
    steps = []
    for item in states:
        here = local.get(item.id)
        source = here.source if here is not None else item.source
        mine = here.version if here is not None else None
        info = details.get(item.id)
        steam = info.version if info is not None else None
        wanted = running.get(item.id)
        if source == BY_GAME or item.id in BUILT_IN:
            action = READY
        elif wanted is None:   # the world doesn't run it now: its next start uses Steam's newest
            action = {MISSING: GET, STATE_UPDATE: UPDATE}.get(item.state, READY)
        elif item.state == MISSING or source is None:
            action = SWITCH if (item.id, wanted) in kept else GET
        elif mine == wanted:
            action = HELD if steam and steam != wanted else READY
        elif mine is None:
            action = READY     # the player's own copy: nothing tells its version
        elif source == BY_CONNECT and (item.id, wanted) in kept:
            action = SWITCH
        elif source != BY_CONNECT:
            action = RESTART if steam and mine == steam else READY   # Steam keeps its own copies up to date
        elif steam and steam == wanted:
            action = UPDATE
        elif steam and mine == steam:
            action = RESTART
        else:
            action = UPDATE    # Steam's newest is the best guess; nothing older is ever thrown away unasked
        steps.append(Step(item.id, item.title, item.size, action, mine, wanted, steam, source))
    return tuple(steps)


def loaded_only_there(host, numbers):
    """The mods the host's server has loaded that aren't in the world's list ``numbers``: taken out of the list
    after the world started, or the list this PC read is old. ARK still asks every player for them."""
    if host is None or not host.current:
        return ()
    return tuple(mod.id for mod in host.mods if mod.state == "active" and mod.id not in numbers)


def plan_steam(states, host=None, details=None, items=None, ark_open=False):
    """plan_mods for the app, where the mods come through the player's own Steam. Steam only ever has the newest
    version, so there is nothing to switch back to: a host on an older one has to restart.

    ``items``: {id: client_mods.SteamItem}, Steam's own record. ``ark_open``: Steam updates mods before it opens ARK
    and not while it is open, so a player who is in ARK already can still join on the version both have."""
    running = running_versions(host)
    told = {mod.id for mod in host.mods} if running else ()
    details, items = details or {}, items or {}
    steps = []
    for item in states:
        info, own = details.get(item.id), items.get(item.id) or SteamItem()
        mine, wanted, newest = own.version, running.get(item.id), own.newest(info)
        need = GET if item.state == MISSING else UPDATE if item.state == STATE_UPDATE else READY
        if item.source == BY_GAME or item.id in BUILT_IN:
            action = READY
        elif running and item.id not in told:
            action = READY       # added to the list since the world started: only its next start uses it
        elif wanted is None or newest is None or wanted == newest:
            action = need
        elif mine == wanted and ark_open and item.state != MISSING:
            action = HELD
        else:
            action = RESTART
        steps.append(Step(item.id, item.title, item.size, action, mine, wanted, newest, item.source, item.why))
    return tuple(steps)


def adjusted(states, steps):
    """``states`` as the rest of Connect should see them once the host is taken into account: a mod held on
    the host's version, or one only a restart can fix, needs nothing; a switch counts as an update."""
    actions = {step.id: step.action for step in steps}
    result = []
    for item in states:
        action = actions.get(item.id)
        state = item.state
        if action in (READY, HELD, RESTART):
            state = STATE_READY
        elif action == SWITCH:
            state = STATE_UPDATE
        elif action == GET:
            state = MISSING
        elif action == UPDATE:
            state = STATE_UPDATE
        result.append(item if state == item.state else replace(item, state=state))
    return tuple(result)


def projected(kept, keep=(), take=(), protected=()):
    """Bytes the store would hold (mod_store.ModStore.projected, from a Scan's numbers): a protected version is
    never replaced."""
    entries, protected = dict(kept), set(protected)
    for number, version in take:
        entries.pop((number, version), None)
    for number, version, size in keep:
        if (number, version) in entries:
            continue
        for key in [key for key in entries if key[0] == number and key not in protected]:
            entries.pop(key)
        entries[(number, version)] = max(0, int(size or 0))
    return sum(entries.values())


def shortage(todo, scan, failed_drive=None):
    """Short for the steps still to do when a drive hasn't room for them, else None. ``failed_drive``: a
    download already stopped there for space (then the need is the unpacked estimate)."""
    if scan is None or scan.ark_free is None or scan.tools_free is None:
        return None
    sizes = [step.size for step in todo if step.action in (GET, UPDATE)]
    if not sizes or any(size is None for size in sizes):
        return None
    total = sum(sizes)
    unpacked = int(total * UNPACKED) if failed_drive else total
    ark_need = unpacked + ARK_ROOM
    tools_need = max(sizes) + TOOLS_ROOM
    same = scan.ark_drive.casefold() == scan.tools_drive.casefold()
    about = bool(failed_drive)
    if same:
        if scan.ark_free < ark_need + tools_need or failed_drive:
            return Short(ark_need + tools_need, scan.ark_free, scan.ark_drive, True, about)
        return None
    if scan.ark_free < ark_need or (failed_drive and failed_drive.casefold() == scan.ark_drive.casefold()):
        return Short(ark_need, scan.ark_free, scan.ark_drive, False, about)
    if scan.tools_free < tools_need or failed_drive:
        return Short(tools_need, scan.tools_free, scan.tools_drive, True, about)
    return None


def space_problem(problem):
    """True when a download stopped because a drive was full."""
    return bool(problem) and bool(_SPACE.search(problem))


def problem_drive(problem):
    match = _DRIVE.search(problem or "")
    return match.group(1).upper() if match else ""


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


def downloads_folder(home):
    """The folder for Steam's download tool: the one the player chose (Choose another folder), else ``home``."""
    home = Path(home)
    try:
        from .ark_worlds import read_record
        record = read_record(home / LOCATION)
    except Exception:   # noqa: BLE001 - a broken note means the usual folder
        return home
    folder = record.get("folder") if isinstance(record, dict) else None
    if not isinstance(folder, str) or not folder:
        return home
    chosen = Path(folder)
    return chosen if chosen.is_absolute() and not str(chosen).startswith("\\\\") else home


def check_folder(chosen, need=0):
    """The download folder inside ``chosen`` (a folder the player picked), made and checked. Raises ValueError
    with words to show. Blocking (a worker thread)."""
    chosen = Path(chosen)
    if not chosen.is_absolute() or str(chosen).startswith(("\\\\", "//")):
        raise ValueError("Choose a folder on a drive inside this PC, not a network folder.")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(chosen.anchor) != 3:
            raise ValueError("Choose a drive inside this PC, not a USB or network drive.")
    target = chosen / DOWNLOADS
    try:
        _check_path(target)
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
    except Exception as error:   # noqa: BLE001 - PrepareError, OSError: either way the folder won't do
        raise ValueError("Connect can’t write to that folder. Choose another one.") from error
    drive, free = free_space(target)
    if free is not None and need and free < need:
        from .client_mods_qt import size_text
        raise ValueError(f"{drive} has {size_text(free)} free, and the downloads need {size_text(need)}. Choose "
                         "another drive.")
    return target


@dataclass(frozen=True)
class ListOnPc:
    """A shared list's mods against this PC (the Mods page's list screen, board M04): how many are ready to
    play, each mod's download size where Steam said, and the ones Steam has a newer version of than Connect put
    here. ``ready`` is None when ARK isn't on this PC (nothing to compare with)."""

    total: int
    ready: int | None
    sizes: dict                 # mod id -> download size in bytes (Steam's), where known
    newer: tuple                # (mod id, title, updated unix time or None): Steam has a newer version
    fetched: dict               # names and sizes Steam answered now (ModInfo by id), for the model's cache
    states: dict = field(default_factory=dict)   # mod id -> READY, UPDATE or MISSING on this PC (with ARK here)
    disk: dict = field(default_factory=dict)     # mod id -> {version: bytes on disk}, as measured on this PC


def list_on_pc(engine, ids, details, fetch=None):
    """Blocking (a worker thread). ``ids`` the list's mod ids in order, ``engine`` ClientMods (or None without
    ARK), ``details`` what ClientModsModel already knows of each mod (ModInfo by id); ``fetch(ids)`` asks Steam
    for the ones it doesn't know yet (sizes and versions). Never downloads or changes anything."""
    from .client_mods import ModInfo, mod_ids
    numbers = [number for number in mod_ids(ids)][:200]
    details = dict(details or {})
    fetched = {}
    unknown = [number for number in numbers if number not in details and number not in BUILT_IN]
    if unknown and fetch is not None:
        try:
            fetched = dict(fetch(unknown) or {})
        except Exception:   # noqa: BLE001 - Steam not answering: the list shows what is known
            log.info("Steam's details for a list couldn't be read (code M45)")
            fetched = {}
        details.update(fetched)
    sizes = {number: info.size for number, info in details.items()
             if number in numbers and isinstance(getattr(info, "size", None), int) and info.size > 0}
    ready, newer, on_pc = None, [], {}
    if engine is not None:
        try:
            states = engine.states(numbers, details)
        except Exception:   # noqa: BLE001 - an odd Mods folder: say nothing about this PC rather than guess
            log.exception("Couldn't compare a list with this PC (code M46)")
            states = None
        if states is not None:
            ready = sum(1 for state in states if state.state == STATE_READY)
            on_pc = {state.id: state.state for state in states}
            for state in states:
                if state.state == STATE_UPDATE:
                    info = details.get(state.id) or ModInfo(state.id)
                    newer.append((state.id, state.title or info.title, info.updated))
    from .client_mods_qt import _disk_sizes
    return ListOnPc(len(numbers), ready, sizes, tuple(newer), fetched, on_pc, _disk_sizes(engine, numbers))


class SmartSync(QObject):
    """Smart Mod Sync for ClientModsModel (``model.sync``). Reads the hosts' reports, adjusts what the model
    offers, decides per mod between download, switch and nothing, and says what the world card shows."""

    def __init__(self, model, api, live=None, home=None, now=time.monotonic):
        super().__init__(model)
        self.model = model
        self.api = api
        self.live = live or (lambda: True)
        self.home = Path(home) if home is not None else Path(model.tools)   # Connect's own mods folder
        self.now = now
        self.hosts = {}          # world id -> HostMods, the last answer
        self.host_at = {}        # world id -> when that answer came
        self.host_asked = {}     # world id -> when worlds/host-mods was last asked
        self.host_calls = {}     # world id -> [call when the next host report is in] (Join)
        self.gone = {}           # world id -> True: its followed list no longer exists
        self.list_asked = {}     # world id -> when its followed list was last checked
        self.scan = None
        self.stopped = {}        # world id -> Stop
        self.failed_space = {}   # world id -> the drive a download ran out of space on
        self.failed_short = {}   # world id -> Short: what the run needed when it didn't start (client_mods_qt.Job)
        self.keep = {}           # world id -> False: update without keeping old files (board 20)
        self.record_seen = False
        self.sizes = {}          # (mod id, version, sha) -> size on disk (worker thread only)
        self.token = uuid.uuid4().hex[:8]   # background.read_later's keys: never another (gone) SmartSync's
        factory, home = model.engine_factory, self.home

        def engine(tools, root):
            # Steam's tool works in the folder the player chose (Choose another folder), if any. Read here, when
            # the model makes its engine on a worker thread, never on the UI thread.
            return factory(downloads_folder(tools) if Path(tools) == home else tools, root)

        model.engine_factory = engine

    @classmethod
    def attach(cls, model):
        """A SmartSync when ``model.social`` reaches sharever.app's mods routes, else None (tests, offline)."""
        social = model.social
        post = getattr(getattr(social, "client", None), "mods_post", None)
        if not callable(post) or model.tools is None:
            return None
        from .mods_api import ModsApi
        features = getattr(social, "features", None)
        has = getattr(features, "has", None)
        return cls(model, ModsApi(post), live=lambda: bool(callable(has) and has("modlists")))

    # Reading -----------------------------------------------------------------------------------------
    def listed(self, world_id, force=False):
        """The world's mods were just read: read what its host runs too (at most every HOST_REFRESH)."""
        if self.api is None or not self.live():
            return False
        asked = self.host_asked.get(world_id)
        if not force and asked is not None and self.now() - asked < HOST_REFRESH:
            return False
        self.host_asked[world_id] = self.now()
        api = self.api

        def work():
            from .mods_api import ModsError
            try:
                return world_id, api.host_mods(world_id), None
            except ModsError as error:
                return world_id, None, error.code

        read_later(self, f"host {world_id} {self.token}", work, self._host_read)
        return True

    def ask_host(self, world_id, done):
        """Join was pressed: what the host runs now, whatever was read before. ``done()`` once it answered (or
        couldn't). False when sharever.app can't be asked."""
        self.host_calls.setdefault(world_id, []).append(done)
        if self.listed(world_id, force=True):
            return True
        self.host_calls.pop(world_id, None)
        return False

    def _host_read(self, answer):
        self._take_host(answer)
        for done in self.host_calls.pop(answer[0], ()):
            done()

    def _take_host(self, answer):
        world_id, host, error = answer
        if host is None:
            log.info("No host report for a world (code M40): %s", error)
            if error == "not_found":
                self.hosts.pop(world_id, None)
            self.model.changed.emit()
            return
        before = self.extras(world_id)
        self.hosts[world_id] = host
        self.host_at[world_id] = self.now()
        if self.extras(world_id) != before:
            self.model.check()   # the server has mods loaded that this PC hasn't looked at yet
        link = host.link
        if link.sync == "follow" and link.modlist_id:
            self._check_list(world_id, link.modlist_id)
        else:
            self.gone.pop(world_id, None)
        self.model.changed.emit()

    def _check_list(self, world_id, list_id):
        asked = self.list_asked.get(world_id)
        if asked is not None and self.now() - asked < LIST_REFRESH:
            return
        self.list_asked[world_id] = self.now()
        api = self.api

        def work():
            from .mods_api import ModsError
            try:
                api.get(list_id)
                return world_id, False
            except ModsError as error:
                return world_id, True if error.code in ("not_found", "forbidden") else None

        def done(answer):
            world, gone = answer
            if gone is not None:
                self.gone[world] = gone
                self.model.changed.emit()

        read_later(self, f"list {world_id} {self.token}", work, done)

    def scan_work(self, engine, lists):
        """Worker thread (ClientModsModel.check): versions and sizes of the world's mods on this PC, the kept
        versions and the free space. None when ``engine`` isn't a ClientMods."""
        workshop = getattr(engine, "workshop", None)
        store = getattr(workshop, "store", None)
        if store is None or not callable(getattr(engine, "receipt", None)):
            return None
        numbers = sorted({number for numbers in lists.values() for number in numbers if number not in BUILT_IN})
        steam = steam_versions(engine.game_root)
        subscribed = frozenset(steam)
        local = {}
        for number in numbers:
            try:
                source = engine.source(number, subscribed)
                version = size = None
                if source == BY_CONNECT:
                    receipt = engine.receipt(number) or {}
                    version = receipt.get("version") if isinstance(receipt.get("version"), str) else None
                    key = (number, version, receipt.get("sha"))
                    if key not in self.sizes:
                        self.sizes[key] = size_of(engine.folder / number) + size_of(engine.folder / (number + ".mod"))
                    size = self.sizes[key]
                elif source == BY_STEAM:
                    version = steam.get(number)
                local[number] = Local(source, version, size)
            except Exception:   # noqa: BLE001 - one odd mod folder mustn't hide the others
                log.exception("Couldn't look at a mod (code M41)")
        kept = {(item.id, item.version): item.size for item in store.entries()}
        protected = frozenset(store.protected())
        ark_drive, ark_free = free_space(workshop.state)
        tools_drive, tools_free = free_space(engine.tools)
        record = None
        if not self.record_seen:
            self.record_seen = True
            try:
                from .ark_worlds import read_record
                saved = read_record(self.home / RECORD)
                record = saved.get("worldId") if isinstance(saved, dict) else None
            except Exception:   # noqa: BLE001 - no note, nothing to say
                record = None
        return Scan(local, kept, store.limit, ark_drive, ark_free, tools_drive, tools_free,
                    record if isinstance(record, str) else None, time.time(), protected,
                    dict(getattr(engine, "items", None) or {}), bool(engine.ark_open()))

    def scanned(self, scan):
        if scan is None:
            return
        self.scan = scan
        if scan.record and scan.record not in self.stopped and self.model.job is None:
            self.stopped[scan.record] = Stop("closed")   # Connect closed during Get mods ready
            self._forget_record()

    # Deciding ----------------------------------------------------------------------------------------
    def host(self, world_id):
        """The host's last report, while it is fresh enough to go by."""
        at = self.host_at.get(world_id)
        return self.hosts.get(world_id) if at is not None and self.now() - at < HOST_STALE else None

    def host_is_fresh(self, world_id):
        """The host's own report, read just now, from a server that starts or runs."""
        host, at = self.hosts.get(world_id), self.host_at.get(world_id)
        return host is not None and host.current and at is not None and self.now() - at < JUST_NOW

    def extras(self, world_id):
        """The mods the world's server has loaded beyond the world's list (through Steam)."""
        read = self.model.lists.get(world_id)
        if read is None or not self.model.through_steam:
            return ()
        return loaded_only_there(self.host(world_id), read[0])

    def steps(self, world_id):
        states = self.model.states.get(world_id) or ()
        scan = self.scan
        if self.model.through_steam:   # a version Connect kept is no use to ARK: nothing to switch to
            return plan_steam(states, self.host(world_id), self.model.details, scan.items if scan else None,
                              scan.ark_open if scan else False)
        kept = scan.kept.keys() if scan else ()
        return plan_mods(states, self.host(world_id), scan.local if scan else None, self.model.details, kept)

    def adjust(self, world_id, states):
        return adjusted(states, self.steps(world_id))

    def switches(self, world_id):
        """{mod id: version}: the mods Get mods ready switches to a kept version (no download)."""
        return {step.id: step.host for step in self.steps(world_id) if step.action == SWITCH and step.host}

    def keeping(self, world_id):
        return self.keep.get(world_id, True)

    def room(self, world_id):
        """Room when keeping what Get mods ready replaces would take the store over its limit, else None."""
        scan = self.scan
        if scan is None:
            return None
        keep, take, titles, anyway = [], [], [], []
        for step in self.steps(world_id):
            if step.action not in (UPDATE, SWITCH):
                continue
            here = scan.local.get(step.id)
            if here is not None and here.source == BY_CONNECT and here.version and here.size:
                keep.append((step.id, here.version, here.size))
                titles.append(step.title or f"Mod {step.id}")
                if (step.id, here.version) in scan.protected:
                    anyway.append(titles[-1])
            if step.action == SWITCH:
                take.append((step.id, step.host))
        if not keep:
            return None
        needed = projected(scan.kept, keep, take, scan.protected)
        if needed <= scan.limit or len(anyway) == len(keep):   # protected ones are kept anyway: nothing to ask
            return None
        step = 5 * GIB
        raise_to = min(MOST, max(scan.limit + step, -(-needed // step) * step))   # set_limit refuses more
        return Room(needed, scan.limit, tuple(titles), raise_to, scan.ark_drive, scan.ark_free, tuple(anyway))

    def readiness(self, world_id, world=None):
        """Readiness for the world card, or None while the world's mods aren't known (or it has none)."""
        model = self.model
        states = model.states.get(world_id)
        if not states:
            return None
        steps = self.steps(world_id)
        todo = tuple(step for step in steps if step.action in TODO)
        host = self.host(world_id)
        status = (world or {}).get("status") if isinstance(world, dict) else None
        running = status in RUNNING if status else bool(host is not None and host.current)
        reported = bool(host is not None and host.current and running)
        job = model.job if model.job is not None and (model.job.world_id, model.job.kind) == (world_id, GAME) \
            else None
        base = dict(steps=steps, todo=todo, running=running, reported=reported, gone=self.gone.get(world_id, False),
                    checked=model.checked_wall.get(world_id), total=len(steps))
        if model.through_steam and running and any(step.action == RESTART for step in steps):
            return Readiness(RESTARTS, **base)   # nothing this PC gets helps before that
        if model.through_steam and todo:
            known = {item.id: item.source for item in states}
            steam = model.steam
            there = frozenset(step.id for step in todo if known.get(step.id) == BY_STEAM)
            return Readiness(STEAM_CARD, place=steam.place(world_id), problem=steam.problem,
                             collection=bool(self.model.collections.get(world_id)), in_steam=len(there),
                             steam_ids=there, broken=tuple(step.id for step in todo if step.why == REPAIR), **base)
        if job is not None:
            return Readiness(GETTING, job=job, **base)
        if model.queued(world_id):
            return Readiness(WAITING, **base)
        if todo:
            stop = self.stopped.get(world_id)
            short = self.failed_short.get(world_id) or shortage(todo, self.scan, self.failed_space.get(world_id))
            if short is not None:
                return Readiness(SPACE, short=short, stop=stop, **base)
            if stop is not None:
                return Readiness(STOPPED, stop=stop, **base)
            return Readiness(MISSING_CARD, **base)
        if running and any(step.action == RESTART for step in steps):
            return Readiness(RESTARTS, **base)
        if not running:
            return Readiness(IDLE, **base)
        if any(step.action == HELD for step in steps):
            return Readiness(HELD_CARD, **base)
        return Readiness(READY_CARD, **base)

    # Acting ------------------------------------------------------------------------------------------
    def get_ready(self, world_id, keep=True):
        """The player's Get mods ready (or Continue): switch and download what the world needs."""
        self.keep[world_id] = bool(keep)
        self.stopped.pop(world_id, None)
        self.failed_space.pop(world_id, None)
        self.failed_short.pop(world_id, None)
        self.listed(world_id, force=True)
        started = self.model.download(world_id)
        self.model.changed.emit()
        return started

    def raise_limit(self, world_id, size, then):
        """Raise the old-version store's limit to ``size`` (the player's choice), then ``then()``."""
        engine = self.model.engine
        store = getattr(getattr(engine, "workshop", None), "store", None)
        if store is None:
            then()
            return

        def work():
            store.set_limit(size)
            return True

        def done(_):
            if self.scan is not None:
                self.scan = replace(self.scan, limit=size)
            then()

        read_later(self, f"store limit {self.token}", work, done)

    def check_again(self, world_id):
        """Check again (after freeing space): forget the full drive and look at the PC again."""
        self.failed_space.pop(world_id, None)
        self.failed_short.pop(world_id, None)
        self.model.check()

    def move_downloads(self, chosen, need, done):
        """Choose another folder: Steam's download tool and its cache move into ``chosen``. ``done(error text
        or "")`` on the GUI thread."""
        home = self.home

        def work():
            try:
                target = check_folder(chosen, need)
            except ValueError as error:
                return None, str(error)
            before.append(downloads_folder(home))
            remember(target)
            return target, ""

        before = []   # the folder until now, for a move that is refused

        def remember(folder):
            from .ark_worlds import write_record
            try:
                home.mkdir(parents=True, exist_ok=True)
                write_record(home / LOCATION, {"folder": str(folder)})
            except Exception:   # noqa: BLE001 - it still works for this session
                log.warning("The download folder choice couldn't be saved (code M42)", exc_info=True)

        def finished(answer):
            target, error = answer
            if target is not None and not self.model.set_tools(target):
                error = "Wait until the download finishes, then choose the folder again."
                # it isn't used now, so it isn't after a restart either
                read_later(self, f"location {self.token}", lambda: remember(before[0]), lambda _: None)
            if not error:
                self.failed_space.clear()
                self.failed_short.clear()
                log.info("Mod downloads moved to another folder (code M43)")
                self.model.check()
            done(error)

        read_later(self, f"move downloads {self.token}", work, finished)

    def started(self, job):
        """ClientModsModel._start: a note that survives Connect closing in the middle."""
        if job.kind != GAME:
            return
        path, world = self.home / RECORD, job.world_id

        def work():
            from .ark_worlds import write_record
            path.parent.mkdir(parents=True, exist_ok=True)
            write_record(path, {"worldId": world, "at": time.time()})
            return True

        read_later(self, f"record {self.token}", work, lambda _: None)

    def _forget_record(self):
        path = self.home / RECORD
        read_later(self, f"record {self.token}", lambda: path.unlink(missing_ok=True), lambda _: None)

    def finished(self, job, problem):
        """ClientModsModel._finished: remember why Get mods ready stopped. Returns the problem to show."""
        if job.kind != GAME:
            return problem
        world = job.world_id
        self._forget_record()
        if not problem:
            self.stopped.pop(world, None)
            self.failed_space.pop(world, None)
            self.failed_short.pop(world, None)
            self.keep.pop(world, None)
            return problem
        if problem == "cancelled":
            self.stopped[world] = Stop("cancelled")
        elif problem == ARK_OPEN:
            self.stopped[world] = Stop("ark")
        elif getattr(job, "short", None) is not None:   # it didn't start: the numbers say what is missing
            self.failed_short[world] = job.short
            self.stopped[world] = Stop("error", problem)
        elif space_problem(problem) and "Free up" in problem:   # it ran out on the way, with its numbers
            self.failed_space[world] = problem_drive(problem) or "?"
            self.stopped[world] = Stop("error", problem)
            log.info("Get mods ready ran out of space (code M44)")
        elif space_problem(problem):
            drive = problem_drive(problem) or (self.scan.ark_drive if self.scan else "")
            self.failed_space[world] = drive or "?"
            self.stopped[world] = Stop("error", f"There isn’t enough free space on {drive or 'the drive'}.")
            log.info("Get mods ready ran out of space (code M44)")
            return f"There isn’t enough free space on {drive or 'the drive'}."
        else:
            self.stopped[world] = Stop("error", problem)
        return problem
