"""The mods a friend's world needs, on this PC: what's missing, the offer to download them, and progress.

Qt side of client_mods. Filesystem work and downloads run on worker threads; every result comes back
on the GUI thread through ``_done``. The world's mod list comes from sharever.app (worlds/get, which a
crew player may read); names, sizes and versions come from the Steam Workshop.
"""

import logging
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices

from .client_mods import (ARK_OPEN, BUILT_IN, BY_GAME, BY_STEAM, MISSING, READY, SERVER_RUNNING, UPDATE, ClientMods,
                          ModInfo, ModState, ServerMods, fetch_details, mod_ids, steam_wanted)
from .estimates import span_text
from .preparation_io import PrepareCancelled, PrepareError
from .steam_get import SteamGet

log = logging.getLogger(__name__)

FRESH = 30.0             # Download and Join use a mod list read at most this long ago, else read it first
REFRESH = 60.0           # seconds between asking sharever.app for a world's mods again (0.4.9: was 300;
                         # a change in world_stamp() asks at once)
STAMPED_REFRESH = 600.0  # the same for a world whose worlds/list stamp is known: a change of it asks at once
RETRY = 30.0             # a worlds/get that failed is asked again this long after (doubling, at most STAMPED_REFRESH)
ANSWER_DEADLINE = 60.0   # a worlds/get with no answer this long is asked again
CATCH_UP = 300.0         # back from no network or to the window: re-read the lists read longer ago than this
ASKED = object()         # _listed's stamp: the one its worlds/get went out with
HOST_REPORT_EVERY = 300.0   # worlds/host-mods (what the host runs) is read again this often: under HOST_STALE


def world_stamp(world):
    """What in a worlds/list row says the world's mods may have changed. sharever.app bumps `revision` by one on
    every change to settings, INI, mods (set and order), launch, map, name, preset, privacy or host PC; heartbeats,
    status and saves leave it alone. `updatedAt` moves on every row update, heartbeats included, so it is not
    part of the stamp (22 Dec: it made every world a worlds/get every minute). The linked mod list and the crew
    aren't covered by `revision`, so they are compared themselves: linking a list doesn't bump the world's
    revision, and a list's new revision doesn't touch the world row at all, so `modlistLatestRevision` (the
    linked list's newest revision) is what says a followed list moved on. sharever.app sends the modlist fields
    from its 22 Dec release; before it they are absent (None), the stamp can't see list changes, and the
    10-minute read (STAMPED_REFRESH) and the catch-up reads are what bring them."""
    return (world.get("revision"), world.get("modsCount"), world.get("modlistId"), world.get("modlistRevision"),
            world.get("modlistSync"), world.get("modlistLatestRevision"), world.get("crewId"))
RECHECK = 60.0           # seconds between looking at the Mods folders again (cheap: no Steam)
DETAILS_REFRESH = 900.0  # seconds between asking Steam for sizes and versions again
SLOW, FAST = 5 * 1024**2, 25 * 1024**2   # download speeds (bytes/s) for the time estimate
GAME, SERVER = "game", "server"          # mods for playing here / for the server of a world this PC hosts
SPEED_WINDOW = 8.0                        # seconds of download the shown speed is averaged over


def size_text(size):
    if size is None:
        return ""
    if size >= 1024**3:
        return f"{size / 1024**3:.1f} GB"
    if size >= 1024**2:
        return f"{max(1, round(size / 1024**2))} MB"
    return "under 1 MB"


def time_text(size):
    """"about 5–20 min" for ``size`` bytes, from a slow and a fast home connection."""
    if not size:
        return ""
    return "about " + span_text(size / FAST, size / SLOW)


def count_text(count):
    return f"{count} mod" + ("" if count == 1 else "s")


def speed_text(speed):
    """"6.2 MB/s" for bytes per second, "" while unknown."""
    if not speed:
        return ""
    if speed >= 1024**2:
        return f"{speed / 1024**2:.1f} MB/s"
    return f"{max(1, round(speed / 1024))} KB/s"


def left_text(seconds):
    """"about 40 s left", "about 3 min left", "about 2 h left"; "" while unknown."""
    if seconds is None or seconds < 0:
        return ""
    if seconds < 60:
        return f"about {max(5, int(round(seconds / 5.0)) * 5)} s left"
    if seconds < 3600:
        return f"about {max(1, round(seconds / 60))} min left"
    return f"about {round(seconds / 3600)} h left"


