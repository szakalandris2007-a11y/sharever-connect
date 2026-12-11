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
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices

from .client_mods import (ARK_OPEN, BUILT_IN, BY_GAME, MISSING, READY, SERVER_RUNNING, UPDATE, ClientMods, ModInfo,
                          ModState, ServerMods, fetch_details, mod_ids)
from .estimates import span_text
from .preparation_io import PrepareCancelled, PrepareError

log = logging.getLogger(__name__)

FRESH = 30.0             # Download and Join use a mod list read at most this long ago, else read it first
REFRESH = 60.0           # seconds between asking sharever.app for a world's mods again (0.4.9: was 300;
                         # a change in worlds/list's revision, modsCount or updatedAt asks at once)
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

    def next_mod(self, index, title):
        """Mod ``index`` begins (its bytes count from 0 again)."""
        self.index, self.title, self.done = index, title, 0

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
    def ready(self):
        return bool(self.states) and not self.needed

    def status(self):
        """One short line: "Mods ready ✓", "2 mods missing · 1.2 GB", "Downloading mods… 40%"."""
        if self.job is not None and self.job.checking:
            return f"Checking the mod you already have… mod {self.job.index + 1} of {len(self.job.numbers)}"
        if self.job is not None:
            fraction = self.job.fraction
            parts = ([f"{int(fraction * 100)}%"] if fraction is not None else []) + [
                f"mod {self.job.index + 1} of {len(self.job.numbers)}"]
            speed = speed_text(self.job.speed)
            return "Downloading mods… " + " · ".join(parts + ([speed] if speed else []))
        if self.ready:
            return "Mods ready ✓"
        parts = []
        if self.missing:
            parts.append(f"{count_text(len(self.missing))} missing")
        if self.updates:
            parts.append(f"{count_text(len(self.updates))} to update")
        size = size_text(self.size)
        return " · ".join(parts + ([size] if size else []))

    def offer(self, name):
        """The question for Download now / Later."""
        size, wait = size_text(self.size), time_text(self.size)
        bits = ", ".join(part for part in (size, wait) if part)
        amount = f" ({bits})" if bits else ""
        if self.missing:
            what = f"{count_text(len(self.missing))} you don’t have"
            if self.updates:
                what += f" and {count_text(len(self.updates))} with an update"
        else:
            what = f"{count_text(len(self.updates))} with an update"
        return (f"{name} uses {what}{amount}. Download now? Then ARK doesn’t have to download them when you "
                "join, which can take a long time or fail.")


