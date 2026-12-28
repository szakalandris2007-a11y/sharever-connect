"""The save handover of each crew world, step by step, for the "Save copies" panel and notifications.

On the PC that hosts the world:  Saved on host → Packaged (size) → Offered to your crew → Sent in full
→ Your crew got it ✓.  On a crew PC:  Getting it from X's PC (45%, speed, time left) → Received →
Verified ✓ → Ready to host here.  A failure is a step too ("Stopped at 45%: connection lost"), and so is
each retry. A new save starts a new handover; the last one is kept on disk, so it survives a restart.

Progress (bytes, speed, "connection lost, retrying") is live only: it is kept in memory, never written.
"""

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .words import unnamed

log = logging.getLogger("sharever_connect.handover_log")

KEEP_STEPS = 40       # steps kept per world (the newest); each send starts anew (begin)
KEEP_WORLDS = 50
SEEN_EVERY = 10 * 60   # seconds between two writes of "a crew PC still has it" (crew_seen): a time, not a counter
STEP_WORDS = {
    "saved": "Saved on the host PC",
    "packaged": "Ready for the crew",
    "reported": "Sharever knows the newest save",
    "offered": "Offered to your crew",
    "sent": "Sent in full to a crew PC",
    "confirmed": "Your crew got it ✓",
    "receiving": "Getting it from the host",
    "received": "Received",
    "verified": "Checked ✓: identical to the original",
    "ready": "Ready to host on this PC",
    "retry": "Trying again",
    "held": "Kept on this PC",
    "failed": "Stopped",
}
DONE_STEPS = ("confirmed", "ready")
UNDER_WAY = ("receiving", "retry")   # crew-side steps that only go on while Connect runs
CLOSED_MIDWAY = "Connect was closed before it finished. It starts again the next time it’s needed."


@dataclass(frozen=True)
class Live:
    """A transfer under way: plain values only."""

    done: int
    size: int
    speed: float | None      # bytes a second, None before the second look
    state: str               # netd: running, waiting, verifying, ...
    peer: str = ""

    @property
    def fraction(self):
        return max(0.0, min(1.0, self.done / self.size)) if self.size > 0 else None

    @property
    def eta(self):
        if not self.speed or self.speed <= 0 or self.size <= self.done:
            return None
        return (self.size - self.done) / self.speed


def size_words(size):
    if size is None:
        return ""
    for unit, scale in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{size} bytes"


def eta_words(seconds):
    if seconds is None:
        return ""
    if seconds < 60:
        return "under a minute left"
    if seconds < 3600:
        return f"about {round(seconds / 60)} min left"
    return f"about {seconds / 3600:.1f} h left"


def live_text(live, host=None):
    """"Getting the latest save from Anna’s PC… 45% · 2.1 MB/s · about 1 min left", or the wait."""
    where = f"{host}’s PC" if host else "your crew"
    if live.state == "waiting":
        return f"Connection to {where} lost, retrying…"
    if live.state == "verifying":
        return "Checking the save that arrived…"
    parts = [f"Getting the latest save from {where}…"]
    if live.fraction is not None:
        parts[0] += f" {int(live.fraction * 100)}%"
    if live.speed:
        parts.append(f"{size_words(int(live.speed))}/s")
    if live.eta is not None:
        parts.append(eta_words(live.eta))
    return " · ".join(parts)


