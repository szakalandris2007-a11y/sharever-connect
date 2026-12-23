"""Notifications: turn hosting and download changes into one notice per transition.

The Notifier compares each refresh with the previous one and speaks only when
something changed (a world became ready, a player joined, a save finished...).
Delivery is the window's choice: an in-app toast while Connect is in front,
otherwise a Windows notification from the tray icon.
"""

import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from .common import DIAGNOSTICS, HOME, HOSTING, WORLDS


@dataclass(frozen=True)
class Note:
    kind: str
    title: str
    body: str = ""
    tone: str = "info"            # success, info, warning, error
    action: str = ""              # button text, "" for none
    run: Callable | None = None   # what the button (or clicking the Windows notice) does
    page: int | None = None       # page to show when the Windows notice is clicked
    feedback: bool = False        # direct answer to the player's own button press
    lifetime: int | None = None   # None: 6 s, or 3 s for a short confirmation (no line, no button)


START_GRACE = 180     # seconds after a world is up while Sharever Network problems aren't announced
PROBLEM_GRACE = 45    # a network problem must last this long before it's announced
GUEST_GRACE = 180     # ... or this long while sharever.app hasn't let this PC into a friend's world yet
GUEST_WAIT = ("forbidden", "not_running", "world_not_running", "not_announced")   # a friend's world that is still starting
GUEST_QUIET = ("not_running", "world_not_running", "not_announced")   # ... says so on Join itself, never in a notice
LEAVE_READS = 2       # a member must be gone in this many reads in a row before "left your world"
LEAVE_RECHECK = 3     # seconds until the next read of a member gone from one (a bit more than a hosting poll)
WAKE_MARGIN = 1       # seconds after a grace ends that the Notifier looks again by itself
# Notices about a condition, not an event (21 Dec, the owner: a "Sign in again" warning stayed 31 minutes after he
# had signed in): the bell marks them resolved once the condition is gone, and drops their button.
CONDITIONS = ("network_problem", "attention", "crashed", "files_failed")


def network_fix(problem):
    """Where a Sharever Network problem gets fixed: ("signin", None) to sign in again, else (page, target) for
    Window.take_me_there."""
    from ..network_link import PROBLEMS
    if problem == PROBLEMS["unauthorized"]:
        return "signin", None
    if problem in (PROBLEMS["start"], PROBLEMS["netd"], PROBLEMS["key_in_use"]):
        return DIAGNOSTICS, "diagnostics"
    if problem in (PROBLEMS["forbidden"], PROBLEMS["not_running"]):
        return WORLDS, None
    return HOSTING, None


def players_word(count):
    return f"{count} online"