@dataclass
class Job:
    world_id: str
    numbers: tuple
    index: int = 0              # the mod being downloaded, from 0
    title: str = ""
    done: int = 0               # bytes of this mod so far
    total: int | None = None    # bytes of all mods in the job
    finished: int = 0           # bytes of the mods already installed
    kind: str = "game"          # GAME or SERVER
    cancel: threading.Event = field(default_factory=threading.Event)
    samples: deque = field(default_factory=deque)   # (clock time, bytes of the whole job) for the speed
    shown: float = 0.0          # the highest fraction shown so far: progress never goes back
    checking: bool = False      # looking at a mod already on this PC (nothing to download yet)
    installing: bool = False    # Steam is done; the mod is being unpacked into ARK's Mods folder
    steps: dict = field(default_factory=dict)   # mod id -> kept version to switch to, no download (mod_sync)
    keep: bool = True           # the versions this job replaces go to the old-version store (mod_store)

    def next_mod(self, index, title):
        """Mod ``index`` begins (its bytes count from 0 again)."""
        self.index, self.title, self.done = index, title, 0
        self.installing = False

    def advance(self, done, limit=None, now=None):
        """Steam's tool has written ``done`` bytes of this mod. Its folder shrinks for a moment when it unpacks or
        moves files, so a smaller number never takes progress back."""
        if limit:
            done = min(done, limit)
        self.done = max(self.done, done)
        now = time.monotonic() if now is None else now
        self.samples.append((now, self.finished + self.done))
        while len(self.samples) > 2 and now - self.samples[0][0] > SPEED_WINDOW:
            self.samples.popleft()

    def complete(self, size):
        """The current mod is in place: its whole size counts as done."""
        self.finished += size or 0
        self.done = 0

    @property
    def speed(self):
        """Bytes per second over the last few seconds, or None before there's enough to tell."""
        if len(self.samples) < 2:
            return None
        (first, start), (last, end) = self.samples[0], self.samples[-1]
        return (end - start) / (last - first) if last - first >= 2 and end >= start else None

    @property
    def time_left(self):
        """Seconds until the job's bytes are in, from the speed: None while the total or the speed isn't known."""
        speed = self.speed
        if not self.total or not speed or speed <= 0:
            return None
        return max(0.0, (self.total - self.finished - self.done) / speed)

    @property
    def fraction(self):
        if not self.total:
            return None
        self.shown = max(self.shown, max(0.0, min(1.0, (self.finished + self.done) / self.total)))
        return self.shown


@dataclass(frozen=True)
class WorldMods:
    """What one world needs on this PC. ``states`` is [client_mods.ModState] in load order."""

    states: tuple
    job: Job | None = None
    error: str = ""

    @property
    def needed(self):
        return tuple(item for item in self.states if item.state in (MISSING, UPDATE))

    @property
    def missing(self):
        return tuple(item for item in self.states if item.state == MISSING)

    @property
    def updates(self):
        return tuple(item for item in self.states if item.state == UPDATE)

    @property
    def size(self):
        """Download size of the mods still needed, or None when Steam didn't say."""
        sizes = [item.size for item in self.needed]
        return None if not sizes or any(size is None for size in sizes) else sum(sizes)

    @property
    def not_in_steam(self):
        """Through Steam: the needed mods the player's Steam isn't subscribed to."""
        return tuple(item for item in self.needed if item.source != BY_STEAM)

    @property
    def ready(self):
        return bool(self.states) and not self.needed

    def status(self):
        """One short line: "Mods ready to play ✓", "2 mods missing · 1.2 GB", "Downloading mods… 40%"."""
        if self.job is not None and self.job.checking:
            return f"Checking the mod you already have… mod {self.job.index + 1} of {len(self.job.numbers)}"
        if self.job is not None:
            fraction = self.job.fraction
            parts = ([f"{int(fraction * 100)}%"] if fraction is not None else []) + [
                f"mod {self.job.index + 1} of {len(self.job.numbers)}"]
            speed = speed_text(self.job.speed)
            return "Downloading mods… " + " · ".join(parts + ([speed] if speed else []))
        if self.ready:
            return "Mods ready to play ✓"   # the game's: the server has its own line
        parts = []
        if self.missing:
            parts.append(f"{count_text(len(self.missing))} missing")
        if self.updates:
            parts.append(f"{count_text(len(self.updates))} to update")
        size = size_text(self.size)
        return " · ".join(parts + ([size] if size else []))

    def offer(self, name):
        """The question for Get mods ready / Later."""
        size, wait = size_text(self.size), time_text(self.size)
        bits = ", ".join(part for part in (size, wait) if part)
        amount = f" ({bits})" if bits else ""
        if self.missing:
            what = f"{count_text(len(self.missing))} you don’t have"
            if self.updates:
                what += f" and {count_text(len(self.updates))} with an update"
        else:
            what = f"{count_text(len(self.updates))} with an update"
        return (f"{name} uses {what}{amount}. Get them ready now? Then ARK doesn’t have to download them when you "
                "join, which can take a long time or fail.")


