"""How long a world has been running, on its state pill: "Running · 2 h 14 min" on its card's picture, on its page and
on Home. The same time everywhere: since ARK's server was started, on whichever PC that is.

- A world running here: when this Connect started it.
- One on another PC: what that PC told sharever.app ("runningSince" in worlds/list). A site that doesn't say it, or
  doesn't know it, leaves just "Running": never a guess."""

import time
from datetime import datetime

from PySide6.QtCore import QTimer

from .. import who_plays
from ..components import Pill, plain_tip
from ..crew_hosting import saved_stamp
from .live_parts import spent

MINUTE = 60
EARLY_MS = 200   # a coarse timer may ring a little early: look just after the minute


def since(ctx, source):
    """When the world of a card's ``source`` was started (this PC's clock, seconds), or None while that isn't known."""
    kind, world = source
    evidence = who_plays.runs_here(ctx, world.get("worldId") if kind == "web" else world.key)
    if evidence is not None:
        return getattr(evidence, "started_at", None)
    if kind != "web" or world.get("hostIsThisDevice"):   # it began or ended here a moment ago
        return None
    said = saved_stamp(world.get("runningSince"))
    ahead = getattr(getattr(getattr(ctx, "device", None), "session", None), "clock_ahead", 0)
    return said + ahead if said is not None else None


def words(label, started, now=None):
    """"Running · 2 h 14 min"; only ``label`` in the first minute and while the start isn't known."""
    gone = (time.time() if now is None else now) - started if started else 0
    return f"{label} · {spent(gone)}" if gone >= MINUTE else label


class RunPill(Pill):
    """A state pill that can say how long. It follows the time by itself, once a minute and only while on screen."""

    def __init__(self, text="", tone="neutral"):
        self.label, self.started = text, None
        super().__init__(text, tone)
        self.turn = QTimer(self)
        self.turn.setSingleShot(True)
        self.turn.timeout.connect(self.look)

    def set(self, text, tone):
        """A state without a time."""
        if self.started is not None:
            self.started = None
            self.turn.stop()
            self.setToolTip("")
        super().set(text, tone)

    def run(self, label, tone, started):
        """``label`` with how long it has been so; ``started`` None: not known, only the label."""
        if not started:
            self.set(label, tone)
            return
        self.label, self.started = label, started
        if self._shown[1] != tone:
            super().set(words(label, started), tone)
        self.look()

    def look(self):
        """The time as it is now. Only the words change: a minute gone by restyles nothing."""
        from .worlds import when_text
        now = time.time()
        text = words(self.label, self.started, now)
        if text != self.text.text():
            self._shown = (text, self._shown[1])
            self.text.setText(text)
            self.setAccessibleName(f"Status: {text}")
        self.setToolTip(plain_tip(f"Running since {when_text(self.started)}"))
        if self.isVisible():
            self.turn.start(int((MINUTE - (now - self.started) % MINUTE) * 1000) + EARLY_MS)

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        if self.started:
            self.look()   # also right after a longer time away

    def hideEvent(self, event):   # noqa: N802
        super().hideEvent(event)
        self.turn.stop()