class Notifier(QObject):
    """Watches HostingView evidence and preparation state; emits Notes on transitions only."""

    noted = Signal(object)
    resolved = Signal(str)   # a CONDITIONS kind whose condition is gone

    def __init__(self, ctx, ui, deliver=lambda note: None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.ui = ui
        self.deliver = deliver
        self.previous = None          # (word, running, world, players)
        self.stop_expected = False
        self.saving = False
        self.preparing = None
        self.saw_stopping = False
        self.crew = None              # names connected to the world you host, None before the first look
        self.missing = {}             # name -> reads in a row it's been gone from the world you host
        self.announced = None         # world whose "Your world is ready" was said in this run
        self.started_at = None        # clock time this PC's world first became joinable in this run
        self.problem_since = None     # clock time the current network problem first showed up
        self.problem_said = False     # whether that problem was announced
        self.clock = time.monotonic
        self.paths = {}               # (world, name) -> path, for connected members
        self.network_problem = None
        self.safe = False             # a handed-off world is with its new host: said once until it isn't
        self.copies = {}              # (transfer, direction) -> state at the last look
        self.handovers = None         # world id -> (step, time) of its save handover's last step at the last look
        self.handover_failed = {}     # world id -> the failure last announced: a retry failing alike stays quiet
        # Hosting's ``changed`` comes only when something moved (build23), so a condition that lasts unchanged
        # past its grace would never be looked at again: one single-shot timer, aimed at the next moment a
        # notice may be due, looks again then. Stopped as soon as nothing is waiting; never repeating.
        self.wants = []
        self.wake = QTimer(self)
        self.wake.setSingleShot(True)
        self.wake.timeout.connect(self.check)
        hosting, prep = ctx.hosting, ctx.preparation
        if hosting is not None and ctx.view is not None:
            hosting.changed.connect(self.check)
            hosting.completed.connect(self.completed)
        if prep is not None:
            prep.changed.connect(self.check_preparation)
            self.preparing = prep.busy
        self.check()

    # Player intent ---------------------------------------------------------------------------
    def expect_stop(self):
        """Save and stop (or End server) was asked for: the stop that follows is not a surprise."""
        self.stop_expected = True

    def save_requested(self):
        """Save now was pressed. Says "Saving…" now and the result when the job finishes."""
        if self.saving:
            return
        self.saving = True
        self.emit(Note("saving", "Saving…", "Saving the world to this PC.", "info", feedback=True, lifetime=2500))

    # Transitions -----------------------------------------------------------------------------
    def snapshot(self):
        view = self.ctx.view
        word = view.status()[0]
        evidence = view.evidence
        players = evidence.players if view.running and isinstance(evidence.players, int) else None
        return word, evidence.process_running, evidence.world, players

    def check(self, *_):
        self.wants = []
        try:
            self._check()
        finally:
            self._arm()

    def look_again_in(self, seconds):
        """Look again in ``seconds`` (the earliest of what this check asked for wins)."""
        self.wants.append(max(0.0, float(seconds)))

    def _arm(self):
        wants, self.wants = self.wants, []
        try:
            if wants:
                self.wake.start(max(0, round(min(wants) * 1000)))
            else:
                self.wake.stop()
        except RuntimeError:   # gone while closing
            pass

    def _check(self):
        view = self.ctx.view
        if view is None:
            return
        word, running = view.status()[0], view.evidence.process_running
        if running is True and word == "Hosting" and self.started_at is None:
            self.started_at = self.clock()
        elif running is False:
            self.started_at = None
            self.announced = None    # the next run may say it again
        self.check_network(getattr(view.evidence, "network", None))
        self.check_handoff(view.evidence)
        self.check_transfers(view.evidence)
        self.check_handover()
        current = self.snapshot()
        previous, self.previous = self.previous, current
        word, running, world, players = current
        if word == "Stopping" or word == "Saving" and self.stop_expected:
            self.saw_stopping = True
        if players:
            if not self.ui.invited and word == "Hosting":
                self.ui.set(invited=True)
        if running is True and not self.ui.hosted:
            self.ui.set(hosted=True)
        if previous is None:
            if running is True and word == "Hosting":
                self.announced = world   # already live when Connect (re)started: nothing new to say
            return
        before, was_running, old_world, old_players = previous
        title = view.world_title() or "Your world"
        if before == "Starting" and word == "Hosting" and self.announced != world:
            # Once per run: a world that dips back to "Starting" for a moment (its server answers slowly)
            # and comes back isn't announced again.
            self.announced = world
            from .state import live_line
            line = live_line(self.ctx)
            text = f"{title} is live. " + ("Friends can join now." if line == "Friends can join." else line)
            self.emit(Note("ready", "Your world is ready", text, "success",
                           "Join world", self.join, HOSTING))
        elif was_running is True and running is False:
            planned = self.stop_expected or self.saw_stopping or self.ctx.hosting.busy
            self.stop_expected = self.saw_stopping = False
            if not planned:
                message = view.evidence.message or "The ARK server closed by itself."
                self.emit(Note("crashed", "Server stopped unexpectedly", message, "error", "View details",
                               lambda: self.go(DIAGNOSTICS, "diagnostics"), DIAGNOSTICS))
                return
        if running is True and was_running is not True:
            self.resolve("crashed")   # running again
        if word == "Needs attention" and before != "Needs attention" and running is not False:
            self.emit(Note("attention", f"{title} needs attention",
                           view.evidence.message or "Open the world for details.", "error", "View details",
                           lambda: self.go(HOSTING), HOSTING))
        elif before == "Needs attention" and word != "Needs attention":
            self.resolve("attention")
        if (running is True and was_running is True and world == old_world and players is not None
                and old_players is not None and players != old_players and self.ui.notify_players):
            joined = players > old_players
            self.emit(Note("players", f"A player {'joined' if joined else 'left'} · {players_word(players)}",
                           title, "info", page=HOSTING))
        if running is not True:
            self.stop_expected = self.stop_expected and running is None

    def check_network(self, network):
        """Crew joins and leaves, a fall back to the relay, a network problem appearing or clearing."""
        if network is None:
            self.crew, self.paths, self.network_problem = None, {}, None
            if self.problem_said:   # Sharever Network is off now (signed out, nothing to carry): not a problem
                self.problem_said = False
                self.resolve("network_problem")
            return
        self.check_members(network)
        paths = {(world.world, member.name): member.path for world in network.worlds
                 for member in world.members if member.state == "connected" and member.path}
        for key, path in paths.items():
            if path == "relay" and self.paths.get(key) == "direct":
                self.emit(Note("relay", f"{key[1]} is connected through the Sharever Relay, a backup route through "
                                        "Sharever’s servers. Ping may be a bit higher.", "", "info", page=HOSTING))
        self.paths = paths
        problem = network.problem or next((world.problem for world in network.worlds if world.problem), "")
        before, self.network_problem = self.network_problem, problem
        now = self.clock()
        if not problem:
            self.problem_since = None
            if self.problem_said:
                self.problem_said = False
                self.resolve("network_problem")
                self.emit(Note("network_ok", "Sharever Network is back to normal", "", "success", page=HOSTING))
            return
        if before is None:
            return   # already there when Connect started: Hosting shows it, no notice
        if self.problem_since is None or problem != before:
            self.problem_since = now
        troubled = [world for world in network.worlds if world.problem]
        # The network's own problem repeats its first world's; only one of its own (netd down) is network-wide.
        wide = bool(network.problem) and all(world.problem != network.problem for world in network.worlds)
        if not wide and troubled and all(
                getattr(world, "role", "") == "guest" and getattr(world, "backend_error", None) in GUEST_QUIET
                for world in troubled):
            return   # a friend's world that isn't running yet: the Join card shows the wait, no notice
        joining = (not wide and troubled and all(
            getattr(world, "role", "") == "guest" and getattr(world, "backend_error", None) in GUEST_WAIT
            for world in troubled))
        # Joining a friend's world while its host still starts it: sharever.app refuses this PC for a while.
        grace = GUEST_GRACE if joining else PROBLEM_GRACE
        if self.problem_said or self.settling(now) or now - self.problem_since < grace:
            # A world that's still starting isn't reachable yet, and short hiccups fix themselves: only a
            # problem that lasts gets a notice.
            if not self.problem_said:
                due = self.problem_since + grace
                if self.started_at is not None:
                    due = max(due, self.started_at + START_GRACE)
                if due > now:   # a world still starting: its own change to Hosting looks again
                    self.look_again_in(due - now + WAKE_MARGIN)
            return
        self.problem_said = True
        page, spot = network_fix(problem)
        self.emit(Note("network_problem", "Sharever Network needs attention", problem, "warning",
                       "Sign in" if page == "signin" else "View details", lambda: self.go(page, spot),
                       HOME if page == "signin" else page))

    def settling(self, now):
        """True while this PC's world is starting, or for START_GRACE seconds after it became joinable."""
        view = self.ctx.view
        word = view.status()[0] if view is not None else ""
        if word in ("Preparing", "Starting"):
            return True
        return self.started_at is not None and now - self.started_at < START_GRACE

    def check_members(self, network):
        """Friends connecting to and leaving the world this PC hosts, through Sharever Network.

        This is about who is connected right now, not crew membership. A friend counts as gone only after
        LEAVE_READS reads in a row without them, and nothing is said while the world stops (everyone drops
        then) or while Sharever Network itself has a problem (its member list can't be trusted then)."""
        host = network.host
        view = self.ctx.view
        word = view.status()[0] if view is not None else ""
        if host is None or word in ("Saving", "Stopping", "Stopped") or self.stop_expected:
            self.crew, self.missing = None, {}
            return
        if getattr(network, "state", "") in ("error", "restarting") or network.problem or host.problem:
            return   # keep what we knew; say nothing until the list is trustworthy again
        here = {member.name for member in host.members}
        connected = {member.name for member in host.members if member.state == "connected"}
        if self.crew is None:
            self.crew, self.missing = set(connected), {}
            return
        for name in sorted(connected - self.crew):
            self.crew.add(name)
            if self.ui.notify_players:
                self.emit(Note("crew_joined", f"{name} connected to your world", "", "info", page=HOSTING))
        for name in sorted(self.crew):
            if name in here:
                self.missing.pop(name, None)
                continue
            self.missing[name] = self.missing.get(name, 0) + 1
            if self.missing[name] >= LEAVE_READS:
                self.crew.discard(name)
                self.missing.pop(name, None)
                if self.ui.notify_players:
                    self.emit(Note("crew_left", f"{name} left your world", "", "info", page=HOSTING))
        if self.missing:
            self.look_again_in(LEAVE_RECHECK)   # the next read, even when nothing else moves meanwhile

    def check_handoff(self, evidence):
        """Once, when a world handed off from this PC has reached its new host."""
        safe = getattr(evidence, "safe_to_shutdown", False) is True
        if safe and not self.safe:
            self.emit(Note("safe_to_shutdown", "Your world is safe with your crew.", "You can turn off your PC.",
                           "success", page=HOSTING, lifetime=8000))
        self.safe = safe

    def check_handover(self):
        """A crew world's save copy (Save copies) finished or stopped, on the host or on this crew PC. Steps that were
        already there when Connect started aren't announced again."""
        log = getattr(getattr(self.ctx, "crew", None), "log", None)
        if log is None:
            return
        seen = {}
        for world_id in list(log.worlds):
            last = log.last(world_id)
            if last is None:
                continue
            seen[world_id] = (last["step"], last["at"])
            if self.handovers is None or self.handovers.get(world_id) == seen[world_id]:
                continue
            name = log.title(world_id) or "your crew world"
            if last["step"] in ("confirmed", "ready"):
                self.handover_failed.pop(world_id, None)
            if last["step"] == "confirmed":
                self.emit(Note("handover_done", f"Your crew has the latest save of {name}",
                               "A crew PC received and verified it. Any of you can continue the world now.",
                               "success", page=WORLDS))
            elif last["step"] == "ready":
                self.emit(Note("handover_received", f"The latest save of {name} is on this PC",
                               "Received and verified. You can start the world here.", "success", page=WORLDS))
            elif last["step"] == "failed" and self.handover_failed.get(world_id) != last["detail"]:
                self.handover_failed[world_id] = last["detail"]
                self.emit(Note("handover_failed", f"Copying the save of {name} stopped", last["detail"], "warning",
                               page=WORLDS))
        self.handovers = seen

    def check_transfers(self, evidence):
        """One "World copy received" when a receive finishes, one "World copy failed" when a copy fails.

        Only copies Connect saw under way are announced: one already finished when it first shows up
        (after a restart, say) says nothing. A copy that moves again may be announced again."""
        items = [item for item in getattr(evidence, "transfers", None) or () if isinstance(item, dict)]
        seen = {}
        for item in items:
            key = (item.get("transfer"), item.get("direction"))
            state = item.get("state")
            seen[key] = state
            if state not in ("done", "failed"):
                continue
            if self.copies.get(key) in (None, "done", "failed"):
                continue
            if state == "failed":
                error = item.get("error") if isinstance(item.get("error"), str) else ""
                self.emit(Note("copy_failed", "World copy failed", error, "error", "View details",
                               lambda: self.ctx.open_view(HOSTING), HOSTING))
            elif key[1] == "receive":
                handoff = getattr(self.ctx, "handoff", None)
                name = handoff.world_name(item.get("world")) if handoff is not None else ""
                self.emit(Note("copy_received", "World copy received", name, "success", page=HOSTING))
        self.copies = seen

    def completed(self, worlds, error, action):
        if not action:
            return
        if self.saving:
            self.saving = False
            if error:
                self.emit(Note("save_failed", "Couldn’t save the world", error, "error", "View details",
                               lambda: self.ctx.open_view(HOSTING), HOSTING))
            else:
                self.emit(Note("saved", "World saved", "A verified copy is kept on this PC.", "success",
                               page=HOSTING, feedback=True))
        elif error and self.stop_expected:
            self.stop_expected = False
            self.emit(Note("stop_failed", "Couldn’t save and stop", f"The world keeps running. {error}", "error",
                           "View details", lambda: self.ctx.open_view(HOSTING), HOSTING))
        elif error:
            self.emit(Note("failed", "Something went wrong", error, "error", "View details",
                           lambda: self.ctx.open_view(HOSTING), HOSTING))

    def check_preparation(self):
        prep = self.ctx.preparation
        busy = prep.busy
        was, self.preparing = self.preparing, busy
        if prep.ready and not prep.failed:
            self.resolve("files_failed")
        if was and not busy:
            if prep.ready and not prep.failed:
                self.emit(Note("files_ready", "Server files are ready", "This PC can host ARK worlds now.", "success",
                               "Start a world", lambda: self.ctx.open_view(WORLDS), WORLDS))
            elif prep.failed:
                self.emit(Note("files_failed", "Server files couldn’t be downloaded", prep.result, "error",
                               "View details", lambda: self.go(HOME, "ready"), HOME))

    # Delivery --------------------------------------------------------------------------------
    def join(self):
        hosting = self.ctx.hosting
        from .mods import join_own
        if hosting is not None and hosting.evidence.join_target is not None and not join_own(self.ctx):
            return
        self.ctx.open_view(HOSTING)

    def go(self, page, target=None):
        """Open where a notice's problem gets fixed: the sign-in screen, or a page with its control lit."""
        window = getattr(self.ctx, "window", None)
        if page == "signin":
            device = getattr(self.ctx, "device", None)
            state = getattr(getattr(getattr(device, "connection", None), "state", None), "name", "")
            if window is not None and hasattr(window, "show_signin") and state in ("NOT_CONNECTED", "RECONNECT", ""):
                return window.show_signin()
            page, target = HOME, "ready"   # already signed in again: Home's status says the rest
        if window is not None and hasattr(window, "take_me_there") and target:
            return window.take_me_there(page, target)
        return self.ctx.open_view(page)

    def resolve(self, kind):
        """``kind``'s condition is gone: the bell marks its notices resolved."""
        if kind in self.__dict__.setdefault("open_conditions", set()):
            self.open_conditions.discard(kind)
            self.resolved.emit(kind)

    def emit(self, note):
        if not note.feedback and not self.ui.notifications:
            return
        if note.kind in CONDITIONS:
            self.__dict__.setdefault("open_conditions", set()).add(note.kind)
        self.noted.emit(note)
        self.deliver(note)
