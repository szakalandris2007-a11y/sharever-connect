"""The mod downloads that are under way, in a small file (mod-run.json) in Connect's own mods folder: when Connect is
closed in the middle, by the player, a crash or a power cut, the next start can offer to go on ("Your mod download was
interrupted"). A run leaves the file the moment it ends, however it ends, and when the player cancels it. A paused
one stays (``paused``) until the player continues or dismisses it.

Blocking: worker threads only. Every write replaces the whole file or nothing; a damaged, odd or old file is empty."""

import logging
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from .ark_studio_config import MOD_ID
from .ark_worlds import read_record, write_record
from .preparation_io import PrepareError, remove_file

log = logging.getLogger(__name__)

NAME = "mod-run.json"
FORMAT = 1
KEEP_FOR = 30 * 24 * 3600   # an interrupted run older than this isn't offered any more
RUNS, MODS = 4, 300


@dataclass(frozen=True)
class Run:
    """One download run: ``key`` the world's id, or "list:<id>" for a list's Download all; ``versions`` Steam's
    version of each mod when it began, where it was known; ``done`` the mods that are in."""

    key: str
    kind: str                   # client_mods_qt.GAME or SERVER
    name: str                   # the world's or list's name
    mods: tuple
    versions: dict = field(default_factory=dict)
    done: tuple = ()
    keep: bool = True           # the versions it replaces are kept
    at: float = 0.0
    paused: bool = False        # the player paused it, or let a world's start pause it

    @property
    def list_id(self):
        return self.key[5:] if self.key.startswith("list:") else None


def _ids(value):
    return isinstance(value, list) and len(value) <= MODS and all(
        isinstance(number, str) and MOD_ID.fullmatch(number) for number in value)


def _read(entry, now):
    """A Run from the file's entry, or None when anything about it is off."""
    if not isinstance(entry, dict):
        return None
    key, kind, name, mods = (entry.get(word) for word in ("key", "kind", "name", "mods"))
    versions, done, at = entry.get("versions"), entry.get("done"), entry.get("at")
    if (not isinstance(key, str) or not 0 < len(key) <= 200 or kind not in ("game", "server")
            or not isinstance(name, str) or not mods or not _ids(mods) or not _ids(done)
            or not isinstance(versions, dict) or type(at) not in (int, float)
            or not now - KEEP_FOR <= at <= now + 24 * 3600):
        return None
    return Run(key, kind, name[:120], tuple(mods), {number: version for number, version in versions.items()
               if number in mods and isinstance(version, str)}, tuple(done), entry.get("keep") is not False, float(at),
               entry.get("paused") is True)


class RunNotes:
    def __init__(self, folder, now=time.time):
        self.path = Path(folder) / NAME
        self.now = now
        self.lock = threading.Lock()

    def read(self):
        """The runs in the file, the newest first; () when there is none or it can't be used."""
        with self.lock:
            return self._runs()

    def _runs(self):
        try:
            record = read_record(self.path)
            entries = record.get("runs") if isinstance(record, dict) and record.get("version") == FORMAT else None
            found = [_read(entry, self.now()) for entry in entries] if isinstance(entries, list) else []
        except (OSError, ValueError, PrepareError):
            return ()
        return tuple(sorted((run for run in found if run is not None), key=lambda run: -run.at))[:RUNS]

    def _write(self, runs):
        try:
            if not runs:
                remove_file(self.path)   # an antivirus reading it kept a finished run on offer
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_record(self.path, {"version": FORMAT, "runs": [
                {"key": run.key, "kind": run.kind, "name": run.name, "mods": list(run.mods), "versions": run.versions,
                 "done": list(run.done), "keep": run.keep, "at": run.at, "paused": run.paused}
                for run in runs[:RUNS]]})
        except (OSError, ValueError, PrepareError):
            log.warning("The download under way couldn't be noted (code M88)", exc_info=True)

    def begin(self, run):
        """``run`` starts now (again): it replaces an older note of the same world or list."""
        with self.lock:
            rest = [item for item in self._runs() if (item.key, item.kind) != (run.key, run.kind)]
            self._write([replace(run, at=self.now(), mods=run.mods[:MODS]), *rest])

    def finished(self, key, kind, number):
        """Mod ``number`` of the run is in."""
        with self.lock:
            runs = self._runs()
            if any((run.key, run.kind) == (key, kind) for run in runs):
                self._write([replace(run, done=(*run.done, number)) if (run.key, run.kind) == (key, kind)
                             and number in run.mods and number not in run.done else run for run in runs])

    def end(self, key, kind):
        """The run is over, or the player doesn't want it any more."""
        with self.lock:
            if self.path.exists():
                self._write([run for run in self._runs() if (run.key, run.kind) != (key, kind)])


def still_missing(run, engine):
    """The mods of ``run`` this PC still needs, in order. One that is in (by this run, by Steam, by a Start, by ARK
    itself) isn't downloaded again; one whose install was cut off, or whose update never came, is."""
    rest = []
    for state in engine.states(run.mods, {}):
        if state.state == "ready":
            receipt = engine.receipt(state.id) if callable(getattr(engine, "receipt", None)) else None
            here = receipt.get("version") if isinstance(receipt, dict) else None
            wanted = run.versions.get(state.id)
            if state.id in run.done or not here or not wanted or here == wanted:
                continue
        rest.append(state.id)
    return tuple(rest)
