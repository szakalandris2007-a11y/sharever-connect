"""How much memory a world really used here (0.5.4): the ARK server's peak over its last 3 starts on this PC, kept in
one small file on this PC, so Start can say "This world used about 8 GB last time" instead of a fixed guess.

Peaks are what Windows counted for the server process (its peak working set). A PC that was short of memory never
gave the server all it wanted, so a peak from such a run may raise what a world needs, never lower it below the
usual 6 GB. Nothing here leaves the PC, and the log gets no world's name.
"""

import json
import logging
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

log = logging.getLogger(__name__)

GIB = 2**30
KEEP_RUNS = 3
KEEP_WORLDS = 64
USUAL_GIB = 6                 # what ARK usually needs, before this PC knows better
MARGIN, LEAST_MARGIN = 0.10, GIB // 2
MOST_OF_PC = 0.8              # more than this is never free, whatever the player closes
SHORT_OF_MEMORY = GIB         # less free than this during a run: the server was squeezed
STEP = GIB // 4               # a peak is written again only when it grew by this much
LEAST_PEAK, MOST_PEAK = GIB // 2, 512 * GIB   # anything else is no ARK server


@dataclass(frozen=True)
class Run:
    started: int              # the run's start time in seconds: names the run, also after Connect starts again
    peak: int                 # bytes
    squeezed: bool = False


@dataclass(frozen=True)
class Known:
    need: int                 # bytes that should be free before a start
    last: int = 0             # the last run's peak, 0 when this PC doesn't know the world yet
    most: int = 0


def needed(runs):
    """What a world needs free, from its last runs (oldest first). Pure."""
    runs = [run for run in runs if LEAST_PEAK <= run.peak <= MOST_PEAK][-KEEP_RUNS:]
    usual = USUAL_GIB * GIB
    if not runs:
        return Known(usual)
    most = max(run.peak for run in runs)
    need = most
    if any(run.squeezed for run in runs):   # it wanted more than it got
        need = max(most + max(LEAST_MARGIN, int(most * MARGIN)), usual)
    return Known(need, runs[-1].peak, most)


def precheck_words(known, total, free):
    """The words before a start with too little free memory, or None with enough (GiB in the text, bytes in)."""
    if known is None or free + GIB // 10 > min(known.need, int(total * MOST_OF_PC)):   # the shown numbers differ
        return None
    if not known.last:
        return None   # nothing measured: the caller's usual words
    gib = lambda value: f"{value / GIB:.1f} GB"   # noqa: E731
    if known.most <= free:   # only a squeezed run asks for more than that
        used = "This PC was short of memory when this world ran here before."
    elif known.last > free or known.last == known.most:
        used = f"This world used {gib(known.last)} last time."
    else:
        used = f"This world used up to {gib(known.most)} in its last starts here."
    return (f"{used} {gib(free)} is free now (of {total / GIB:.0f} GB). Close other programs first, or start anyway.")


class WorldMemory:
    """The peaks per world. ``load``, ``saw`` and ``forget`` read or write the file: the engine's thread. ``known``
    never does, so it is safe on the UI thread; before ``load`` it knows no world."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._worlds = None

    def load(self):
        """Read the file, once."""
        with self._lock:
            if self._worlds is not None:
                return
        found = self._read()
        with self._lock:
            if self._worlds is None:
                self._worlds = found

    @staticmethod
    def _key(world):
        key = re.sub(r"[^0-9a-f]", "", str(world).lower())
        return key if len(key) == 32 else ""

    def _read(self):
        try:
            with self.path.open("rb") as source:
                data = json.loads(source.read(64 * 1024))
            worlds = data.get("worlds") if isinstance(data, dict) and data.get("version") == 1 else None
            found = {}
            for key, runs in (worlds.items() if isinstance(worlds, dict) else ()):
                if self._key(key) and isinstance(runs, list):
                    found[self._key(key)] = [Run(run[0], run[1], run[2]) for run in runs
                                             if isinstance(run, list) and len(run) == 3 and type(run[0]) is int
                                             and type(run[1]) is int and type(run[2]) is bool][-KEEP_RUNS:]
            return found
        except (OSError, ValueError, RecursionError):
            return {}

    def known(self, world):
        with self._lock:
            return needed((self._worlds or {}).get(self._key(world), ()))

    def saw(self, world, started, peak, free=None):
        """The engine looked at the server of ``world`` (it answered, so it really loaded): its peak so far, and
        this PC's free memory now. Writes only when the peak grew. True when it wrote."""
        key = self._key(world)
        if not key or type(peak) is not int or not LEAST_PEAK <= peak <= MOST_PEAK:
            return False
        self.load()
        started = int(started)
        squeezed = isinstance(free, int) and free < SHORT_OF_MEMORY
        with self._lock:
            runs = self._worlds.get(key, [])
            last = runs[-1] if runs and runs[-1].started == started else None
            if last is not None:
                squeezed = squeezed or last.squeezed
                if peak < last.peak + STEP and squeezed == last.squeezed:
                    return False
                peak = max(peak, last.peak)
                runs = runs[:-1]
            self._worlds.pop(key, None)   # the newest world last: the oldest go first when there are too many
            self._worlds[key] = [*runs, Run(started, peak, squeezed)][-KEEP_RUNS:]
            while len(self._worlds) > KEEP_WORLDS:
                self._worlds.pop(next(iter(self._worlds)))
            kept = self._as_json()
        self._write(kept)
        return True

    def forget(self, world):
        """The world was deleted."""
        self.load()
        with self._lock:
            if self._worlds.pop(self._key(world), None) is None:
                return
            kept = self._as_json()
        self._write(kept)

    def _as_json(self):
        return {"version": 1, "worlds": {key: [[run.started, run.peak, run.squeezed] for run in runs]
                                         for key, runs in self._worlds.items()}}

    def _write(self, kept):
        """Outside the lock: the UI thread's ``known`` never waits for the disk. Only the engine's thread writes."""
        staged = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
                staged = Path(file.name)
                json.dump(kept, file)
            os.replace(staged, self.path)
            staged = None
        except OSError as error:
            log.info("A world's memory use couldn't be kept (%s)", type(error).__name__)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