class HandoverLog:
    """Runs on the UI thread, except ``note`` and ``progress``, which a pull thread may call: both only
    replace whole values (safe under the GIL), and the UI reads them on its next refresh."""

    def __init__(self, file=None, *, clock=time.time, on_change=lambda: None):
        self.file = Path(file) if file else None
        self.clock, self.on_change = clock, on_change
        self.worlds = {}      # world id -> {"sha256", "side", "title", "steps": [{"step", "at", "detail"}]}
        self.live = {}        # world id -> Live, while a copy is on its way
        # world id -> {"sha256", "theirs", "at"}: the last save made here that another PC confirmed. It outlives the
        # steps (the next host's save starts those anew). "theirs": that PC is known to be someone else's. "at": when
        # sharever.app last listed a crew PC with it, as far as this PC saw (0.5.8; a note of 0.5.7 has none). A note of
        # then, never a claim about now: what is said from it is "had it on …" (views/handover_panel).
        self.confirmed = {}
        self._seen = {}       # world id -> (monotonic time, bytes) of the last progress look
        self._lock = threading.Lock()
        self.started = clock()
        self.titles = {}   # names of worlds whose steps a reset cleared   # steps older than this are from before Connect (re)started: history only
        self._load()

    # Writing --------------------------------------------------------------------------------------
    def note(self, world_id, step, detail="", *, side=None, sha256=None, title=None, at=None, names=()):
        """Add a step. A step for a different save (``sha256``) starts the world's handover anew. ``names``: whose
        PCs ``detail`` may name; the log file never does."""
        with self._lock:
            added = self._note(str(world_id).lower(), step, detail, side, sha256, title, at, names)
        if added:
            self._changed()
        return added

    def keep_confirmed(self, world_id, sha256, theirs=False):
        """Another PC confirmed this save made here. ``theirs``: that PC is known to be someone else's."""
        world_id = str(world_id).lower()
        with self._lock:
            before = self.confirmed.get(world_id) or {}
            same = before.get("sha256") == sha256
            theirs = bool(theirs) or (same and before.get("theirs") is True)
            at = before.get("at") if same and isinstance(before.get("at"), (int, float)) else self.clock()
            now = {"sha256": sha256, "theirs": theirs, "at": at}
            if before == now:
                return
            self.confirmed = {**{k: v for k, v in self.confirmed.items() if k != world_id}, world_id: now}
            while len(self.confirmed) > KEEP_WORLDS:
                self.confirmed.pop(next(iter(self.confirmed)))
            self._save()

    def crew_seen(self, world_id, sha256):
        """sharever.app's list, read just now, still names a crew PC with this confirmed save: keep when that was, for
        "had it on …". Written at most every SEEN_EVERY seconds, and only for the save the note is about."""
        world_id = str(world_id).lower()
        with self._lock:
            before = self.confirmed.get(world_id) or {}
            at, now = before.get("at"), self.clock()
            if before.get("sha256") != sha256 or not sha256:
                return False
            if isinstance(at, (int, float)) and 0 <= now - at < SEEN_EVERY:
                return False
            self.confirmed = {**self.confirmed, world_id: {**before, "at": now}}
            self._save()
        return True

    def confirmed_at(self, world_id, sha256):
        """When a crew PC was last known to have this save made here, in seconds, or None when no time is known.
        ``False`` when nothing here says a crew PC ever had it."""
        world_id = str(world_id).lower()
        kept = self.confirmed.get(world_id) or {}
        if sha256 and kept.get("sha256") == sha256:
            at = kept.get("at")
            if isinstance(at, (int, float)):
                return float(at)
        entry = self.worlds.get(world_id) or {}
        steps = [step for step in entry.get("steps") or () if step.get("step") == "confirmed"]
        if sha256 and entry.get("sha256") == sha256 and steps:
            return float(steps[-1]["at"])   # a note of 0.5.7: its step still has the time
        return None if sha256 and kept.get("sha256") == sha256 else False

    def begin(self, world_id, side, sha256=None):
        """A new send or receive of ``world_id`` starts: its steps start from an empty list, so a step of an
        earlier try is never shown as part of this one."""
        world_id = str(world_id).lower()
        with self._lock:
            entry = self.worlds.get(world_id) or {}
            self.worlds = {**{k: v for k, v in self.worlds.items() if k != world_id},
                           world_id: {"sha256": sha256 or entry.get("sha256"), "side": side,
                                      "title": entry.get("title"), "steps": []}}
            self.live = {k: v for k, v in self.live.items() if k != world_id}
            self._save()
        self._changed()

    def forget(self, world_id):
        """Reset status: this world's steps and live progress go; nothing else."""
        world_id = str(world_id).lower()
        with self._lock:
            title = (self.worlds.get(world_id) or {}).get("title")
            if title:
                self.titles[world_id] = title   # its name stays known for Diagnostics
            self.worlds = {k: v for k, v in self.worlds.items() if k != world_id}
            self.live = {k: v for k, v in self.live.items() if k != world_id}
            self._seen.pop(world_id, None)
            self._save()
        self._changed()

    def _note(self, world_id, step, detail, side, sha256, title, at, names=()):
        entry = self.worlds.get(world_id)
        if entry is None or (sha256 and entry.get("sha256") and sha256 != entry["sha256"]):
            entry = {"sha256": sha256, "side": side or (entry or {}).get("side"),
                     "title": title or (entry or {}).get("title"), "steps": []}
        else:
            entry = {**entry, "steps": list(entry["steps"])}
        if sha256:
            entry["sha256"] = sha256
        if side:
            entry["side"] = side
        if title:
            entry["title"] = title
        steps = entry["steps"]
        if steps and steps[-1]["step"] == step and steps[-1]["detail"] == detail:
            return False    # the same step again: nothing new
        steps.append({"step": step, "at": float(at if at is not None else self.clock()), "detail": str(detail)})
        log.info("Save copy step (%s): %s%s%s", side or entry.get("side") or "?", step,
                 f": {unnamed(str(detail), names)}" if detail else "",
                 f" · save {str(entry.get('sha256'))[:12]}" if entry.get("sha256") else "")
        del steps[:-KEEP_STEPS]
        self.worlds = {**{k: v for k, v in self.worlds.items() if k != world_id}, world_id: entry}
        while len(self.worlds) > KEEP_WORLDS:
            self.worlds.pop(next(iter(self.worlds)))
        if step in ("failed", "verified", "ready", "confirmed", "received"):
            self.live = {k: v for k, v in self.live.items() if k != world_id}
        self._save()
        return True

    def progress(self, world_id, done, size, state="running", peer="", now=None):
        """A pull's progress (netd bytes and state); the speed comes from the last two looks."""
        world_id = str(world_id).lower()
        now = time.monotonic() if now is None else now
        seen = self._seen.get(world_id)
        speed = None
        if seen is not None and now > seen[0] and done >= seen[1]:
            current = (done - seen[1]) / (now - seen[0])
            before = self.live.get(world_id)
            speed = current if before is None or before.speed is None else 0.7 * before.speed + 0.3 * current
        if seen is None or now - seen[0] >= 1:
            self._seen[world_id] = (now, done)
        elif world_id in self.live:
            speed = self.live[world_id].speed
        self.live = {**self.live, world_id: Live(int(done), int(size), speed, state, peer)}

    def finish_live(self, world_id):
        world_id = str(world_id).lower()
        self.live = {k: v for k, v in self.live.items() if k != world_id}
        self._seen.pop(world_id, None)

    # Reading --------------------------------------------------------------------------------------
    def earlier(self, world_id):
        """True when the world's last step is from before this run of Connect: it shows what happened then,
        never what is happening now (final8: a failure from the night before read as current after an update)."""
        last = self.last(world_id)
        return last is not None and last["at"] < self.started

    def steps(self, world_id):
        return list((self.worlds.get(str(world_id).lower()) or {}).get("steps") or [])

    def last(self, world_id):
        steps = self.steps(world_id)
        return steps[-1] if steps else None

    def side(self, world_id):
        return (self.worlds.get(str(world_id).lower()) or {}).get("side")

    def title(self, world_id):
        world_id = str(world_id).lower()
        return (self.worlds.get(world_id) or {}).get("title") or getattr(self, "titles", {}).get(world_id)

    # Disk -----------------------------------------------------------------------------------------
    def _changed(self):
        try:
            self.on_change()
        except Exception:   # noqa: BLE001
            log.exception("The handover log could not be shown")

    def _load(self):
        if self.file is None:
            return
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("worlds"), dict):
            return
        kept = data.get("confirmed")
        for world_id, entry in list(kept.items())[-KEEP_WORLDS:] if isinstance(kept, dict) else ():
            if isinstance(entry, dict) and isinstance(entry.get("sha256"), str):
                at = entry.get("at")
                self.confirmed[str(world_id).lower()] = {
                    "sha256": entry["sha256"], "theirs": entry.get("theirs") is True,
                    **({"at": float(at)} if isinstance(at, (int, float)) and not isinstance(at, bool) else {})}
        for world_id, entry in list(data["worlds"].items())[-KEEP_WORLDS:]:
            if not isinstance(entry, dict) or not isinstance(entry.get("steps"), list):
                continue
            steps = [{"step": s["step"], "at": float(s["at"]), "detail": str(s.get("detail") or "")}
                     for s in entry["steps"] if isinstance(s, dict) and s.get("step") in STEP_WORDS
                     and isinstance(s.get("at"), (int, float))][-KEEP_STEPS:]
            if steps and steps[-1]["step"] in UNDER_WAY:
                # It was under way when Connect last closed, and nothing continues it now: it stopped
                # (0.4.8: before, the panel showed it as still going, for good).
                steps.append({"step": "failed", "at": steps[-1]["at"], "detail": CLOSED_MIDWAY})
            self.worlds[str(world_id).lower()] = {
                "sha256": entry.get("sha256") if isinstance(entry.get("sha256"), str) else None,
                "side": entry.get("side") if entry.get("side") in ("host", "crew") else None,
                "title": entry.get("title") if isinstance(entry.get("title"), str) else None, "steps": steps}

    def _save(self):
        if self.file is None:
            return
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            staged = self.file.with_suffix(".tmp")
            staged.write_text(json.dumps({"version": 1, "worlds": self.worlds, "confirmed": self.confirmed}),
                              encoding="utf-8")
            os.replace(staged, self.file)
        except OSError:
            log.warning("The handover log couldn’t be written to disk")
