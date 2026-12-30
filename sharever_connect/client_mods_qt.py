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

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices

from .ark_workshop import COPYING, FILES_BUSY, LOOKING, space_words
from .background import read_later
from .client_mods import (ARK_OPEN, BUILT_IN, BY_GAME, BY_STEAM, MISSING, READY, SERVER_RUNNING, UPDATE, ClientMods,
                          ModInfo, ModState, ServerMods, fetch_details, mod_ids, steam_wanted)
from .estimates import span_text
from .mod_copies import find_game as _find_game
from .mod_progress import (CHECK, DONE, DOWNLOAD, ESTIMATING, INSTALL, LOOK, ORDER, RESTART, UNPACK, WORDS, Pace,
                           left_text, of_words)
from .mod_run import Run, RunNotes, still_missing
from .preparation_io import PrepareCancelled, PrepareError
from .server_preparation import Retry
from .steam_get import SteamGet, collection_id
from .workshop_search import known_title, label_titles, remember_titles

log = logging.getLogger(__name__)

FRESH = 30.0             # Download and Join use a mod list read at most this long ago, else read it first
LOOK_AGAIN = 60.0        # seconds before ARK is looked for again while it isn't where Connect last found it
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
QUIET_AFTER = 300.0                       # seconds unpacking or installing may show no progress before the UI says so
JUST = 600.0                              # seconds a server's finished run is still said on its world's card
PULSE = 5000                              # ms between looks at a running job's last sign of life (no disk, no network)
BATCH_MODS, BATCH_BYTES = 8, 2 * 1024**3  # mods and bytes Steam's tool downloads in one session (one sign-in)
UNEXPECTED = "Connect couldn’t finish with the mods. Try again in a moment. (code M89)"
GONE = "“{name}” isn’t there any more, so there is nothing left to continue."
# Why Steam's tool or the install is being started again (server_preparation.Retry.kind)
_WHY = {"network": "Steam’s connection dropped", "steam": "Steam didn’t answer", "stalled": "Steam stood still",
        "busy": "another program was using the files"}
