"""Notifications: turn hosting and download changes into one notice per transition.

The Notifier compares each refresh with the previous one and speaks only when
something changed (a world became ready, a player joined, a save finished...).
Delivery is the window's choice: an in-app toast while Connect is in front,
otherwise a Windows notification from the tray icon.
"""

import re
import time
import uuid
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from ..ark_join import JoinStage
from ..ark_worlds import CHECK_TITLE
from .common import DIAGNOSTICS, HOME, HOSTING, SETTINGS, WORLDS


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
    more: tuple = ()              # a second button of the toast: ((text, run),)


# What Windows itself keeps of a tray notice (szInfoTitle and szInfo): it cuts the rest in the middle of a word, so a
# title is a few fixed words and every name goes in the body (the owner, 25 Dec: "… APÁ is on thi").
TITLE_MOST, BODY_MOST, NAME_MOST = 63, 255, 48


def cut_at_word(text, most):
    """``text`` in at most ``most`` of Windows' characters (an emoji is two), cut after a whole word, with "…"."""
    text = re.sub(r"[ \t\r\n]+", " ", str(text or "")).strip()   # a no-break space stays ("22 Dec")

    def size(words):
        return len(words.encode("utf-16-le", "surrogatepass")) // 2
    if size(text) <= most:
        return text
    kept = text
    while size(kept) > most - 1:
        kept = kept[:-1]
    if text[len(kept)] != " " and " " in kept[most // 2:]:   # one endless word is cut where it must be
        kept = kept[:kept.rindex(" ")]
    return kept.rstrip(" .,:;·-–") + "…"


def named(name):
    """A world's, crew's or player's name as a notice says it."""
    return cut_at_word(name, NAME_MOST)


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
CONDITIONS = ("network_problem", "attention", "crashed", "files_failed", "respawn")
# How joining a friend's world can end without the player in it. A PC that hosts nothing has no other place for it:
# the visit's card is gone with the visit. Leaving and Cancel (the player's own) say nothing.
JOIN_ENDS = (JoinStage.GAME_CLOSED, JoinStage.ARK_NOT_OPEN, JoinStage.NETWORK_UNAVAILABLE, JoinStage.STEAM_UNAVAILABLE,
             JoinStage.NO_LAN_PORT, JoinStage.CLIENT_NOT_FOUND, JoinStage.CLIENT_AWAY,
             JoinStage.CLIENT_INCOMPATIBLE,
             JoinStage.JOIN_UNCONFIRMED)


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
        self.lock_said = ""           # what a step in Connect waits for, as last said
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
        self.in_world = None          # the join that last got the player in
        self.join_end = None          # (join, stage) of the last join that ended without the player in
        self.others = None            # world id -> what it did on another PC at the last list, None before the first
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
            hosting.changed.connect(self.check_joined)
        rights = getattr(getattr(ctx, "social", None), "rights", None)
        if rights is not None:
            rights.connect(self.rights_in_ark)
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

    def check_others(self, worlds):
        """``worlds``: the list as Worlds shows it. One that somebody else starts, and one that then runs, is said on
        every page: until 0.5.6 nobody heard of it who didn't have Worlds open."""
        from .network import in_world
        from .web_worlds import RUNNING, STARTING, starts_here, where_line
        now, before = {}, self.others
        for world in worlds:
            key, status = str(world.get("worldId") or "").lower(), world.get("status")
            if status == "unknown":   # what it did when it was last known, so nothing is new when it is again
                now[key] = (before or {}).get(key, "")
                continue
            now[key] = "" if starts_here(world) or status not in RUNNING else \
                "starting" if status in STARTING else status
            if before is None or key not in before or now[key] == before[key] or in_world(self.ctx, key):
                continue
            where = " · ".join(filter(None, (named(world.get("name") or "It"), where_line({**world, "step": None}))))
            if now[key] == "starting":
                self.emit(Note("world_starting", "A world is starting", f"{where}. You can join as soon as it runs.",
                               "info", page=WORLDS))
            elif now[key] == "running":
                self.emit(Note("world_running", "A world is running", f"{where}. You can join now.", "success", "Join",
                               lambda k=key: self.join_other(k), WORLDS))
        if before is not None or now:
            self.others = now

    def join_other(self, world_id):
        """Join from the notice, as from the world's card; a moment too early it says so."""
        from .network import join_friend
        from .web_worlds import joinable
        world = joinable(self.ctx, world_id)
        if world is None or not join_friend(self.ctx, world):
            from .home_continue import open_world
            open_world(self.ctx, ("web", world_id))

    def check_lock(self):
        """A step the player asked for (an admin change, a backup put back) waits for another one, often a mod
        download: said once, or it looks as if nothing happens."""
        words = getattr(self.ctx.hosting, "lock_waiting", "")
        words = words if isinstance(words, str) else ""
        if words and words != self.lock_said:
            self.emit(Note("lock_waiting", "Not started yet", f"{words} Then it goes on by itself.", "info",
                           feedback=True))
        self.lock_said = words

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
        self.check_respawn(getattr(view.evidence, "respawn", None))
        self.check_join()
        self.check_lock()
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
            self.emit(Note("attention", "Your world needs attention",
                           f"{named(title)}: {view.evidence.message or 'open it for details.'}", "error", "View details",
                           lambda: self.go(HOSTING), HOSTING))
        elif before == "Needs attention" and word != "Needs attention":
            self.resolve("attention")
        if (running is True and was_running is True and world == old_world and players is not None
                and old_players is not None and players != old_players and self.ui.notify_players):
            joined = players > old_players
            self.emit(Note("players", f"A player {'joined' if joined else 'left'} · {players_word(players)}",
                           named(title), "info", page=HOSTING))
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
                self.emit(Note("relay", "Connected through the Sharever Relay",
                               f"{named(key[1])} uses a backup route now. Ping may be a bit higher.", "info",
                               page=HOSTING))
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
                self.emit(Note("crew_joined", "A friend is in your world", named(name), "info", page=HOSTING))
        for name in sorted(self.crew):
            if name in here:
                self.missing.pop(name, None)
                continue
            self.missing[name] = self.missing.get(name, 0) + 1
            if self.missing[name] >= LEAVE_READS:
                self.crew.discard(name)
                self.missing.pop(name, None)
                if self.ui.notify_players:
                    self.emit(Note("crew_left", "A friend left your world", named(name), "info", page=HOSTING))
        if self.missing:
            self.look_again_in(LEAVE_RECHECK)   # the next read, even when nothing else moves meanwhile

    def check_handoff(self, evidence):
        """Once, when a world handed off from this PC has reached its new host."""
        safe = getattr(evidence, "safe_to_shutdown", False) is True
        if safe and not self.safe:
            self.emit(Note("safe_to_shutdown", "Your world is safe with your crew.", "You can turn off your PC.",
                           "success", page=HOSTING, lifetime=8000))
        self.safe = safe

    def check_join(self):
        """Once, when joining a friend's world ended without the player in it: why, and what to do."""
        hosting = self.ctx.hosting
        stage, target = getattr(hosting, "join_stage", None), getattr(hosting, "join_target", None)
        if stage not in JOIN_ENDS or target is None or not target.remote:
            self.join_end = None
            return
        end = (getattr(hosting, "join_id", None), stage)
        if end == self.join_end:
            return
        self.join_end = end
        from .network import OpenArkDialog
        window = getattr(self.ctx, "window", None)
        if window is not None and any(box.isVisible() for box in window.findChildren(OpenArkDialog)):
            return   # that window says it already
        title = "Not sure you’re in" if stage is JoinStage.JOIN_UNCONFIRMED else "Couldn’t join"
        self.emit(Note("join_ended", title, f"{named(target.session)}: {stage.text(target)}", "warning", page=WORLDS, feedback=True, lifetime=12000))

    def check_joined(self):
        """Once per join that worked: SocialModel hears with which Steam account the player is in that world."""
        hosting, social = self.ctx.hosting, getattr(self.ctx, "social", None)
        target = getattr(hosting, "join_target", None)
        if (getattr(hosting, "join_stage", None) not in (JoinStage.CONNECTED, JoinStage.JOINED) or target is None
                or not callable(getattr(social, "joined_with", None))):
            return
        join = (getattr(hosting, "join_id", None), target.world)
        if join == self.in_world:
            return
        self.in_world = join
        try:
            world_id = str(uuid.UUID(str(target.world)))
        except ValueError:
            return   # a world of this PC only
        account = social.account()
        hosting.own_steam_id(lambda steam_id: social.joined_with(world_id, steam_id, target.session, account))

    def rights_in_ark(self, world_id, name, found, say):
        """Your right in ARK in a world: Connect gave the host your Steam account, needs it, or saw another one."""
        if not say:
            return
        name = name or "a world"
        people = lambda: self.open_people(world_id)   # noqa: E731
        if found == "given":
            self.emit(Note("ark_admin", "You’re an admin in ARK",
                           f"In {named(name)}, from its next start.", "success",
                           run=people, page=WORLDS))
        elif found == "missing":
            self.emit(Note("ark_admin", "You’re an admin in ARK",
                           f"In {named(name)}, once you have joined it. Or add your Steam account now.",
                           "info", "Add it now", people, WORLDS, lifetime=12000))
        elif found == "other":
            self.emit(Note("ark_admin", "You joined with another Steam account",
                           f"In {named(name)} you’re an admin in ARK with the one you used before.", "info", "Change it", people,
                           WORLDS, lifetime=12000))

    def open_people(self, world_id):
        """The People tab of this world."""
        from ..overlays import open_world
        window = getattr(self.ctx, "window", None)
        if window is None:
            return
        open_world(window, world_id)
        page = window.views[HOSTING]
        source = page.edit_source() if getattr(page, "card", None) is not None else None
        if source is not None and str(source[1].get("worldId") or "").lower() == str(world_id).lower():
            page.show_tab("people")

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
            handoff = getattr(self.ctx, "handoff", None)   # its name now; a step keeps the one it had then
            name = (handoff.world_name(world_id) if handoff is not None else "") or log.title(world_id) \
                or "your crew world"
            if last["step"] in ("confirmed", "ready"):
                self.handover_failed.pop(world_id, None)
            if last["step"] == "confirmed":
                self.emit(Note("handover_done", "Your crew has the newest save",
                               f"Any of you can now continue {named(name)}.",
                               "success", page=WORLDS))
            elif last["step"] == "ready":
                self.emit(Note("handover_received", "The newest save is here",
                               f"On this PC you can now start {named(name)}.", "success", page=WORLDS))
            elif last["step"] == "failed" and self.handover_failed.get(world_id) != last["detail"]:
                self.handover_failed[world_id] = last["detail"]
                self.emit(Note("handover_failed", "Copying the save stopped", f"{named(name)}: {last['detail']}", "warning",
                               page=WORLDS))
        self.handovers = seen

    respawn_said = None   # the countdown already announced: (run, turn, step)

    def check_respawn(self, respawn):
        """Once per countdown, when the first warning reached the game: the same two buttons as on Live."""
        phase = getattr(respawn, "phase", "")
        if phase == "saving":
            return
        if phase != "countdown":
            self.resolve("respawn")
            return
        said = (respawn.run, respawn.turn, respawn.step)
        if said == self.respawn_said:
            return
        self.respawn_said = said
        from .wild_respawn import LATER, SKIP
        hosting = self.ctx.hosting
        self.emit(Note("respawn", "Wild creatures respawn in 15 minutes", "Tamed creatures stay. Players got a "
                       "warning in the game.", "info", SKIP, lambda: hosting.ask_respawn("skip", respawn), HOSTING,
                       lifetime=15000, more=((LATER, lambda: hosting.ask_respawn("later", respawn)),)))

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
                self.emit(Note("copy_received", "World copy received", named(name), "success", page=HOSTING))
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
                self.emit(Note("saved", "World saved", "A checked copy is kept on this PC.", "success",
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
            if getattr(prep, "work", ""):
                self.stored_files(prep)
            elif getattr(prep, "checking", False):
                self.checked_files(prep)
            elif prep.ready and not prep.failed:
                self.emit(Note("files_ready", "Server files are ready", "This PC can host ARK worlds now.", "success",
                               "Start a world", lambda: self.ctx.open_view(WORLDS), WORLDS))
            elif prep.failed:
                self.emit(Note("files_failed", "Server files couldn’t be downloaded", prep.result, "error",
                               "View details", lambda: self.go(HOME, "ready"), HOME))

    def stored_files(self, prep):
        """The server files were moved or deleted (Settings, Server storage). A move the player cancelled is no news."""
        moved = prep.work == "move"
        there = lambda: self.go(SETTINGS, "setting:Server storage")   # noqa: E731
        if not prep.failed:
            self.emit(Note("files_moved", "Server files moved" if moved else "Server files deleted",
                           " ".join(part for part in (
                               f"Everything is in {prep.jobs.root} now. Windows may ask about the firewall at the next "
                               "start." if moved else "Your worlds and their saves are still here.", prep.result) if part),
                           "success", page=SETTINGS))
        elif not prep.jobs.cancel.is_set():
            self.emit(Note("files_failed", "The server files weren’t moved" if moved else
                           "Not all server files were deleted", prep.result, "error", "View details", there, SETTINGS))

    def checked_files(self, prep):
        """Check server files ended. Its own Cancel is no news while the files still work."""
        there = lambda: self.go(SETTINGS, f"setting:{CHECK_TITLE}")   # noqa: E731
        if not prep.failed:
            self.emit(Note("files_ready", "Server files checked", prep.result, "success", page=SETTINGS))
        elif not (prep.ready and prep.jobs.cancel.is_set()):
            self.emit(Note("files_failed", "The server files check didn’t finish", prep.result, "error",
                           "View details", there, SETTINGS))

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
