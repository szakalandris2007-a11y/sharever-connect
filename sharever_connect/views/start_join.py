"""Start and join (0.5.6): one press starts a world and joins it once it can be joined.

Nothing new happens by itself: the press is the player's, and what follows is exactly the Join button's own steps
(mods.join_own for a world of this PC, network.join_friend for one on another PC), with their questions. The wish is
dropped when the start fails, is cancelled or takes too long, so ARK never opens long after."""

import logging
import time

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger(__name__)

WORDS = "Start and join"
WAITS = "You join as soon as it’s ready."
CHECK_MS = 1500
QUIET_S = 60          # no sign of a start for this long: it ended, or never began
LONGEST_S = 45 * 60


def can_play(ctx):
    """False only when this PC surely has no ARK to join with (a PC that only hosts)."""
    prep = getattr(ctx, "preparation", None)
    try:
        return prep is None or prep.client_found() is not False
    except Exception:   # noqa: BLE001 - unknown isn't a no
        return True


def words_for(ctx, text):
    """The start button's words: Start becomes Start and join where this PC can play."""
    return WORDS if text == "Start" and can_play(ctx) else text


class StartAndJoin(QObject):
    """One wish at a time: ``arm(key)`` when Start and join is pressed; ``key`` is a World's key (32 hex digits for a
    sharever.app world)."""

    changed = Signal()

    def __init__(self, worlds, now=time.monotonic):
        super().__init__(worlds)
        self.worlds, self.ctx, self.now = worlds, worlds.ctx, now
        self.key = ""
        self.since = self.last_sign = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(CHECK_MS)
        self.timer.timeout.connect(self.check)

    def arm(self, key):
        self.key = str(key or "")
        self.since = self.last_sign = self.now()
        if self.key:
            log.info("Start and join: waits for the world to be ready (code J20)")
            self.timer.start()
        self.changed.emit()

    def drop(self, why=""):
        if self.key:
            log.info("Start and join: dropped (%s) (code J21)", why or "asked")
        self.key = ""
        self.timer.stop()
        self.changed.emit()

    def waits(self, key):
        return bool(self.key) and self.key == key

    def check(self):
        if not self.key:
            self.timer.stop()
            return
        key, now = self.key, self.now()
        if now - self.since > LONGEST_S:
            return self.drop("took too long")
        if self.worlds.ended_here(key):
            return self.drop("the start ended")
        hosting = self.ctx.hosting
        view = getattr(self.ctx, "view", None)
        evidence = getattr(view, "evidence", None)
        if view is not None and view.running and getattr(evidence, "world", None) == key:
            self.last_sign = now
            if view.status()[0] == "Needs attention":
                return self.drop("the world needs attention")
            if evidence.join_target is not None and not hosting.busy and not hosting.joining:
                self.drop("ready")
                from .mods import join_own
                join_own(self.ctx)
            return None
        if self.worlds.starting_key() == key:
            self.last_sign = now
            return None
        web = next((world for world_id, world in self.worlds.web.by_id().items()
                    if world_id.replace("-", "") == key), None)
        status = (web or {}).get("status")
        if status == "running" and not web.get("hostIsThisDevice"):   # another PC was first, so it runs there
            from .web_worlds import joinable
            crew = joinable(self.ctx, web.get("worldId"))
            self.last_sign = now
            if crew is not None:
                self.drop("ready")
                from .network import join_friend
                join_friend(self.ctx, crew)
            return None
        if status in ("starting", "preparing"):
            self.last_sign = now
        elif now - self.last_sign > QUIET_S:
            self.drop("nothing starts")
        return None