_STAGES = {"Downloading": DOWNLOAD, "Checking for updates": DOWNLOAD, "Checking files": CHECK, "Unpacking": UNPACK,
           COPYING: UNPACK, "Installing": INSTALL, LOOKING: LOOK}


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
    """A run of mods under way. ``phase`` is what happens to the current mod: Downloading, Checking files, Unpacking,
    Installing, Ready, and it only ever moves forward; news from an earlier phase that arrives late is ignored. Only a
    real new try (retry()) says so and may go through the phases again."""

    world_id: str
    numbers: tuple
    index: int = 0              # the mod being downloaded, from 0
    title: str = ""
    done: int = 0               # bytes of this mod so far (of its whole batch, while one is here)
    total: int | None = None    # bytes of all mods in the job
    finished: int = 0           # bytes of the mods already installed
    kind: str = "game"          # GAME or SERVER
    cancel: threading.Event = field(default_factory=threading.Event)
    samples: deque = field(default_factory=deque)   # (clock time, bytes of the whole job) for the speed
    shown: float = 0.0          # the highest fraction shown so far: progress never goes back
    checking: bool = False      # looking at a mod already on this PC (nothing to download yet)
    steps: dict = field(default_factory=dict)   # mod id -> kept version to switch to, no download (mod_sync)
    keep: bool = True           # the versions this job replaces go to the old-version store (mod_store)
    phase: str = DOWNLOAD       # mod_progress: LOOK, DOWNLOAD, CHECK, UNPACK, INSTALL, DONE, or RESTART
    reached: int = ORDER[LOOK]  # how far the current mod has come (ORDER): never back
    step_done: int | None = None    # bytes checked, unpacked or installed so far
    step_total: int | None = None
    attempt: int = 0            # RESTART: this is try ``attempt`` of at most ``tries``, because of ``why``
    tries: int = 0
    why: str = ""
    size: int | None = None     # download size of the current mod (of the whole batch while one downloads)
    sizes: dict = field(default_factory=dict)   # mod id -> download size, where Steam said
    got: dict = field(default_factory=dict)     # mod id -> bytes of its download that are here, where measured
    beat: float = field(default_factory=time.monotonic)   # the last sign of progress, on the monotonic clock
    quiet_shown: int = 0        # the minutes without progress the UI last showed
    batch: tuple = ()           # the mods Steam's tool downloads (or downloaded) in one session, in order
    fetched: frozenset = frozenset()   # those of ``batch`` that are down and wait to be installed
    copied: frozenset = frozenset()    # mods that are copied from the player's own Steam: nothing to download
    pace: Pace = field(default_factory=Pace)    # what the time left is worked out from
    based: bool = False         # the current download was measured once: what grows from here is this run's work
    stopped: bool = False       # the player pressed Pause or Cancel
    paused: bool = False        # it was Pause: what is left stays on offer (ClientModsModel.interrupted)
    ended: bool = False         # every mod was gone through
    present: int = 0            # of them: here already when their turn came
    short: object = None        # mod_room.Short: a drive hasn't room for the run, so it didn't start
    note: object = None         # its mod_run.Run
    waiting: str = ""           # "Waiting for the check of the server files to finish…", while another step runs

    @property
    def number(self):
        """The current mod's id."""
        return self.numbers[self.index] if self.index < len(self.numbers) else None

    @property
    def installing(self):
        """Steam is done with the current mod; Connect works on it."""
        return self.phase in (CHECK, UNPACK, INSTALL)

    def next_mod(self, index, title, size=None):
        """Mod ``index`` begins. Its bytes count from 0 again, unless it came down with a batch: then the bytes of
        the batch's mods that aren't installed yet stay counted."""
        self.index, self.title = index, title
        if self.number not in self.fetched:
            self.done, self.batch, self.fetched, self.based = 0, (), frozenset(), False
        self.size = size
        if size and self.number is not None:
            self.sizes[self.number] = size
        # A fetched mod is down already: what comes first is a look at the files.
        self.phase = CHECK if self.number in self.fetched else DOWNLOAD
        self.reached = ORDER[CHECK] if self.number in self.fetched else ORDER[LOOK]
        self.step_done = self.step_total = None
        self.beat = time.monotonic()

    def set_phase(self, phase, done=None, total=None, now=None):
        """The current mod is in ``phase`` now, ``done`` of ``total`` bytes along. False (and nothing changes) for
        news of a phase that is over already. Any other call is a sign of life (``beat``)."""
        if phase == LOOK and self.reached >= ORDER[CHECK]:
            phase = CHECK   # the copy here is looked at after the download: the mod came down with a batch
        if ORDER[phase] < self.reached or (self.phase == RESTART and phase in (LOOK, DOWNLOAD)):
            return False    # late, or a new try that has done nothing yet ("Trying again" stays until it has)
        now = time.monotonic() if now is None else now
        before = self.step_done or 0 if phase == self.phase else 0
        if phase == self.phase and total == self.step_total and done is not None:
            done = max(before, done)
        if phase == self.phase and done is None:
            done, total = self.step_done, self.step_total
        self.phase, self.reached = phase, ORDER[phase]
        self.step_done, self.step_total = done, total
        self.beat = time.monotonic()
        size = self.sizes.get(self.number)
        if phase in (UNPACK, INSTALL):
            if done and total and size:
                self.pace.moved(phase, size * max(0, done - before) / total, now)
            else:
                self.pace.mark(phase, now)
            self.estimate(now)
        return True

    def retry(self, attempt, tries, why=""):
        """Steam's tool or the install is really being started again: try ``attempt`` of ``tries``. The phases may
        start over, and the bytes are measured anew."""
        self.beat = time.monotonic()
        if self.phase == RESTART and self.attempt == attempt:
            return False
        self.phase, self.reached = RESTART, ORDER[LOOK]
        self.step_done = self.step_total = None
        self.attempt, self.tries, self.why = attempt, tries, why
        self.based = False
        self.samples.clear()
        self.pace.mark(None, None)   # the wait isn't work
        return True

    def hear(self, update):
        """What the engine says it is doing (server_preparation.Progress). True when the words changed."""
        stage = getattr(update, "stage", "")
        before = (self.phase, self.words(), self.waiting)
        self.waiting = stage if stage.startswith("Waiting for ") else ""
        if isinstance(update, Retry):
            self.retry(update.attempt, update.tries, _WHY.get(update.kind, ""))
        elif stage in _STAGES:
            phase, total = _STAGES[stage], getattr(update, "total", None)
            if stage == COPYING:
                self.copied |= {self.number}
            elif stage == "Downloading" and self.number in self.copied:
                self.copied -= {self.number}   # not whole in Steam's folder after all: Steam's tool gets it
                self.reached = ORDER[LOOK]
            if phase == CHECK and not total and self.size and self.done < 0.99 * self.size:
                return False   # Steam's tool looks at what an earlier try left: the download is still to come
            self.set_phase(phase, getattr(update, "done", None), total)
        return (self.phase, self.words(), self.waiting) != before

    def advance(self, done, limit=None, now=None):
        """``done`` bytes of this mod's (or batch's) download are here. Steam's folder shrinks for a moment when it
        unpacks or moves files, so a smaller number never takes progress back. True when the number grew."""
        if limit:
            done = min(done, limit)
        now = time.monotonic() if now is None else now
        first, self.based = not self.based, True
        grew = done > self.done
        if first:   # what was here before (an earlier try) is no work of this one
            self.pace.mark(DOWNLOAD, now)
        elif grew:
            self.pace.moved(DOWNLOAD, done - self.done, now)
        if self.phase == RESTART:
            if first:
                self.done, self.shown = done, 0.0   # what is really here, also when it is less than before
                grew = False
            elif grew:
                self.phase, self.reached = DOWNLOAD, ORDER[DOWNLOAD]   # it gets on again
        self.done = max(self.done, done)
        if grew:
            self.beat = time.monotonic()
        self.samples.append((now, self.finished + self.done))
        while len(self.samples) > 2 and now - self.samples[0][0] > SPEED_WINDOW:
            self.samples.popleft()
        self.estimate(now)
        return grew

    def result(self):
        """What a finished run did: "14 copied from your Steam, 2 downloaded"."""
        copied = len(self.copied)
        rest = len(self.numbers) - copied - self.present
        return ", ".join(part for part in (f"{copied} copied from your Steam" if copied else "",
                                           f"{rest} downloaded" if rest else "") if part)

    def complete(self, size):
        """The current mod is in place: its whole size counts as done."""
        self.finished += size or 0
        if self.number in self.fetched:   # the rest of its batch is down already and still counts
            self.fetched = self.fetched - {self.number}
            self.done = max(0, self.done - (size or 0)) if self.fetched else 0
        else:
            self.done = 0
        self.phase, self.reached = DONE, ORDER[DONE]
        self.step_done = self.step_total = None

    def estimate(self, now):
        """Work the time left out again. Only when every mod's size is known: nothing is made up."""
        if not self.total:
            return
        copied = sum(self.sizes.get(number, 0) for number in self.numbers[self.index:] if number in self.copied
                     and not (number == self.number and self.phase == DONE))
        left = {DOWNLOAD: max(0, self.total - self.finished - self.done - copied), UNPACK: 0.0, INSTALL: 0.0}
        for position, number in enumerate(self.numbers[self.index:]):
            size = self.sizes.get(number, 0) if number not in self.steps else 0
            part = {UNPACK: size, INSTALL: size}
            if position == 0:
                share = 1 - (self.step_done or 0) / self.step_total if self.step_total else 1
                if self.phase == UNPACK:
                    part[UNPACK] = size * share
                elif self.phase == INSTALL:
                    part = {UNPACK: 0, INSTALL: size * share}
                elif self.phase == DONE:
                    part = {}
            for phase, amount in part.items():
                left[phase] += amount
        self.pace.update(left, now)

    # Words ------------------------------------------------------------------------------------------------
    def percent(self, size=None):
        """The current step's percentage where it is measured, else None. ``size``: the mod's download size as the
        caller knows it, for a job that wasn't told."""
        if self.phase in (LOOK, CHECK, UNPACK, INSTALL):
            if self.step_total and self.step_done is not None:
                return min(100, int(self.step_done * 100 / self.step_total))
            return None
        if self.phase == DOWNLOAD:
            if self.batch:
                size, here = self.sizes.get(self.number) or size, self.got.get(self.number, 0)
            else:
                size, here = self.size or size, self.done
            if size and here:
                return min(99, round(here * 100 / size))
        return None

    def phase_words(self):
        """ "Downloading", "Unpacking", "Trying again (2 of 3)"."""
        if self.phase == RESTART:
            return f"Trying again ({self.attempt} of {self.tries})"
        if self.phase == UNPACK and self.number in self.copied:
            return COPYING
        return WORDS[self.phase]

    def words(self, size=None):
        """What happens to the current mod, for its row: "Downloading 40%", "Unpacking 40%", "Checking files"."""
        if self.phase == DOWNLOAD and self.batch and self.whole(self.number):
            return "Downloaded"   # the batch's other mods are still on their way
        part = self.percent(size)
        return self.phase_words() + (f" {part}%" if part is not None else "")

    def whole(self, number):
        """All bytes of ``number``'s download are here."""
        return number in self.fetched or bool(self.sizes.get(number)) \
            and self.got.get(number, 0) >= self.sizes[number]

    def row_words(self, number, size=None):
        """The same for any mod of the job: "Ready", "Downloaded" (it waits for its turn), "Waiting"."""
        if number not in self.numbers:
            return ""
        position = self.numbers.index(number)
        if position < self.index:
            return WORDS[DONE]
        if position == self.index:
            return "Checking" if self.checking else self.words(size)
        if number in self.batch:   # Steam's tool downloads these in one go with the current mod
            if self.whole(number):
                return "Downloaded"
            here = self.got.get(number, 0)
            if here and self.sizes.get(number):
                return f"Downloading {min(99, round(here * 100 / self.sizes[number]))}%"
        return "Waiting"

    def line(self, place="", amount="", now=None):
        """The whole job in one line: "Unpacking · 3 of 16 · 4.1 of 6.7 GB · about 6 min left". ``place`` and
        ``amount``: the same two of a longer run this job is the rest of (a list's Resume)."""
        if self.waiting:
            return self.waiting
        parts = ["Checking" if self.checking else self.phase_words(),
                 place or f"{self.index + 1} of {len(self.numbers)}"]
        if self.total:
            parts.append(amount or of_words(self.finished + self.done, self.total))
        if self.phase == RESTART:
            parts.append(self.why)
        elif not self.checking:
            parts.append(speed_text(self.speed))
            if self.total:   # without every mod's size there is nothing to work the time left out from
                parts.append(left_text(self.time_left) or ESTIMATING)
        parts.append(self.quiet_words(now))
        return " · ".join(part for part in parts if part)

    def quiet(self, now=None):
        """Seconds unpacking or installing has shown no progress, 0 while it isn't that long (QUIET_AFTER). A
        download that stops is closed and started again by itself (ark_workshop.STALL_AFTER); these steps run in
        Connect itself and can only wait for Windows, so the UI says so."""
        if self.phase not in (UNPACK, INSTALL):
            return 0.0
        spent = (time.monotonic() if now is None else now) - self.beat
        return spent if spent >= QUIET_AFTER else 0.0

    def quiet_words(self, now=None):
        spent = self.quiet(now)
        if not spent:
            return ""
        return (f"No progress for {int(spent // 60)} min. An antivirus may be using the files. It goes on by itself; "
                "Cancel keeps the download.")

    @property
    def speed(self):
        """Bytes per second over the last few seconds, or None before there's enough to tell. Only while Steam
        downloads: once the bytes are in there is no speed to show."""
        if self.phase != DOWNLOAD or len(self.samples) < 2:
            return None
        (first, start), (last, end) = self.samples[0], self.samples[-1]
        return (end - start) / (last - first) if last - first >= 2 and end >= start else None

    @property
    def time_left(self):
        """Seconds until every mod of the job is in place, or None until that is measured (mod_progress.Pace)."""
        return self.pace.shown if self.total else None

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
    def copies(self):
        """The server's: the needed mods that are copied from the player's own Steam on this PC."""
        return tuple(item for item in self.needed if item.source == BY_STEAM)

    @property
    def not_in_steam(self):
        """Through Steam: the needed mods the player's Steam isn't subscribed to."""
        return tuple(item for item in self.needed if item.source != BY_STEAM)

    @property
    def ready(self):
        return bool(self.states) and not self.needed

    def status(self):
        """One short line: "Mods ready to play ✓", "2 mods missing · 1.2 GB", or the job's own line."""
        if self.job is not None and self.job.checking:
            return f"Checking the mod you already have… mod {self.job.index + 1} of {len(self.job.numbers)}"
        if self.job is not None:
            return self.job.line()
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
        words, going = mods.status(), "Downloading · "
        if mods.job.checking or words.startswith(going):
            return "Downloading the server’s own copy… " + words.removeprefix(going)
        return "The server’s own copy: " + words   # "Unpacking · 3 of 16 · …"
    if mods.ready:
        return "Server mods ready ✓"
    copied, rest = mods.copies, WorldMods(tuple(item for item in mods.needed if item.source != BY_STEAM))
    size = size_text(rest.size)
    parts = [f"{count_text(len(rest.needed))} to download" + (f" · {size}" if size else "")] if rest.needed else []
    if copied:
        parts.append(f"{len(copied) if parts else count_text(len(copied))} to copy from your Steam")
    return "Server: " + ", ".join(parts)


