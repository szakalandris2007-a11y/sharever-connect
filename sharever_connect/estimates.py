"""Honest time estimates for the waits players see: downloads and server starts.

Server start times were measured on Windows: about 1-2 minutes on a 32 GB,
24-core desktop (58-104 s) and 8.5 minutes on an 8 GB, 4-core laptop (506 s).
Before this PC has started a world, the estimate comes from its memory and
CPU cores; after that, from its own last starts. Every estimate is a range.
"""

import json
import os
import statistics
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import psutil

# Measured: 32 GB / 24 cores took 58-104 s to answer as ready.
BASE_START_SECONDS = 75
KEEP_STARTS = 5
MOD_START_SECONDS = (10, 40)


@dataclass(frozen=True)
class Estimate:
    low: int    # seconds
    high: int
    measured: bool  # from this PC's own earlier starts, not from its hardware

    def text(self):
        return "about " + span_text(self.low, self.high)

    def with_mods(self, count):
        """ARK loads every mod at start: measured starts grow by roughly 10-40 s per mod."""
        if count <= 0 or self.measured:
            return self
        return Estimate(self.low + MOD_START_SECONDS[0] * count, self.high + MOD_START_SECONDS[1] * count, False)


def span_text(low, high):
    """"under a minute", "1 min", "5–9 min"; rounded to whole minutes."""
    if high < 60:
        return "under a minute"
    low_min, high_min = max(1, round(low / 60)), max(1, round(high / 60))
    return f"{high_min} min" if low_min >= high_min else f"{low_min}–{high_min} min"


def duration_text(seconds):
    """Elapsed time as m:ss."""
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def hardware():
    """(memory bytes, physical cores); zeros when unknown."""
    try:
        memory = psutil.virtual_memory().total
    except (OSError, psutil.Error):
        memory = 0
    try:
        cores = psutil.cpu_count(logical=False) or psutil.cpu_count() or 0
    except (OSError, psutil.Error):
        cores = 0
    return memory, cores


def first_start(memory, cores):
    """Expected server start on a PC that hasn't started a world yet."""
    factor = 1.0
    gib = memory / 2**30
    if 0 < gib < 12:
        factor *= 3.5  # ARK's server alone needs 4-6 GB; the rest of Windows starts paging
    elif 0 < gib < 20:
        factor *= 1.6
    if 0 < cores <= 4:
        factor *= 1.6
    elif 0 < cores <= 6:
        factor *= 1.2
    middle = BASE_START_SECONDS * factor
    return Estimate(round(middle * 0.7), round(middle * 1.4), False)


class StartupHistory:
    """This PC's last server start times per installation, kept next to the hosting record."""

    def __init__(self, path):
        self.path = Path(path)

    def _read(self):
        try:
            with self.path.open("rb") as source:
                data = json.loads(source.read(64 * 1024))
            starts = data.get("starts") if isinstance(data, dict) and data.get("version") == 1 else None
            if isinstance(starts, dict):
                return {key: [value for value in values if type(value) in (int, float) and 0 < value < 7200]
                        for key, values in starts.items() if isinstance(key, str) and isinstance(values, list)}
        except (OSError, ValueError):
            pass
        return {}

    @staticmethod
    def _key(install):
        return os.path.normcase(str(Path(install)))

    def expected(self, install, hardware_info=None):
        seconds = self._read().get(self._key(install), [])
        if seconds:
            middle = statistics.median(seconds)
            return Estimate(round(middle * 0.8), round(max(middle * 1.25, max(seconds))), True)
        return first_start(*(hardware_info or hardware()))

    def record(self, install, seconds):
        if not 0 < seconds < 7200:
            return
        starts = self._read()
        key = self._key(install)
        starts[key] = (starts.get(key, []) + [round(seconds, 1)])[-KEEP_STARTS:]
        staged = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
                staged = Path(file.name)
                json.dump({"version": 1, "starts": starts}, file)
            os.replace(staged, self.path)
            staged = None
        except OSError:
            pass  # estimates are informational
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)


class TransferRate:
    """Download speed and time left from the last 30 seconds of progress."""

    WINDOW = 30.0
    MIN_SPAN = 5.0

    def __init__(self):
        self.samples = deque()
        self.total = None

    def update(self, done, total, now=None):
        """(bytes per second, seconds left), or None while there isn't enough evidence."""
        now = time.monotonic() if now is None else now
        if not total or done is None:
            self.samples.clear()
            self.total = None
            return None
        if total != self.total or (self.samples and done < self.samples[-1][1]):
            self.samples.clear()
            self.total = total
        self.samples.append((now, done))
        while len(self.samples) > 2 and now - self.samples[0][0] > self.WINDOW:
            self.samples.popleft()
        span, moved = now - self.samples[0][0], done - self.samples[0][1]
        if span < self.MIN_SPAN or moved <= 0:
            return None
        rate = moved / span
        return rate, max(0.0, (total - done) / rate)