def server_status(mods):
    """The server line: "Server mods ready ✓", "Server: 2 mods to download · 1.1 GB", or progress."""
    if mods.job is not None:
        # The server keeps its own files, apart from the game's: said, or it looks like the same download again.
        return "Downloading the server’s own copy… " + mods.status().removeprefix("Downloading mods… ")
    if mods.ready:
        return "Server mods ready ✓"
    size = size_text(mods.size)
    return f"Server: {count_text(len(mods.needed))} to download" + (f" · {size}" if size else "")


def server_offer(mods, files_ready=True):
    """Get ready now: what the first Start would otherwise download, and how long it takes."""
    size, wait = size_text(mods.size), time_text(mods.size)
    bits = ", ".join(part for part in (size, wait) if part)
    mods_part = count_text(len(mods.needed)) + (f" ({bits})" if bits else "")
    if not files_ready:
        return (f"Get ready now: download the ARK server files (about 36 GB) and {mods_part}. Then the first "
                "Start is quick.")
    return f"Get ready now: download {mods_part} for the server. Then the first Start is quick."


class ClientModsModel(QObject):
    """One per window (ctx.client_mods). ``social`` makes the worlds/get call; ``tools`` is Connect's
    folder for Steam's download tool; ``find_game()`` returns ARK SE's folder or None.

    Two kinds of mods: GAME, for playing (ARK's own Mods folder), and SERVER, for a world this PC hosts
    (the Mods folder of Connect's ARK server files). ``server_root()`` returns the server files' folder
    once they're ready, else None."""

    changed = Signal()
    _done = Signal(object, object)   # (callback, result), emitted on a worker thread

    def __init__(self, social, tools, find_game=None, parent=None, *, details=fetch_details, now=time.monotonic,
                 engine=None, server_root=None, server_engine=None):
        super().__init__(parent)
        self.social = social
        self.tools = Path(tools) if tools else None
        self.find_game = find_game or _find_game
        self.fetch = details
        self.now = now
        # The app: the game's mods come through the player's own Steam. A test's own engine keeps Connect's download.
        self.through_steam = engine is None
        self.engine_factory = engine or (lambda tools, root: ClientMods(tools, root, through_steam=True))
        self.server_root = server_root or (lambda: None)
        self.server_factory = server_engine or (lambda root: ServerMods(root))
        self.quick = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-mods")
        self.slow = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-mods-download")
        self._done.connect(lambda callback, result: None if self.closed else callback(result))
        self.closed = False
        self.game = None              # ARK SE's folder, once looked for
        self.looked = False
        self.engine = None
        self.servers = {}             # server files folder -> ServerMods
        self.lists = {}               # world id -> (mod ids, when read)
        self.asked = {}               # world id -> when worlds/get was last sent
        self.fresh_downloads = {}     # world id -> kind: a Download waiting for a fresh worlds/get (0.4.9)
        self.checked_wall = {}        # world id -> wall clock of the last disk check against a fresh list
        self.stamps = {}              # world id -> world_stamp() of the last worlds/get that was read
        self.seen = {}                # world id -> world_stamp() last given to track()
        self.flying = {}              # world id -> (when, stamp) of a worlds/get that has no answer yet
        self.failed = {}              # world id -> (when, failures in a row): the last worlds/get failed
        self.details = {}             # mod id -> ModInfo
        self.details_at = 0.0
        self.states = {}              # world id -> tuple of ModState (GAME)
        self.server_states = {}       # world id -> tuple of ModState (SERVER), for worlds this PC hosts
        self.hosted = set()           # world ids this PC hosts or is likely to host
        self.errors = {}              # (kind, world id) -> last download problem
        self.dismissed = set()        # world ids the player said Later to (this session)
        self.job = None
        self.queue = []               # (world id, mod ids, kind) waiting behind the job
        self.steam = SteamGet(self, self._steam_has)   # opens the missing mods in Steam, one after another
        self.inventory = None         # [(id, size, source)] for Settings, once read
        self.names = {}               # world id -> world name, for "Used by"
        self.also_hosted = set()      # world ids Get ready to host checks the server mods of (0.4.8)
        self.checked_at = float("-inf")   # when the Mods folders were last looked at
        # Mods part D hook: Smart Mod Sync (the host's versions, kept old versions, the world card's states).
        from .mod_sync import SmartSync
        self.sync = SmartSync.attach(self)

    # Reading ----------------------------------------------------------------------------------
    def _run(self, pool, work, callback):
        def run():
            try:
                result = work()
            except Exception:   # never let a worker error vanish
                log.exception("Client mods work failed")
                result = None
            if not self.closed:
                self._done.emit(callback, result)
        pool.submit(run)

    def available(self):
        return self.tools is not None and getattr(self.social, "parity", False) is True

    def track(self, worlds, hosted=None):
        """Keep the mod lists of ``worlds`` ([(world id, name)]) fresh. Cheap to call on every refresh.
        ``hosted`` (world ids) are the worlds this PC hosts: their server mods are checked too."""
        if not self.available():
            return
        if hosted is not None:
            hosted = set(hosted) | self.also_hosted
        if hosted is not None and hosted != self.hosted:
            self.hosted = hosted
            if self.lists:
                self.check()
        now = self.now()
        if self.lists and self.job is None and now - self.checked_at >= RECHECK:
            self.check()
        for item in worlds:
            world_id, name = item[0], item[1]
            if not isinstance(world_id, str):
                continue
            self.names[world_id] = name
            read = self.lists.get(world_id)
            asked = self.asked.get(world_id)
            stamp = item[2] if len(item) > 2 else None
            if stamp is None:
                # A caller without worlds/list's row (Friends' crew worlds card) goes by the stamp last seen:
                # it neither hides a change from the stamped track after it nor brings back the minute read.
                stamp = self.seen.get(world_id)
            self.seen[world_id] = stamp
            sync = self.sync
            if sync is not None and read is not None:
                # What the host runs isn't in the stamp: it rode on the minute worlds/get until build23. Read on
                # its own, it stays under mod_sync.HOST_STALE, so Smart Mod Sync never loses the host's versions.
                at = sync.host_asked.get(world_id)
                if at is None or sync.now() - at >= HOST_REPORT_EVERY:
                    sync.listed(world_id)
            flying = self.flying.get(world_id)
            if flying is not None and now - flying[0] < ANSWER_DEADLINE:
                continue   # an answer is on its way; a change since is caught when it is in
            failed = self.failed.get(world_id)
            if failed is not None:
                # 22 Dec review: the stamp was kept although the read failed, so a changed world stayed old
                # up to 10 minutes. Now only a read that came in keeps a stamp, and a failure is tried again.
                if now - failed[0] >= min(RETRY * 2 ** (failed[1] - 1), STAMPED_REFRESH):
                    self._ask(world_id, now, stamp)
                continue
            known = self.stamps.get(world_id)
            changed = stamp is not None and stamp != known   # also a world read before its stamp was known
            if changed and read is not None:
                log.info("World changed on sharever.app: reading its mods again (code M10)")
            every = STAMPED_REFRESH if stamp is not None else REFRESH   # a stamp tells of a change: no minute poll
            if changed or ((read is None or now - read[1] >= every) and (asked is None or now - asked >= every)):
                self._ask(world_id, now, stamp)

    def _ask(self, world_id, now, stamp):
        """worlds/get for ``world_id``; ``stamp`` is kept only once its answer is read."""
        self.asked[world_id] = now
        self.flying[world_id] = (now, stamp)
        sent = self.social.call("worlds/get", {"worldId": world_id},
                                lambda reply, error, code, w=world_id, s=stamp: self._listed(w, reply, error, s),
                                "read the world’s mods")
        if sent is False and self.flying.get(world_id) == (now, stamp):
            self._listed(world_id, None, "not sent", stamp)   # no link right now: as a failed read

    def forget(self):
        """Refresh: read every tracked world's mods again at the next track(), whatever their age."""
        self.asked.clear()
        self.failed.clear()
        self.lists = {world: (numbers, float("-inf")) for world, (numbers, _) in self.lists.items()}

    def catch_up(self, older_than=CATCH_UP):
        """Back from sleep, from no network or to the window: read the world lists read longer than
        ``older_than`` seconds ago now, not at the next 10-minute read. One worlds/get per such world."""
        if not self.available():
            return 0
        now, asked = self.now(), 0
        for world_id, (_numbers, when) in list(self.lists.items()):
            flying = self.flying.get(world_id)
            if now - when < older_than or (flying is not None and now - flying[0] < ANSWER_DEADLINE):
                continue
            self.failed.pop(world_id, None)
            self._ask(world_id, now, self.seen.get(world_id))
            asked += 1
        if asked:
            log.info("Reading %d world mod lists again after a pause (code M12)", asked)
        return asked

    def count(self, world_id):
        """How many mods sharever.app's worlds/get last listed for the world, or None before it's read."""
        read = self.lists.get(world_id)
        return len(read[0]) if read is not None else None

    def _listed(self, world_id, reply, error, stamp=ASKED):
        sent = self.flying.pop(world_id, None)
        if stamp is ASKED:   # the stamp the read went out with
            stamp = sent[1] if sent is not None else self.seen.get(world_id)
        if error is not None or not isinstance(reply, dict):
            log.info("World mods not read: %s", error)
            failures = (self.failed.get(world_id) or (0, 0))[1] + 1
            self.failed[world_id] = (self.now(), failures)   # asked again after RETRY, not after 10 minutes
            kind = self.fresh_downloads.pop(world_id, None)
            if kind is not None:   # sharever.app didn't answer: download by the list this PC has
                self.download(world_id, kind, fresh_first=False)
            return
        numbers = mod_ids(reply.get("mods") or ())
        listed = len(reply.get("mods") or ())
        log.info("World mods read for %s: %d enabled%s", str(world_id)[:8], len(numbers),
                 f", {listed - len(numbers)} off" if listed > len(numbers) else "")
        self.lists[world_id] = (numbers, self.now())
        self.failed.pop(world_id, None)
        self.stamps[world_id] = stamp   # what worlds/list said when this read was sent: a newer stamp reads again
        # Always look at the Mods folders again: mods arrive outside Connect's own downloads (a Start
        # installs the server's, ARK downloads its own on join), and an old "missing" mustn't offer a download.
        kind = self.fresh_downloads.pop(world_id, None)
        self.check(then=(lambda: self.download(world_id, kind, fresh_first=False)) if kind is not None else None)
        if self.sync is not None:
            self.sync.listed(world_id)   # and what its host runs (worlds/host-mods)
        newer = self.seen.get(world_id)
        if newer is not None and newer != stamp and world_id not in self.flying:
            self._ask(world_id, self.now(), newer)   # the world changed again while this read was on its way

    def is_fresh(self, world_id):
        read = self.lists.get(world_id)
        return read is not None and self.now() - read[1] < FRESH

    def reread(self, world_id, kind=None):
        """Read the world's mods from sharever.app now; with ``kind``, download what it needs once they're in.
        Download and Join never go by a list older than FRESH (0.4.9: a crew PC fetched 1 of 2 mods)."""
        if kind is not None:
            self.fresh_downloads[world_id] = kind
        log.info("Reading the world's mods again before downloading or joining (code M11)")
        self._ask(world_id, self.now(), self.seen.get(world_id))

    def check(self, refresh_details=False, then=None):
        """Look at the Mods folders (and Steam, when the sizes are old) for every tracked world."""
        self.checked_at = self.now()
        lists = {world: numbers for world, (numbers, _) in self.lists.items()}
        hosted = {world: numbers for world, numbers in lists.items() if world in self.hosted}
        wanted = sorted({number for numbers in lists.values() for number in numbers})
        stale = refresh_details or self.now() - self.details_at >= DETAILS_REFRESH or any(
            number not in self.details for number in wanted)
        root = self.server_root()
        sync = self.sync

        def work():
            details = dict(self.details)
            if stale and wanted:
                details.update(self.fetch(wanted))
            engine = self._engine()
            states = {world: tuple(engine.states(numbers, details)) if engine is not None else ()
                      for world, numbers in lists.items()}
            server = self._server(root)
            # Without server files every mod is still to download; Get ready now fetches the files first.
            servers = {world: tuple(server.states(numbers, details)) if server is not None else tuple(
                ModState(number, (details.get(number) or ModInfo(number)).title,
                         (details.get(number) or ModInfo(number)).size, MISSING) for number in numbers
                if number not in BUILT_IN) for world, numbers in hosted.items()}
            scan = sync.scan_work(engine, lists) if sync is not None and engine is not None else None
            return details, states, servers, stale and bool(wanted), scan, (
                self._steam_has() if self.through_steam else None)

        def done(result):
            if result is None:
                return
            details, states, servers, fetched, scan, have = result
            if have is not None:
                self.steam.have = have
            if sync is not None:
                sync.scanned(scan)
            self.details = details
            if fetched:
                self.details_at = self.now()
            self.states.update(states)
            self.server_states = servers
            when = time.time()
            for world in states:
                self.checked_wall[world] = when
            self.changed.emit()
            if then is not None:
                then()

        self._run(self.quick, work, done)

    def waiting_for_ark(self):
        """Whether a world still needs a mod for the player's game."""
        return any(item.state == MISSING for states in self.states.values() for item in states)

    def _steam_has(self):
        """The ids the player is subscribed to in Steam, or None (worker thread)."""
        self._engine()
        return steam_wanted(self.game) if self.game is not None else None

    def _engine(self):
        """ClientMods for ARK's folder (found once), or None when ARK SE isn't on this PC. Worker thread."""
        if not self.looked:
            self.looked = True
            try:
                self.game = self.find_game()
            except Exception:
                log.exception("Couldn't look for ARK")
                self.game = None
            if self.game is not None and self.tools is not None:
                self.engine = self.engine_factory(self.tools, self.game)
        return self.engine

    def _server(self, root):
        if root is None:
            return None
        if root not in self.servers:
            self.servers[root] = self.server_factory(root)
        return self.servers[root]

    def _mods(self, world_id, kind):
        states = (self.states if kind == GAME else self.server_states).get(world_id)
        if not states:
            return None
        if kind == GAME and self.sync is not None:
            states = self.sync.adjust(world_id, states)   # held on the host's version, or a switch back
        if kind == SERVER:   # Mods part E hook: a newer server mod goes in through the world's Mods tab (Apply)
            states = tuple(replace(item, state=READY) if item.state == UPDATE else item for item in states)
        job = self.job if self.job is not None and (self.job.world_id, self.job.kind) == (world_id, kind) else None
        return WorldMods(states, job, self.errors.get((kind, world_id), ""))

    def world(self, world_id):
        """WorldMods for playing a world here, or None while its mods aren't known or it has none."""
        return self._mods(world_id, GAME)

    def server(self, world_id):
        """WorldMods for the server files, for a world this PC hosts; None otherwise."""
        return self._mods(world_id, SERVER) if world_id in self.hosted else None

    def host_too(self, world_id, on=True):
        """Check ``world_id``'s server mods too, though this PC doesn't host it (yet): Get ready to host."""
        (self.also_hosted.add if on else self.also_hosted.discard)(world_id)
        if not on:
            self.hosted.discard(world_id)
            self.server_states.pop(world_id, None)

    def server_versions(self, world_id):
        """{mod id: installed version} of the world's server mods (Connect's receipts), for the ready-ticket."""
        server = self._server(self.server_root())
        numbers = (self.lists.get(world_id) or ((), 0))[0]
        out = {}
        for number in numbers:
            receipt = server.receipt(number) if server is not None and number not in BUILT_IN else None
            if receipt and isinstance(receipt.get("version"), str):
                out[number] = receipt["version"]
        return out

    def server_files_ready(self):
        return self.server_root() is not None

    def should_offer(self, world_id, kind=GAME):
        mods = self._mods(world_id, kind)
        return (mods is not None and bool(mods.needed) and mods.job is None and not mods.error
                and (kind, world_id) not in self.dismissed and not self.queued(world_id, kind))

    def queued(self, world_id, kind=GAME):
        return any((world, what) == (world_id, kind) for world, _, what in self.queue)

    def later(self, world_id, kind=GAME):
        self.dismissed.add((kind, world_id))
        self.changed.emit()

    # Downloading --------------------------------------------------------------------------------
    def download(self, world_id, kind=GAME, fresh_first=True):
        """Download what ``world_id`` still needs (for playing, or for its server). False when there's
        nothing to do."""
        if fresh_first and world_id in self.lists and not self.is_fresh(world_id):
            if world_id in self.fresh_downloads:
                return True
            self.reread(world_id, kind)   # the newest list first; the download follows by itself
            return True
        mods = self._mods(world_id, kind)
        engine = self.engine if kind == GAME else self._server(self.server_root())
        if mods is None or not mods.needed or engine is None:
            return False
        if kind == GAME and self.through_steam:
            return self.steam.start(world_id, [item.id for item in mods.not_in_steam])
        if (self.job is not None and (self.job.world_id, self.job.kind) == (world_id, kind)) or self.queued(
                world_id, kind):
            return True
        self.errors.pop((kind, world_id), None)
        self.dismissed.discard((kind, world_id))
        numbers = tuple(item.id for item in mods.needed)
        if self.job is not None:
            self.queue.append((world_id, numbers, kind))
            self.changed.emit()
            return True
        self._start(world_id, numbers, kind)
        return True

    def _start(self, world_id, numbers, kind=GAME):
        engine = self.engine if kind == GAME else self._server(self.server_root())
        if engine is None:
            return
        sync = self.sync if kind == GAME else None
        steps = sync.switches(world_id) if sync is not None else {}
        sizes = [(self.details.get(number).size if self.details.get(number) else None) for number in numbers
                 if number not in steps]   # a switch to a kept version downloads nothing
        job = Job(world_id, numbers, total=None if any(size is None for size in sizes) else sum(sizes), kind=kind,
                  steps={number: version for number, version in steps.items() if number in numbers},
                  keep=sync.keeping(world_id) if sync is not None else True)
        self.job = job
        if sync is not None:
            sync.started(job)
        self.changed.emit()

        def work():
            problem = None
            for index, number in enumerate(numbers):
                info = self.details.get(number)
                job.next_mod(index, info.title if info else "")
                # The mod may have arrived since the offer: a Start installs a server's mods itself, and ARK
                # downloads a game's mods when it joins (0.4.8: "Download" ran for a mod already here).
                job.checking = True
                self._done.emit(lambda _: self.changed.emit(), None)
                switch = job.steps.get(number)
                try:
                    if switch is not None:
                        here = (engine.receipt(number) or {}).get("version") == switch
                    else:
                        here = engine.states((number,), self.details)[0].state == READY
                except Exception:   # noqa: BLE001 - then Steam's tool checks it
                    here = False
                job.checking = False
                if here:
                    job.complete(0 if switch is not None else info.size if info is not None else 0)
                    continue
                self._done.emit(lambda _: self.changed.emit(), None)
                if switch is not None:   # Mods part D: the host's version is kept here, no download
                    try:
                        engine.restore(number, switch, job.cancel, keep=job.keep)
                    except PrepareCancelled:
                        return "cancelled"
                    except PrepareError as error:
                        problem = str(error)
                        break
                    continue
                start = engine.downloaded_bytes()

                def step(progress_step):
                    if getattr(progress_step, "stage", "") == "Installing" and not job.installing:
                        job.installing = True
                        self._done.emit(lambda _: self.changed.emit(), None)

                def progress():
                    job.advance(max(0, engine.downloaded_bytes() - start), info.size if info is not None else None)
                    self._done.emit(lambda _: self.changed.emit(), None)

                try:
                    engine.install(number, job.cancel, step, progress,
                                   **({} if job.keep else {"keep": False}))
                except PrepareCancelled:
                    return "cancelled"
                except PrepareError as error:
                    problem = str(error)
                    break
                job.complete(info.size if info is not None else 0)
            return problem

        self._run(self.slow, work, lambda problem: self._finished(job, problem))

    def _finished(self, job, problem):
        if self.job is not job:
            return
        self.job = None
        if self.sync is not None:
            problem = self.sync.finished(job, problem)
        if problem == SERVER_RUNNING:
            # The world's Start took over: its own prepare step finishes these mods. Nothing went wrong, so
            # nothing to say, and the Download offer stays for anything still missing later (0.4.8).
            problem = None
        if problem and problem != "cancelled":
            name = self.names.get(job.world_id) or "this world"
            if problem == ARK_OPEN:
                problem = "ARK was opened, so Connect stopped adding mods. Close ARK, then press Get mods ready again."
            elif job.kind == SERVER:
                problem = f"Not all server mods for {name} downloaded. {problem}"
            else:
                problem = f"Not all mods for {name} downloaded. {problem}"
            self.errors[(job.kind, job.world_id)] = problem
        self.inventory = None
        if self.queue:
            world_id, numbers, kind = self.queue.pop(0)
            self._start(world_id, numbers, kind)
        self.check()

    def set_tools(self, tools):
        """Mods part D: Steam's download tool and its cache move to ``tools`` (Choose another folder). False
        while a download runs."""
        if self.job is not None or self.queue:
            return False
        self.tools = Path(tools)
        if self.game is not None:
            self.engine = self.engine_factory(self.tools, self.game)
        self.changed.emit()
        return True

    def cancel(self):
        """Stop the download. Mods already finished stay; the one in progress is left out."""
        self.queue.clear()
        if self.job is not None:
            self.job.cancel.set()
        self.changed.emit()

    # Settings -----------------------------------------------------------------------------------
    def read_inventory(self):
        """Read ARK's Mods folder for Settings (sizes on disk take a moment), then emit changed."""
        known = set(self.details)

        def work():
            engine = self._engine()
            items = engine.installed() if engine is not None else []
            unnamed = [number for number, _, _ in items if number not in known and number not in BUILT_IN]
            return items, (self.fetch(unnamed) if unnamed else {})

        def done(result):
            items, names = result if result is not None else ([], {})
            for number, info in names.items():
                self.details.setdefault(number, info)   # cached: names are asked for once per mod
            self.inventory = items
            self.changed.emit()

        self._run(self.quick, work, done)

    def check_now(self, world_id):
        """Check mods now: the newest list from sharever.app, the Mods folders, Steam's sizes and versions."""
        self.errors.pop((GAME, world_id), None)
        self.errors.pop((SERVER, world_id), None)
        self.details_at = float("-inf")   # Steam is asked again too
        self.reread(world_id)
        self.read_inventory()

    def download_mod(self, world_id, number, kind=GAME):
        """Download again: one mod of the world, whatever its state (a broken or half copy)."""
        engine = self.engine if kind == GAME else self._server(self.server_root())
        if engine is None or number in BUILT_IN:
            return False
        self.errors.pop((kind, world_id), None)
        if kind == GAME and self.through_steam:
            return self.steam.start(world_id, (number,))
        log.info("Download again: one mod of %s (code M12)", str(world_id)[:8])
        if self.job is not None:
            self.queue.append((world_id, (number,), kind))
            self.changed.emit()
            return True
        self._start(world_id, (number,), kind)
        return True

    def download_list(self, key, numbers, name=""):
        """Download all, on a mod list's page (build26): ``numbers`` (the list's mods this PC still needs) go
        through the same job and queue as a world's Get mods ready. ``key`` names the run; it is no world, so
        nothing is asked of sharever.app for it. False when nothing can start."""
        numbers = tuple(number for number in mod_ids(numbers) if number not in BUILT_IN)
        if not numbers or self.engine is None or not isinstance(key, str) or not key:
            return False
        if (self.job is not None and (self.job.world_id, self.job.kind) == (key, GAME)) or self.queued(key):
            return True
        self.errors.pop((GAME, key), None)
        if self.through_steam:
            return self.steam.start(key, numbers)
        if name:
            self.names[key] = name   # "Not all mods for <the list> downloaded."
        log.info("Download all for a mod list: %d mods", len(numbers))
        if self.job is not None:
            self.queue.append((key, numbers, GAME))
            self.changed.emit()
            return True
        self._start(key, numbers, GAME)
        return True

    def cancel_for(self, world_id, kind=GAME):
        """Stop only ``world_id``'s download (or take it out of the queue): another world's carries on. Mods
        already finished stay; the one in progress is left out."""
        self.queue = [entry for entry in self.queue if (entry[0], entry[2]) != (world_id, kind)]
        if self.job is not None and (self.job.world_id, self.job.kind) == (world_id, kind):
            self.job.cancel.set()
        self.changed.emit()

    def leftovers(self, world_id):
        """Mods in ARK's Mods folder that no world you can see uses any more: (id, size, title). Never deleted
        here; Settings → ARK mods can remove them. Empty until the folder was read (read_inventory)."""
        used = {number for numbers, _ in self.lists.values() for number in numbers}
        return [(number, size, self.title(number)) for number, size, source in (self.inventory or ())
                if source != BY_GAME and number not in used and number not in BUILT_IN]

    def used_by(self, number):
        """Names of the worlds you can see that use mod ``number``."""
        return [self.names.get(world) or "A world" for world, (numbers, _) in self.lists.items() if number in numbers]

    def title(self, number):
        info = self.details.get(number)
        return info.title if info is not None and info.title else BUILT_IN.get(number, "")

    def folder(self):
        return self.engine.folder if self.engine is not None else None

    def open_folder(self):
        folder = self.folder()
        if folder is None:
            return False
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def close(self):
        self.closed = True
        self.steam.close()
        if self.job is not None:
            self.job.cancel.set()
        self.quick.shutdown(wait=False, cancel_futures=True)
        self.slow.shutdown(wait=False, cancel_futures=True)


def _find_game():
    """ARK: Survival Evolved's folder on this PC (public branch first), or None."""
    from .game_discovery import ASE_CLIENT, discover

    clients = [item for item in discover().installations if item.kind == "client" and item.app_id == ASE_CLIENT]
    clients.sort(key=lambda item: item.branch != "public")
    return clients[0].root if clients else None