def server_offer(mods, files_ready=True):
    """Get ready now: what the first Start would otherwise download, and how long it takes."""
    copied, rest = mods.copies, WorldMods(tuple(item for item in mods.needed if item.source != BY_STEAM))
    size, wait = size_text(rest.size), time_text(rest.size)
    bits = ", ".join(part for part in (size, wait) if part)
    mods_part = count_text(len(rest.needed)) + (f" ({bits})" if bits else "")
    if copied:   # only once the server files are here
        what = f"copy {count_text(len(copied))} from your Steam" + (f" and download {mods_part}" if rest.needed else "")
        return f"Get ready now: {what} for the server. Then the first Start is quick."
    if not files_ready:
        return (f"Get ready now: download the ARK server files (about 36 GB) and {mods_part}. Then the first "
                "Start is quick.")
    return f"Get ready now: download {mods_part} for the server. Then the first Start is quick."


def plain_id(world_id):
    return str(world_id or "").replace("-", "").lower()


def merged(held, run):
    """The paused run ``held`` and a newer one of the same world, as one."""
    return replace(run, mods=tuple(dict.fromkeys((*held.mods, *run.mods))), versions={**held.versions, **run.versions},
                   done=tuple(number for number in held.done if number not in run.mods), paused=held.paused)


class JobWatch(QTimer):
    """While a mod job runs (and only then: the model itself has no timer and rests when nothing downloads), looks
    now and then whether unpacking or installing stands still, which no signal would tell."""

    def __init__(self, model):
        super().__init__(model)
        self.setInterval(PULSE)
        self.timeout.connect(model._pulse)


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
        self.looked_at = 0.0          # when (self.now) it was last looked for
        self.engine = None
        self.servers = {}             # server files folder -> ServerMods
        self.lists = {}               # world id -> (mod ids, when read)
        self.collections = {}         # world id -> the Steam collection with its mods, when sharever.app names one
        self.asked = {}               # world id -> when worlds/get was last sent
        self.fresh_downloads = {}     # world id -> kind: a Download waiting for a fresh worlds/get (0.4.9)
        self.after_list = {}          # world id -> Continue waiting for a fresh worlds/get
        self.checked_wall = {}        # world id -> wall clock of the last disk check against a fresh list
        self.stamps = {}              # world id -> world_stamp() of the last worlds/get that was read
        self.seen = {}                # world id -> world_stamp() last given to track()
        self.start_of = None          # the world started last on this PC: its start gets its server mods itself
        self.flying = {}              # world id -> (when, stamp) of a worlds/get that has no answer yet
        self.failed = {}              # world id -> (when, failures in a row): the last worlds/get failed
        self.details = {}             # mod id -> ModInfo
        self.details_at = 0.0
        self.states = {}              # world id -> tuple of ModState (GAME)
        self.server_states = {}       # world id -> tuple of ModState (SERVER), for worlds this PC hosts
        self.hosted = set()           # world ids this PC hosts or is likely to host
        self.errors = {}              # (kind, world id) -> last download problem
        self.finished = {}            # (kind, world id) -> (when, words): a run that ended well a moment ago
        self.unsaid = False           # a run ended, and no look at the Mods folders has come back since
        self.dismissed = set()        # world ids the player said Later to (this session)
        self.job = None
        self.queue = []               # (world id, mod ids, kind) waiting behind the job
        self.steam = SteamGet(self, self._steam_has)   # opens the missing mods in Steam, one after another
        self.inventory = None         # [(id, size, source)] for Settings, once read
        self.names = {}               # world id -> world name, for "Used by"
        self.also_hosted = set()      # world ids Get ready to host checks the server mods of (0.4.8)
        self.fresh_lists = {}            # world id -> [call when its next worlds/get is answered] (look_for_join)
        self.settling = False             # _settle is reading mod files
        self.stopping = threading.Event() # set when Connect closes: stops that reading
        self.checked_at = float("-inf")   # when the Mods folders were last looked at
        self.disk = {}                # mod id -> {version: bytes on disk}, as measured (client_mods.disk_sizes)
        self.leftover = None          # bytes Steam's cache keeps of unfinished downloads, once read (Settings)
        self.clearing = False         # Settings: Clear is deleting them
        # The runs that were under way when Connect closed (mod_run), and what the card about them says.
        self.notes = None             # mod_run.RunNotes, once look_for_interrupted() turned them on
        self.interrupted = ()         # ((Run, ids still missing), …), the newest first
        self.continuing = False       # Continue was pressed: looking at what is still missing
        self.interrupted_note = ""    # why Continue couldn't
        # While a job runs: a look at its last sign of life every few seconds, so a step that stands still is
        # said, not shown as a frozen bar. It reads two numbers of the job: no disk, no network.
        self.pulse = JobWatch(self)   # ticks only while a job runs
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
                                lambda reply, error, code, w=world_id, s=stamp: self._listed(w, reply, error, s, code),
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
        gone = getattr(self.social, "gone_world", None)
        for world_id, (_numbers, when) in list(self.lists.items()):
            if callable(gone) and gone(world_id) is True:
                continue   # deleted, or left: each look at the window asked again, until the site said slow down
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

    def drop_worlds(self, world_ids):
        """These worlds are gone for this account (deleted, or left): nothing asks sharever.app about them any more.
        A download that runs goes on; mods on the disk stay."""
        gone = {world_id for world_id in world_ids if world_id in self.lists or world_id in self.names
                or world_id in self.failed or world_id in self.fresh_downloads}
        for world_id in gone:
            for kept in (self.lists, self.collections, self.asked, self.fresh_downloads, self.checked_wall, self.stamps,
                         self.seen, self.failed, self.states, self.server_states):
                kept.pop(world_id, None)
            self.also_hosted.discard(world_id)
            for call in self.fresh_lists.pop(world_id, ()):   # Join doesn't wait for a world that is gone
                call()
            waiting = self.after_list.pop(world_id, None)
            if waiting is not None:
                waiting()   # no list comes any more: Continue finds out that the world is gone
        if gone:
            self.hosted = self.hosted - gone
            self.changed.emit()

    def _listed(self, world_id, reply, error, stamp=ASKED, code=None):
        self._take_list(world_id, reply, error, stamp, code)
        for call in self.fresh_lists.pop(world_id, ()):   # Join waits for this answer (look_for_join)
            call()
        waiting = self.after_list.pop(world_id, None)
        if waiting is not None:
            waiting()

    def _take_list(self, world_id, reply, error, stamp, code):
        sent = self.flying.pop(world_id, None)
        if stamp is ASKED:   # the stamp the read went out with
            stamp = sent[1] if sent is not None else self.seen.get(world_id)
        if error is None and isinstance(reply, dict) and not isinstance(reply.get("mods"), list):
            error = "no mods in the answer"   # never taken as "this world has no mods"
        if error is not None or not isinstance(reply, dict):
            log.info("World mods not read: %s", error)
            failures = (self.failed.get(world_id) or (0, 0))[1] + 1
            self.failed[world_id] = (self.now(), failures)   # asked again after RETRY, not after 10 minutes
            if code == "not_found":   # deleted, or left: catch_up never asks for it again, only a world still listed is
                self.lists.pop(world_id, None)
            kind = self.fresh_downloads.pop(world_id, None)
            if kind is not None:   # sharever.app didn't answer: download by the list this PC has
                self.download(world_id, kind, fresh_first=False)
            return
        numbers = mod_ids(reply.get("mods") or ())
        listed = len(reply.get("mods") or ())
        log.info("World mods read for %s: %d enabled%s", str(world_id)[:8], len(numbers),
                 f", {listed - len(numbers)} off" if listed > len(numbers) else "")
        label_titles(reply.get("mods"))
        self.lists[world_id] = (numbers, self.now())
        self.collections[world_id] = collection_id(reply.get("collectionId"))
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

    def knows_for_join(self, world_id):
        """Whether what this PC knows is from this moment (look_for_join): the world's mods and its host's report."""
        return self.is_fresh(world_id) and self.sync is not None and self.sync.host_is_fresh(world_id)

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
        hosts_too = {world: self.sync.extras(world) for world in lists} if self.sync is not None else {}
        hosted = {world: numbers for world, numbers in lists.items() if world in self.hosted}
        # For playing, what the running server has loaded counts too, also when the list has moved on.
        lists = {world: tuple(numbers) + tuple(hosts_too.get(world, ())) for world, numbers in lists.items()}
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
            return details, states, servers, stale and bool(wanted), scan, {
                **_disk_sizes(engine, wanted), **_disk_sizes(server, wanted if hosted else ())}, (
                self._steam_has() if self.through_steam else None)

        def done(result):
            ended, self.unsaid = self.unsaid, False
            if result is None:
                if ended:   # the look failed: that the download is over shows all the same
                    self.changed.emit()
                return
            details, states, servers, fetched, scan, disk, have = result
            self.disk.update(disk)
            if have is not None:
                self.steam.have = have
            if sync is not None:
                sync.scanned(scan)
            self.details = details
            remember_titles({number: info.title for number, info in details.items()})
            if fetched:
                self.details_at = self.now()
            self.states.update(states)
            self.server_states = servers
            for run, _rest in self.interrupted:   # a world's own start put them in, or its list has none of them now
                known = servers.get(run.key) if run.kind == SERVER and not self.under_way(run.key, SERVER) else None
                if known is not None and not any(item.state in (MISSING, UPDATE) for item in known):
                    self._drop_offer(run.key, run.kind)
                    self._forget(run)
            when = time.time()
            for world in states:
                self.checked_wall[world] = when
            self.changed.emit()
            self._settle(lists)
            if then is not None:
                then()

        self._run(self.quick, work, done)

    def _settle(self, lists):
        """Read the few mod files that their names and times can't vouch for, on the slow worker, and look again when
        that said something new (ark_copy). One round at a time, and never in the way of a download."""
        engine = self.engine
        settle = getattr(engine, "settle", None)
        if not self.through_steam or not callable(settle) or self.settling or self.job is not None:
            return
        numbers = tuple(dict.fromkeys(number for numbers in lists.values() for number in numbers))
        self.settling = True

        def done(read):
            self.settling = False
            if read:
                self.check()

        self._run(self.slow, lambda: settle(numbers, self.stopping), done)

    def look_for_join(self, world_id, done):
        """Join was pressed: read the world's mods, what its host runs and Steam's newest versions now, look at this
        PC again, then call ``done()``. False when nothing can be asked."""
        if not self.available() or self.engine is None:
            return False
        waiting = {"list"}

        def came(what):
            waiting.discard(what)
            if not waiting:
                waiting.add("sent")   # once
                self.check(refresh_details=True, then=done)

        if self.sync is not None and self.sync.ask_host(world_id, lambda: came("host")):
            waiting.add("host")
        self.fresh_lists.setdefault(world_id, []).append(lambda: came("list"))
        self.reread(world_id)
        return True

    def repair(self, world_id, numbers):
        """The player's own press: take away ARK's broken copies of ``numbers``, so ARK installs them again."""
        engine = self.engine
        if engine is None or not callable(getattr(engine, "repair", None)):
            return False
        self.errors.pop((GAME, world_id), None)

        def work():
            try:
                for number in numbers:
                    engine.repair(number)
            except PrepareError as error:
                return str(error)
            return ""

        def done(problem):
            self.steam.problem = "Connect couldn’t remove the damaged copy. Try again." if problem is None else problem
            log.info("Removed %d damaged mod copies (code M73)%s", len(numbers), ": failed" if problem != "" else "")
            self.check()
            self.steam.follow()

        self._run(self.quick, work, done)
        return True

    def waiting_for_ark(self):
        """Whether a world still needs a mod for the player's game."""
        return any(item.state == MISSING for states in self.states.values() for item in states)

    def _steam_has(self):
        """The ids the player is subscribed to in Steam, or None (worker thread)."""
        self._engine()
        return steam_wanted(self.game) if self.game is not None else None

    def _game_there(self):
        try:
            return self.game is not None and (Path(self.game) / "ShooterGame").is_dir()
        except OSError:
            return False

    def _engine(self):
        """ClientMods for ARK's folder, or None when ARK SE isn't on this PC. Worker thread.

        Found once while it is there. While it isn't (ARK was installed after Connect started, moved to another Steam
        library, or its drive came later), it is looked for again every LOOK_AGAIN seconds: Connect stays open for
        days, and until 0.5.7 the Mods page kept saying that ARK isn't on this PC, or kept looking in the folder ARK
        had left, until Connect was started again."""
        if (self.looked and self.job is None and not self.queue and self.now() - self.looked_at >= LOOK_AGAIN
                and not self._game_there()):
            self.looked = False
        if not self.looked:
            self.looked, self.looked_at = True, self.now()
            before = self.game
            try:
                self.game = self.find_game()
            except Exception:
                log.exception("Couldn't look for ARK")
                self.game = None
            if self.game is None:
                self.engine = None
            elif self.game == before and self.engine is not None:
                pass   # where it was: the same engine goes on
            elif self.tools is not None:
                engine = self.engine_factory(self.tools, self.game)
                wake = getattr(engine, "wake", None)
                if callable(wake):
                    wake()   # Connect was closed in the middle of an install: undone before anything looks here
                self.engine = engine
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

    def just_finished(self, world_id, kind=GAME):
        """How the last run for the world ended, "14 copied from your Steam, 2 downloaded", for JUST seconds after it,
        else ""."""
        when, words = self.finished.get((kind, world_id), (float("-inf"), ""))
        return words if self.now() - when < JUST else ""

    def queued(self, world_id, kind=GAME):
        return any((world, what) == (world_id, kind) for world, _, what in self.queue)

    def under_way(self, world_id, kind=GAME):
        """Whether its download runs or waits its turn; one that is being stopped or paused doesn't."""
        job = self.job
        return self.queued(world_id, kind) or (job is not None and not job.stopped
                                               and (job.world_id, job.kind) == (world_id, kind))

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
            numbers, collection = [item.id for item in mods.not_in_steam], self.collections.get(world_id)
            return self.steam.start(world_id, numbers, collection) if collection else self.steam.start(world_id, numbers)
        if self.under_way(world_id, kind):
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
        infos = {number: self.details.get(number) for number in numbers}
        sizes = {number: info.size for number, info in infos.items() if info is not None and info.size
                 and number not in steps}   # a switch to a kept version downloads nothing
        known = all(number in sizes for number in numbers if number not in steps)
        job = Job(world_id, numbers, total=sum(sizes.values()) if known else None, kind=kind, sizes=sizes,
                  steps={number: version for number, version in steps.items() if number in numbers},
                  keep=sync.keeping(world_id) if sync is not None else True)
        self.job = job
        self.start_of = None
        self.finished.pop((kind, world_id), None)
        # A paused run whose mods are all in this one goes on; else (Download again of one mod) it stays on offer.
        held = self.offer_of(world_id, kind)
        if held is not None and set(held[1]) <= set(numbers):
            self._drop_offer(world_id, kind)
        self.interrupted_note = ""
        if sync is not None:
            sync.started(job)
        self.pulse.start()
        self.changed.emit()
        note = Run(world_id, kind, self.names.get(world_id) or "", tuple(numbers),
                   {number: info.version for number, info in infos.items() if info is not None and info.version},
                   keep=job.keep)
        job.note = note

        def tell():
            self._done.emit(lambda _: self.changed.emit(), None)

        def is_in(number):
            if self.notes is not None:
                self.notes.finished(world_id, kind, number)

        def step(update):
            if job.hear(update):
                tell()

        def measure(mods, limit):
            """The progress callback for the download of ``mods``: how much of it is here, also from an earlier
            try. Without downloaded_of (another engine) the growth of the whole download folder says it."""
            count = getattr(engine, "downloaded_of", None)
            start = engine.downloaded_bytes() if not callable(count) else 0
            versions = {number: infos[number].version if infos[number] is not None else None for number in mods}

            def progress():
                if callable(count):
                    here = count(versions)
                    for number, size in here.items():
                        job.got[number] = max(job.got.get(number, 0), size)
                    done = sum(min(size, job.sizes.get(number) or size) for number, size in here.items())
                else:
                    done = max(0, engine.downloaded_bytes() - start)
                    if len(mods) == 1:
                        job.got[mods[0]] = done
                grew = job.advance(done, limit)
                if job.phase == DOWNLOAD and limit and job.done >= limit:
                    # Every byte is here and Steam's tool still runs: it checks the files and moves them.
                    job.set_phase(CHECK)
                tell()
                return grew
            return progress

        def batch(index):
            """The mods from ``index`` on that Steam's tool can download in one session: the next ones that need a
            download, whose sizes are known, up to BATCH_MODS and BATCH_BYTES."""
            chosen, size = [], 0
            for number in numbers[index:]:
                info = infos[number]
                if number in job.steps or info is None or not info.size:
                    break
                if chosen:
                    if len(chosen) >= BATCH_MODS or size + info.size > BATCH_BYTES or number in job.copied:
                        break
                    if is_here(number):
                        break
                chosen.append(number)
                size += info.size
            return tuple(chosen), size

        def is_here(number):
            try:
                if number in job.steps:
                    return (engine.receipt(number) or {}).get("version") == job.steps[number]
                return engine.states((number,), self.details)[0].state == READY
            except Exception:   # noqa: BLE001 - then Steam's tool checks it
                return False

        def shortage():
            """Before anything downloads: room for the run's fullest moment (client_mods.ClientMods.shortage)."""
            look = getattr(engine, "shortage", None)
            if not callable(look):
                return None
            groups, index = [], 0
            while index < len(numbers):
                if numbers[index] in job.steps or is_here(numbers[index]):
                    index += 1
                    continue
                chosen = batch(index)[0] or (numbers[index],)
                groups.append(chosen)
                index += len(chosen)
            return look(groups, self.details, job.keep)

        def work():
            """The job thread. Whatever goes wrong comes back as words to show: a run that ended on an error must
            never look like one that finished (build26 took an unexpected Windows error for a normal end)."""
            if self.notes is not None:
                held = self.offer_of(world_id, kind)
                self.notes.begin(note if held is None else merged(held[0], note))
            try:
                return run()
            except PrepareCancelled:
                return "cancelled"
            except PrepareError as error:
                return str(error)
            except OSError:
                log.exception("A mod download stopped on a Windows error (code M50)")
                return FILES_BUSY
            except Exception:
                log.exception("A mod download stopped unexpectedly (code M89)")
                return UNEXPECTED
            finally:
                release = getattr(engine, "release", None)
                if callable(release):
                    release()
                if self.notes is not None and (job.stopped or not self.closed):
                    held = self.offer_of(world_id, kind)
                    if held is not None:
                        self.notes.begin(held[0])        # paused: still on offer when Connect starts again
                    else:
                        self.notes.end(world_id, kind)   # over, or stopped by the player; not by closing Connect

        def run():
            look = getattr(engine, "copies", None)
            here = look() if callable(look) else {}
            job.copied = frozenset(number for number in numbers if infos[number] is not None
                                   and infos[number].version and here.get(number) == infos[number].version)
            job.short = shortage()
            if job.short is not None:
                short = job.short
                log.info("Not enough room for a mod download: it didn't start (code P01)")
                return space_words(short.drive, short.need, short.free, short.about)
            prefetch = getattr(engine, "prefetch", None)
            for index, number in enumerate(numbers):
                info = infos[number]
                size = info.size if info is not None else None
                job.next_mod(index, info.title if info else "", size)
                # The mod may have arrived since the offer: a Start installs a server's mods itself, and ARK
                # downloads a game's mods when it joins (0.4.8: "Download" ran for a mod already here).
                job.checking = True
                tell()
                switch = job.steps.get(number)
                here = is_here(number)
                job.checking = False
                if here:
                    job.present += 1
                    job.copied -= {number}
                    job.complete(0 if switch is not None else size or 0)
                    is_in(number)
                    continue
                tell()
                if switch is not None:   # Mods part D: the host's version is kept here, no download
                    engine.restore(number, switch, job.cancel, keep=job.keep)
                    is_in(number)
                    continue
                if callable(prefetch) and number not in job.fetched and number not in job.copied:
                    # Speed: the next mods in one session of Steam's tool, then each is put in place without
                    # starting it again. Whatever doesn't come down this way downloads on its own below.
                    chosen, whole = batch(index)
                    if len(chosen) > 1:
                        job.batch, job.size = chosen, whole
                        got = prefetch(chosen, whole, job.cancel, step, measure(chosen, whole))
                        job.fetched = frozenset(got)
                        job.batch = tuple(item for item in chosen if item in job.fetched)
                        job.size = size
                        if number in job.fetched:
                            job.done = sum(job.sizes[item] for item in job.batch)
                            job.set_phase(CHECK)
                        else:   # it goes on by itself, from the bytes that are here
                            job.batch, job.fetched = (), frozenset()
                            job.done, job.based = min(job.got.get(number, 0), size or 0), False
                            job.phase, job.reached = DOWNLOAD, ORDER[DOWNLOAD]
                        tell()
                engine.install(number, job.cancel, step, measure((number,), size),
                               **({} if job.keep else {"keep": False}))
                job.complete(size or 0)
                tell()
                is_in(number)
            job.ended = True
            return None

        self._run(self.slow, work, lambda problem: self._finished(job, problem))

    def _pulse(self):
        job = self.job
        if job is None:
            self.pulse.stop()
            return
        minutes = int(job.quiet() // 60)
        if minutes != job.quiet_shown:
            job.quiet_shown = minutes
            if minutes:
                log.warning("A mod's %s step has shown no progress for %d min (code M52)", job.phase, minutes)
            self.changed.emit()

    def _finished(self, job, problem):
        if self.job is not job:
            return
        self.job = None
        self.pulse.stop()
        if self.sync is not None:
            problem = self.sync.finished(job, problem)
        if job.kind == SERVER and not job.stopped and problem in (SERVER_RUNNING, "cancelled"):
            # A world's start took the server folder. The world's own start finishes these mods itself (0.4.8);
            # another world's leaves the rest on offer.
            if plain_id(job.world_id) != self.start_of:
                self._hold(job.world_id, job.kind, job.numbers[job.index:], job.note)
            problem = None
        held = self.offer_of(job.world_id, job.kind) if job.ended else None
        if job.paused and self.offer_of(job.world_id, job.kind) is None and not self.queued(job.world_id, job.kind):
            self._forget(job.note)   # dismissed while the job was still writing its note
        if held is not None and set(held[1]) <= set(job.numbers):   # its last mod went in as it was paused
            self._drop_offer(job.world_id, job.kind)
            self._forget(held[0])
        if problem and problem != "cancelled":
            name = self.names.get(job.world_id) or "this world"
            if job.short is not None:
                pass   # nothing was downloaded yet: the space it needs is the whole message
            elif problem == ARK_OPEN:
                problem = "ARK was opened, so Connect stopped adding mods. Close ARK, then press Get mods ready again."
            elif job.kind == SERVER:
                problem = f"Not all server mods for {name} downloaded. {problem}"
            else:
                problem = f"Not all mods for {name} downloaded. {problem}"
            self.errors[(job.kind, job.world_id)] = problem
        elif not problem and not job.stopped and job.ended:
            self.finished[(job.kind, job.world_id)] = (self.now(), job.result())
        self.inventory = None
        if self.queue:
            world_id, numbers, kind = self.queue.pop(0)
            self._start(world_id, numbers, kind)
        self.unsaid = True
        if (job.kind, job.world_id) in self.errors:   # said at once: the look at the folders can take a while
            self.changed.emit()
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

    # Pause -----------------------------------------------------------------------------------------------
    def offer_of(self, world_id, kind=SERVER):
        """(Run, the mods left) of a paused or interrupted download, or None."""
        return next((item for item in self.interrupted if (item[0].key, item[0].kind) == (world_id, kind)), None)

    def _drop_offer(self, world_id, kind):
        self.interrupted = tuple(item for item in self.interrupted
                                 if (item[0].key, item[0].kind) != (world_id, kind))

    def _hold(self, world_id, kind, rest, note=None):
        """What is left of a download stays on offer, together with what was on offer for it already. Nothing goes
        on by itself: the player presses Continue, and only then is it looked up what is still missing."""
        run = note or Run(world_id, kind, self.names.get(world_id) or "", tuple(rest),
                          {number: self.details[number].version for number in rest
                           if number in self.details and self.details[number].version})
        held = self.offer_of(world_id, kind)
        if held is not None:
            run, rest = merged(held[0], run), tuple(dict.fromkeys((*held[1], *rest)))
        run = replace(run, paused=True)
        self._drop_offer(world_id, kind)
        self.interrupted = ((run, tuple(rest)), *self.interrupted)
        log.info("A mod download is paused: %d mods left (code M94)", len(rest))
        if self.notes is not None:
            self._run(self.quick, lambda: self._note_offer(world_id, kind), lambda _: None)

    def _note_offer(self, world_id, kind):
        held = self.offer_of(world_id, kind)   # continued or dismissed meanwhile: nothing to note
        if held is not None:
            self.notes.begin(held[0])

    def pause(self, world_id, kind=SERVER):
        """The player pauses this download: finished mods stay, the one in progress goes on from what is here."""
        waiting = [entry for entry in self.queue if (entry[0], entry[2]) == (world_id, kind)]
        self.queue = [entry for entry in self.queue if (entry[0], entry[2]) != (world_id, kind)]
        for _, numbers, _ in waiting:
            self._hold(world_id, kind, numbers)
        job = self.job
        if job is not None and not job.stopped and (job.world_id, job.kind) == (world_id, kind):
            self._hold(world_id, kind, job.numbers[job.index:], job.note)
            job.stopped = job.paused = True
            job.cancel.set()
        self.changed.emit()

    def pause_for_start(self, world_id=None):
        """``world_id`` (None: a world only on this PC) starts here now: the other worlds' server downloads pause."""
        own = self.start_of = plain_id(world_id)
        runs = [(self.job.world_id, self.job.kind)] if self.job is not None and not self.job.stopped else []
        runs += [(world, kind) for world, _, kind in self.queue]
        for world, kind in dict.fromkeys(runs):
            if kind == SERVER and plain_id(world) != own:
                self.pause(world, kind)
        # Its own one that waits its turn: the start gets those mods itself
        self.queue = [entry for entry in self.queue if entry[2] != SERVER or plain_id(entry[0]) != own]

    def cancel(self, world_id=None, kind=SERVER):
        """Stop the download of ``world_id``, or all of them. Mods already finished stay; the one in progress is left
        out."""
        mine = [entry for entry in self.queue if world_id is None or (entry[0], entry[2]) == (world_id, kind)]
        self.queue = [entry for entry in self.queue if entry not in mine]
        for world, _, what in mine:   # one that was paused before still has its note
            if self.offer_of(world, what) is None:
                self._forget(Run(world, what, "", ()))
        if world_id is None or self.job is not None and (self.job.world_id, self.job.kind) == (world_id, kind):
            self._stop_job()
        self.changed.emit()

    def _stop_job(self):
        """The player stops the running job: it isn't an interrupted one, also if Connect closes right after."""
        job = self.job
        if job is None or job.stopped:
            return
        job.stopped = True
        job.cancel.set()
        self._end_note(job.world_id, job.kind)

    # After an interruption ------------------------------------------------------------------------------
    def look_for_interrupted(self):
        """Once, when Connect starts: was a mod download under way when it closed (mod_run)? Only ever an offer
        (``interrupted``, views/mods_interrupted.py); nothing downloads until the player presses Continue. From
        here on this session's runs are noted too, in Connect's own mods folder."""
        if self.tools is None:
            return
        self.notes = RunNotes(self.tools)

        def work():
            found = []
            for run in self.notes.read():
                if run.kind == GAME and self.through_steam:
                    self.notes.end(run.key, run.kind)   # noted before 0.5.0: the game's mods come through Steam now
                    continue
                rest = self._still_missing(run)
                if rest:
                    found.append((run, rest))
                elif rest is not None:   # None: ARK (or the server files) isn't there right now, the note stays
                    self.notes.end(run.key, run.kind)
            return found

        def ask(found):   # sharever.app may take a while: not on the thread the Mods folders are read on
            for run, _rest in tuple(found):
                if self._gone(run):
                    self.notes.end(run.key, run.kind)
                    found = [item for item in found if item[0] is not run]
            return tuple(found)

        def done(found):
            running = {(self.job.world_id, self.job.kind)} if self.job is not None else set()
            running |= {(run.key, run.kind) for run, _rest in self.interrupted}   # paused before this was read
            self.interrupted = (*self.interrupted, *(item for item in found or ()
                                                     if (item[0].key, item[0].kind) not in running))
            if self.interrupted:
                log.info("A mod download was interrupted last time: %d mods left", len(self.interrupted[0][1]))
                self.changed.emit()

        self._run(self.quick, work, lambda found: read_later(
            self, "interrupted downloads", lambda: ask(found), lambda left: None if self.closed else done(left))
            if found else None)

    def _still_missing(self, run):
        """Worker thread: the mods of ``run`` still to get, or None when there is nowhere to look."""
        engine = self._engine() if run.kind == GAME else self._server(self.server_root())
        return still_missing(run, engine) if engine is not None else None

    def _gone(self, run):
        """Worker thread: whether the run's list or world is deleted (or not shared with this player any more).
        No answer means no: then the mods can still be downloaded."""
        api = getattr(self.sync, "api", None)
        if api is None or run.list_id == "new":
            return False
        from .mods_api import ModsError
        try:
            if run.list_id is not None:
                api.get(run.list_id)
            else:
                api.host_mods(run.key)
        except ModsError as error:
            return error.code in ("not_found", "forbidden")
        except Exception:   # noqa: BLE001 - offline, or an odd answer
            log.info("Couldn't ask whether an interrupted download's list is still there (code M88)")
        return False

    def stops_for_start(self, world_id=None):
        """The names of the worlds whose server download a start of ``world_id`` here would stop, () for none. The
        world's own isn't one of them: its start gets those mods itself."""
        own = plain_id(world_id)
        runs = [(self.job.world_id, self.job.kind)] if self.job is not None and not self.job.stopped else []
        runs += [(world, kind) for world, _, kind in self.queue]
        return tuple(self.names.get(world) or "another world" for world, kind in dict.fromkeys(runs)
                     if kind == SERVER and plain_id(world) != own)

    def continue_interrupted(self):
        """The card's Continue: download what is still missing, nothing else. False when it can't start now."""
        if not self.interrupted or self.continuing:
            return False
        run = self.interrupted[0][0]
        self.continuing, self.interrupted_note = True, ""
        self.changed.emit()
        if run.kind != SERVER or run.list_id is not None or self.is_fresh(run.key):
            self._look_and_resume(run)
            return True
        # The world's newest list first (as download() does): a mod taken out of it meanwhile isn't downloaded.
        self.after_list[run.key] = lambda: None if self.closed else self._look_and_resume(run)
        self._ask(run.key, self.now(), self.seen.get(run.key))
        return True

    def _look_and_resume(self, run):
        """What of ``run`` is still missing is looked up off the UI thread, then it goes on."""

        def work():
            rest = self._still_missing(run)
            if rest and self._gone(run):
                return None, True, {}
            unknown = [number for number in rest or () if number not in self.details]
            return rest, False, (self.fetch(unknown) if unknown else {})

        def done(result):
            self.continuing = False
            rest, gone, details = result if result is not None else (None, False, {})
            held = self.offer_of(run.key, run.kind)   # another one may be the first by now
            if held is None or held[0] is not run:
                pass   # dismissed, or more was paused meanwhile: Continue is there for that
            elif gone or rest == ():
                if gone:
                    self.interrupted_note = GONE.format(name=run.name or "This list")
                    self._drop_offer(run.key, run.kind)
                    self.interrupted = ((run, ()), *self.interrupted)   # says why, until it is dismissed
                    self._forget(run)
                else:
                    self.dismiss_offer(run.key, run.kind)   # they arrived meanwhile
                self.check()
            elif rest is None:
                self.interrupted_note = UNEXPECTED
            else:
                self.details.update(details)
                numbers = self.lists[run.key][0] if run.key in self.lists else rest
                rest = tuple(number for number in rest if number in numbers)   # taken out of the world meanwhile
                if rest:
                    self._resume(run, rest)
                else:
                    self.dismiss_offer(run.key, run.kind)
            self.changed.emit()

        self._run(self.quick, work, done)

    def _resume(self, run, rest):
        if run.name:
            self.names.setdefault(run.key, run.name)
        self.errors.pop((run.kind, run.key), None)
        self._drop_offer(run.key, run.kind)
        if self.sync is not None and run.kind == GAME and not run.keep:
            self.sync.keep[run.key] = False
        if self.job is None:
            self._start(run.key, rest, run.kind)
            return
        coming = {number for world, numbers, kind in self.queue if (world, kind) == (run.key, run.kind)
                  for number in numbers}
        if (self.job.world_id, self.job.kind) == (run.key, run.kind) and not self.job.stopped:
            coming.update(self.job.numbers)
        rest = tuple(number for number in rest if number not in coming)
        if rest:   # also behind a download of one of its mods that runs now
            self.queue.append((run.key, rest, run.kind))

    def dismiss_interrupted(self):
        """The card's Dismiss: this one isn't offered again."""
        if self.interrupted:
            run, self.interrupted = self.interrupted[0][0], self.interrupted[1:]
            self.interrupted_note = ""
            self._forget(run)
            self.changed.emit()

    def dismiss_offer(self, world_id, kind=SERVER):
        """The player doesn't want the rest of this paused download."""
        held = self.offer_of(world_id, kind)
        if held is not None:
            self._drop_offer(world_id, kind)
            self._forget(held[0])
            self.changed.emit()

    def _forget(self, run):
        self._end_note(run.key, run.kind)

    def _end_note(self, world_id, kind):
        """Off the UI thread, and looked at again there: a run or an offer that came meanwhile keeps its note."""
        def end():
            held = self.offer_of(world_id, kind)
            if (held is None or not held[1]) and not self.under_way(world_id, kind):
                self.notes.end(world_id, kind)

        if self.notes is not None:
            self._run(self.quick, end, lambda _: None)

    # Settings -----------------------------------------------------------------------------------
    def read_leftover(self):
        """What Steam's cache keeps of downloads that were stopped or failed (Settings), then emit changed."""
        def work():
            engine = self._engine()
            size = getattr(engine, "leftover_bytes", None)
            return size() if callable(size) else None

        self._run(self.quick, work, self._leftover_read)

    def _leftover_read(self, size):
        self.leftover = size
        self.changed.emit()

    def clear_leftover(self):
        """Delete it, on the player's own click. False while a download runs or waits: it would lose its files.
        On the download thread, so a download that is started meanwhile waits until it is done."""
        engine = self.engine
        if self.job is not None or self.queue or self.clearing or not callable(
                getattr(engine, "clear_leftovers", None)):
            return False
        self.clearing = True

        def work():
            engine.clear_leftovers()
            return engine.leftover_bytes()

        def done(size):
            self.clearing = False
            self._leftover_read(size)

        self._run(self.slow, work, done)
        self.changed.emit()
        return True

    def disk_size(self, number):
        """Bytes mod ``number`` takes on disk in Steam's current version, or None: only when it was unpacked and
        measured on this PC, never a guess."""
        info = self.details.get(number)
        return self.disk.get(number, {}).get(info.version) if info is not None and info.version else None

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

    def download_list(self, key, numbers, name="", collection=None):
        """Download all, on a mod list's page (build26): ``numbers`` (the list's mods this PC still needs) go
        through the same job and queue as a world's Get mods ready. ``key`` names the run; it is no world, so
        nothing is asked of sharever.app for it. ``collection``: the Steam collection the list names, if any.
        False when nothing can start."""
        numbers = tuple(number for number in mod_ids(numbers) if number not in BUILT_IN)
        if not numbers or self.engine is None or not isinstance(key, str) or not key:
            return False
        if (self.job is not None and (self.job.world_id, self.job.kind) == (key, GAME)) or self.queued(key):
            return True
        self.errors.pop((GAME, key), None)
        if self.through_steam:
            return self.steam.start(key, numbers, collection)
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
            self._stop_job()
        self.changed.emit()

    def used_by(self, number):
        """Names of the worlds you can see that use mod ``number``."""
        return [self.names.get(world) or "A world" for world, (numbers, _) in self.lists.items() if number in numbers]

    def title(self, number):
        info = self.details.get(number)
        return info.title if info is not None and info.title else BUILT_IN.get(number) or known_title(number)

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
        self.pulse.stop()
        self.stopping.set()
        self.steam.close()
        if self.job is not None:
            self.job.cancel.set()
        self.quick.shutdown(wait=False, cancel_futures=True)
        self.slow.shutdown(wait=False, cancel_futures=True)


def _disk_sizes(engine, numbers):
    """Worker thread: engine.disk_sizes, {} for an engine without it or a folder that can't be read."""
    look = getattr(engine, "disk_sizes", None)
    if not callable(look):
        return {}
    try:
        return look(numbers)
    except Exception:   # noqa: BLE001 - a size is a nicety
        log.info("The mods' sizes on disk couldn't be read (code M85)", exc_info=True)
        return {}