def server_status(mods):
    """The server line: "Server mods ready ✓", "Server: 2 mods to download · 1.1 GB", or progress."""
    if mods.job is not None:
        return "Getting the server ready… " + mods.status().removeprefix("Downloading mods… ")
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
        self.engine_factory = engine or (lambda tools, root: ClientMods(tools, root))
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
        self.stamps = {}              # world id -> worlds/list's (revision, modsCount, updatedAt) last seen
        self.details = {}             # mod id -> ModInfo
        self.details_at = 0.0
        self.states = {}              # world id -> tuple of ModState (GAME)
        self.server_states = {}       # world id -> tuple of ModState (SERVER), for worlds this PC hosts
        self.hosted = set()           # world ids this PC hosts or is likely to host
        self.errors = {}              # (kind, world id) -> last download problem
        self.dismissed = set()        # world ids the player said Later to (this session)
        self.job = None
        self.queue = []               # (world id, mod ids, kind) waiting behind the job
        self.inventory = None         # [(id, size, source)] for Settings, once read
        self.names = {}               # world id -> world name, for "Used by"
        self.also_hosted = set()      # world ids Get ready to host checks the server mods of (0.4.8)
        self.checked_at = float("-inf")   # when the Mods folders were last looked at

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
            seen, self.stamps[world_id] = self.stamps.get(world_id), stamp
            changed = stamp is not None and seen is not None and stamp != seen
            if changed:
                log.info("World changed on sharever.app: reading its mods again (code M10)")
            if changed or ((read is None or now - read[1] >= REFRESH) and (asked is None or now - asked >= REFRESH)):
                self.asked[world_id] = now
                self.social.call("worlds/get", {"worldId": world_id},
                                 lambda reply, error, code, w=world_id: self._listed(w, reply, error), "read the world’s mods")

    def forget(self):
        """Refresh: read every tracked world's mods again at the next track(), whatever their age."""
        self.asked.clear()
        self.lists = {world: (numbers, float("-inf")) for world, (numbers, _) in self.lists.items()}

    def count(self, world_id):
        """How many mods sharever.app's worlds/get last listed for the world, or None before it's read."""
        read = self.lists.get(world_id)
        return len(read[0]) if read is not None else None

    def _listed(self, world_id, reply, error):
        if error is not None or not isinstance(reply, dict):
            log.info("World mods not read: %s", error)
            kind = self.fresh_downloads.pop(world_id, None)
            if kind is not None:   # sharever.app didn't answer: download by the list this PC has
                self.download(world_id, kind, fresh_first=False)
            return
        numbers = mod_ids(reply.get("mods") or ())
        listed = len(reply.get("mods") or ())
        log.info("World mods read for %s: %d enabled%s", str(world_id)[:8], len(numbers),
                 f", {listed - len(numbers)} off" if listed > len(numbers) else "")
        self.lists[world_id] = (numbers, self.now())
        # Always look at the Mods folders again: mods arrive outside Connect's own downloads (a Start
        # installs the server's, ARK downloads its own on join), and an old "missing" mustn't offer a download.
        kind = self.fresh_downloads.pop(world_id, None)
        self.check(then=(lambda: self.download(world_id, kind, fresh_first=False)) if kind is not None else None)

    def is_fresh(self, world_id):
        read = self.lists.get(world_id)
        return read is not None and self.now() - read[1] < FRESH

    def reread(self, world_id, kind=None):
        """Read the world's mods from sharever.app now; with ``kind``, download what it needs once they're in.
        Download and Join never go by a list older than FRESH (0.4.9: a crew PC fetched 1 of 2 mods)."""
        if kind is not None:
            self.fresh_downloads[world_id] = kind
        self.asked[world_id] = self.now()
        log.info("Reading the world's mods again before downloading or joining (code M11)")
        self.social.call("worlds/get", {"worldId": world_id},
                         lambda reply, error, code, w=world_id: self._listed(w, reply, error), "read the world’s mods")

    def check(self, refresh_details=False, then=None):
        """Look at the Mods folders (and Steam, when the sizes are old) for every tracked world."""
        self.checked_at = self.now()
        lists = {world: numbers for world, (numbers, _) in self.lists.items()}
        hosted = {world: numbers for world, numbers in lists.items() if world in self.hosted}
        wanted = sorted({number for numbers in lists.values() for number in numbers})
        stale = refresh_details or self.now() - self.details_at >= DETAILS_REFRESH or any(
            number not in self.details for number in wanted)
        root = self.server_root()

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
            return details, states, servers, stale and bool(wanted)

        def done(result):
            if result is None:
                return
            details, states, servers, fetched = result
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
        sizes = [(self.details.get(number).size if self.details.get(number) else None) for number in numbers]
        job = Job(world_id, numbers, total=None if any(size is None for size in sizes) else sum(sizes), kind=kind)
        self.job = job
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
                try:
                    here = engine.states((number,), self.details)[0].state == READY
                except Exception:   # noqa: BLE001 - then Steam's tool checks it
                    here = False
                job.checking = False
                if here:
                    job.complete(info.size if info is not None else 0)
                    continue
                self._done.emit(lambda _: self.changed.emit(), None)
                start = engine.downloaded_bytes()

                def progress():
                    job.advance(max(0, engine.downloaded_bytes() - start), info.size if info is not None else None)
                    self._done.emit(lambda _: self.changed.emit(), None)

                try:
                    engine.install(number, job.cancel, lambda step: None, progress)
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
        if problem == SERVER_RUNNING:
            # The world's Start took over: its own prepare step finishes these mods. Nothing went wrong, so
            # nothing to say, and the Download offer stays for anything still missing later (0.4.8).
            problem = None
        if problem and problem != "cancelled":
            name = self.names.get(job.world_id) or "this world"
            if problem == ARK_OPEN:
                problem = "ARK was opened, so Connect stopped adding mods. Close ARK, then press Download now again."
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
        log.info("Download again: one mod of %s (code M12)", str(world_id)[:8])
        if self.job is not None:
            self.queue.append((world_id, (number,), kind))
            self.changed.emit()
            return True
        self._start(world_id, (number,), kind)
        return True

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
