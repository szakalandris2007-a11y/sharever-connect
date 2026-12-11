"""Connect's self-check: nothing stays stuck.

Every ``INTERVAL`` seconds while Connect is open (and once at startup) each check looks at one part of
Connect: a child process (Sharever Network), or a state that is "in progress" (a start, a copy, a list
read). A part that is wrong or past its deadline with no progress is set right by the check itself:
a stale process is replaced, a state is ended with a plain reason. Saves are never touched here, and a
running ARK server is never stopped by it.

Each recovery is one line in events.jsonl with its own correlation id and one calm line in Diagnostics
(``lines``). A check that fails is logged and skipped; it never stops the others.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Iterable

from .event_log import correlation

log = logging.getLogger("sharever_connect.watchdog")

INTERVAL = 30.0   # seconds between rounds
KEEP = 5          # recoveries kept for Diagnostics


@dataclass(frozen=True)
class Recovery:
    code: str     # e.g. "W01", also in events.jsonl
    text: str     # one calm sentence: what was set right
    at: float


Check = Callable[[], Iterable[tuple[str, str]]]   # yields (code, text) for each thing it set right


class Watchdog:
    def __init__(self, clock=time.time, monotonic=time.monotonic):
        self.checks: list[tuple[str, Check]] = []
        self.recoveries: list[Recovery] = []
        self.clock, self.monotonic = clock, monotonic
        self.last_round = None   # monotonic time of the last round
        self.rounds = 0

    def add(self, name: str, check: Check) -> None:
        self.checks.append((name, check))

    def due(self) -> bool:
        return self.last_round is None or self.monotonic() - self.last_round >= INTERVAL

    def tick(self) -> list[Recovery]:
        """One round when due (call it often: it runs every INTERVAL). Returns what it set right."""
        if not self.due():
            return []
        self.last_round = self.monotonic()
        self.rounds += 1
        found = []
        for name, check in self.checks:
            try:
                results = list(check() or ())
            except Exception:   # noqa: BLE001  one broken check never stops the others
                log.exception("Self-check %s failed", name)
                continue
            for code, text in results:
                item = Recovery(code, text, self.clock())
                with correlation(uuid.uuid4().hex):
                    log.warning("Self-check %s: %s (code %s)", name, text, code)
                found.append(item)
        if found:
            self.recoveries = (self.recoveries + found)[-KEEP:]
        return found

    def line(self):
        """("Self-check", detail, tone) for Diagnostics."""
        if not self.recoveries:
            return "Self-check", "Every 30 s · nothing needed fixing", "success"
        last = self.recoveries[-1]
        when = time.strftime("%H:%M", time.localtime(last.at))
        return "Self-check", f"{when}: {last.text} (code {last.code})", "neutral"


class Deadline:
    """An in-progress state with a deadline: ``check(key, busy, progress)`` each round. When ``busy`` holds
    with the same ``progress`` for longer than ``limit`` seconds, it returns True once (the caller ends the
    state); new progress restarts the clock."""

    def __init__(self, limit: float, monotonic=time.monotonic):
        self.limit, self.monotonic = limit, monotonic
        self.seen: dict = {}

    def expired(self, key, busy: bool, progress=None) -> bool:
        if not busy:
            self.seen.pop(key, None)
            return False
        now = self.monotonic()
        since, last = self.seen.get(key, (now, progress))
        if progress != last:
            since = now
        self.seen[key] = (since, progress)
        if now - since > self.limit:
            self.seen.pop(key, None)
            return True
        return False


COPY_STALL = 15 * 60   # a Start or a copy with no progress this long is ended (the copy's own limit is 3 min)


def network_check(link_of):
    """An older Sharever Network answering for this PC (e.g. left from before an update): replace it."""
    def check():
        link = link_of()
        supervisor = getattr(link, "supervisor", None)
        status = getattr(supervisor, "_last_status", None) or {}
        if not status or getattr(supervisor, "state", None) != "running":
            return
        from sharever_network.supervisor import REQUIRED_API
        if int(status.get("api") or 0) < REQUIRED_API:
            link.restart()
            yield "W01", "Replaced an older Sharever Network that was still answering"
    return check


def visit_check(link_of, shown_of):
    """Home shows a visit only while this PC really visits a world: a visit card with no visit is cleared."""
    def check():
        link, shown = link_of(), shown_of()
        if link is None or shown is None or getattr(shown, "guest", None) is None:
            return
        if getattr(link, "guest_session", None) is None:
            link._publish(link._mark_copies(shown))
            yield "W03", "Cleared a “Visiting a friend’s world” card with no visit behind it"
    return check


def crew_check(crew_of, monotonic=time.monotonic):
    """A Start or copy with no progress past COPY_STALL is stopped cleanly, like Cancel (never a save). The
    line says "Ended" only once the copy has really ended (F4, 0.4.9): a stop is only asked for first."""
    deadline = Deadline(COPY_STALL, monotonic)
    asked = {}

    def check():
        crew = crew_of()
        if crew is None:
            return
        world = getattr(crew, "starting", None)
        stopping = asked.get("world")
        if stopping is not None:
            if world is None or str(world).lower() != stopping:
                asked.clear()
                yield "W02", "Ended a save copy that made no progress for 15 minutes; press Start again to retry"
            elif monotonic() - asked["at"] > COPY_STALL:
                asked.clear()
                yield "W04", "A stalled save copy didn’t stop when asked; restart Connect to end it"
            return
        pulling = getattr(crew, "pulling", None)
        progress = (pulling, tuple(sorted((getattr(crew, "waiting", None) or {}).items())))
        if deadline.expired("crew", world is not None, progress) and crew.cancel(world):
            asked.update(world=str(world).lower(), at=monotonic())
            log.info("Self-check: asked a stalled save copy to stop (code W02)")
    return check


BUSY_STALL = 10 * 60   # a worker flag set this long with nothing moving is cleared (its thread is lost)


def busy_check(sender_of, reports_of, web_of, monotonic=time.monotonic):
    """F4 (0.4.9): the save sender, the save reports and a Start button each hold a busy flag while their
    work runs. A flag stuck past BUSY_STALL blocks all later work of its kind: clear it and say so."""
    deadline = Deadline(BUSY_STALL, monotonic)

    def check():
        sender = sender_of()
        if sender is not None and deadline.expired("sender", bool(getattr(sender, "busy", False))):
            sender.busy = False
            yield "W05", "Freed save sending, which had been busy for 10 minutes"
        reports = reports_of()
        if reports is not None and deadline.expired("reports", bool(getattr(reports, "sending", False))):
            reports.sending = False
            yield "W06", "Freed save reports to sharever.app, which had been busy for 10 minutes"
        web = web_of()
        starting = set(getattr(web, "starting", None) or ()) if web is not None else set()
        crew_busy = getattr(getattr(web, "ctx", None), "crew", None)
        crew_busy = getattr(crew_busy, "starting", None) is not None
        if deadline.expired("start", bool(starting) and not crew_busy, tuple(sorted(starting))):
            for world in starting:
                web.starting.discard(world)
            web.draw()
            yield "W07", "Turned a Start button back on that had said “Starting…” for 10 minutes"
    return check
