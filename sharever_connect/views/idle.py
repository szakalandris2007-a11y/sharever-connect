"""Idle tracking: how long a running world has had nobody playing.

Built from player-count transitions in the hosting evidence. Nothing counts while ARK is open on
this PC or a friend's PC is connected: loading many mods can take longer than the whole wait, and
the server still says 0 players then (24 Dec). Afterwards the full time starts again. Durations use a
monotonic clock; the start is also kept as wall-clock time in UiState so that a
restart of Connect while the same world keeps running continues the count.
"""

import time

from PySide6.QtCore import QObject, QTimer, Signal

from ..ark_hosting import Phase

LIVE = (Phase.READY, Phase.PLAYING)


class IdleTracker(QObject):
    changed = Signal()

    def __init__(self, ctx, ui, parent=None, *, clock=time.monotonic, wall=time.time):
        super().__init__(parent)
        self.ctx = ctx
        self.ui = ui
        self.clock = clock
        self.wall = wall
        self.since = None    # monotonic time the player count went to 0
        self.world = None    # (world, when its run began)
        if ctx.hosting is not None:
            ctx.hosting.changed.connect(self.observe)
        self.observe()

    def idle_seconds(self):
        """Seconds with nobody playing on the running world, or None when it isn't idle (or unknown)."""
        return None if self.since is None else max(0.0, self.clock() - self.since)

    def observe(self, *_):
        hosting = self.ctx.hosting
        if hosting is None:
            return
        evidence = hosting.evidence
        if evidence.process_running is None:
            return  # still checking: keep what we know
        if evidence.process_running is not True or evidence.phase not in LIVE + (Phase.SAVING,):
            self._set(None, None)
            return
        players = evidence.players
        if not isinstance(players, int):
            return  # the server hasn't answered yet; don't start or reset the count on a guess
        ark = getattr(hosting, "ark_may_be_open", False)
        if ark is None:
            return  # not looked yet
        if players > 0 or ark or getattr(hosting, "friend_here", False):
            self._set(None, None)
        elif self.since is None or self.world != (evidence.world, evidence.started_at):
            self._start(evidence.world, evidence.started_at)

    def _start(self, world, run):
        stored = self.ui.idle_since
        now_wall = self.wall()
        if (self.ui.idle_world == world and stored is not None and 0 <= now_wall - stored < 7 * 86400
                and stored >= (run or 0)):   # never the wait of an older run
            # Connect restarted while this world kept running empty: carry on from the saved start.
            self.since = self.clock() - (now_wall - stored)
        else:
            self.since = self.clock()
            stored = now_wall
        self.world = (world, run)
        self.ui.set(idle_world=world, idle_since=stored)
        self.changed.emit()

    def snooze(self):
        """Start the count again from now (the player chose to keep the world running)."""
        if self.since is not None:
            self.since = self.clock()
            self.ui.set(idle_since=self.wall())
            self.changed.emit()

    def _set(self, since, world):
        if self.since is None and since is None:
            if self.ui.idle_world is not None:
                self.ui.set(idle_world=None, idle_since=None)
            return
        self.since, self.world = since, world
        self.ui.set(idle_world=None, idle_since=None)
        self.changed.emit()


WARN_BEFORE = 120  # seconds of warning before an automatic stop


class AutoStop(QObject):
    """Saves and stops a world nobody has played for the chosen time.

    Uses the one Save and stop path (HostingJobs.save(stop=True)): the world is always
    saved first and never killed. If that save fails the world keeps running and the
    Notifier reports it. A warning comes WARN_BEFORE seconds ahead with "Keep running".
    """

    CHECK_MS = 15_000

    def __init__(self, ctx, ui, tracker, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.ui = ui
        self.tracker = tracker
        self.warned = False
        self.stopping = False
        self.timer = QTimer(self)
        self.timer.setInterval(self.CHECK_MS)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        tracker.changed.connect(self.check)
        if ctx.hosting is not None:
            ctx.hosting.completed.connect(self.completed)

    @property
    def limit(self):
        return self.ui.auto_stop_minutes * 60

    def tick(self):
        self.tracker.observe()   # a friend who left goes by the clock: nothing else may move then
        self.check()

    def check(self):
        idle = self.tracker.idle_seconds()
        if not self.ui.auto_stop or idle is None:
            self.warned = False
            return
        if idle >= self.limit:
            self.stop()
        elif idle >= self.limit - WARN_BEFORE and not self.warned:
            self.warned = True
            self.warn()
        elif idle < self.limit - WARN_BEFORE:
            self.warned = False

    def warn(self):
        notifier = self.ctx.notifier
        if notifier is None:
            return
        from .common import HOSTING
        from .notify import Note, named
        from .shutdown import enabled
        if enabled(self.ui):
            heading, body = "Stopping in 2 minutes, then this PC shuts down", "Nobody is playing."
        else:
            title = self.ctx.view.world_title() if self.ctx.view is not None else ""
            heading, body = "Nobody’s playing. Stopping in 2 minutes", f"Connect saves {named(title) or 'the world'} and stops it."
        notifier.emit(Note("idle_warning", heading, body, "warning", "Keep running",
                           self.keep_running, HOSTING, lifetime=20_000))

    def keep_running(self):
        self.warned = False
        self.tracker.snooze()

    def stop(self):
        view, hosting = self.ctx.view, self.ctx.hosting
        if self.stopping or view is None or hosting is None or hosting.busy or not view.can_control():
            return
        from .common import save_and_stop
        self.stopping = bool(save_and_stop(self.ctx))

    def completed(self, worlds, error, action):
        if not (self.stopping and action):
            return
        self.stopping = False
        self.warned = False
        if error:
            # The save failed, so the world is still running: wait a full period before trying again.
            self.tracker.snooze()
