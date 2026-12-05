"""Notifications: turn hosting and download changes into one notice per transition.

The Notifier compares each refresh with the previous one and speaks only when
something changed (a world became ready, a player joined, a save finished...).
Delivery is the window's choice: an in-app toast while Connect is in front,
otherwise a Windows notification from the tray icon.
"""

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, Signal

from .common import DIAGNOSTICS, HOSTING, NEWS, WORLDS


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
    lifetime: int = 5000


def players_word(count):
    return f"{count} online"


class Notifier(QObject):
    """Watches HostingView evidence and preparation state; emits Notes on transitions only."""

    noted = Signal(object)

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
        self.crew = None              # names announced as in your crew, None before the first look
        self.paths = {}               # (world, name) -> path, for connected members
        self.network_problem = None
        self.safe = False             # a handed-off world is with its new host: said once until it isn't
        self.copies = {}              # (transfer, direction) -> state at the last look
        hosting, prep = ctx.hosting, ctx.preparation
        if hosting is not None and ctx.view is not None:
            hosting.changed.connect(self.check)
            hosting.completed.connect(self.completed)
        if prep is not None:
            prep.changed.connect(self.check_preparation)
            self.preparing = prep.busy
        feed = getattr(ctx, "feed", None)
        if feed is not None:
            feed.changed.connect(self.check_news)
            self.check_news()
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
        view = self.ctx.view
        if view is None:
            return
        self.check_network(getattr(view.evidence, "network", None))
        self.check_handoff(view.evidence)
        self.check_transfers(view.evidence)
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
            return
        before, was_running, old_world, old_players = previous
        title = view.world_title() or "Your world"
        if before == "Starting" and word == "Hosting":
            self.emit(Note("ready", "Your world is ready", f"{title} is live. Your crew can join now.", "success",
                           "Join world", self.join, HOSTING))
        elif was_running is True and running is False:
            planned = self.stop_expected or self.saw_stopping or self.ctx.hosting.busy
            self.stop_expected = self.saw_stopping = False
            if not planned:
                message = view.evidence.message or "The server closed without being asked to."
                self.emit(Note("crashed", "Server stopped unexpectedly", message, "error", "View details",
                               lambda: self.ctx.open_view(DIAGNOSTICS), DIAGNOSTICS))
                return
        if word == "Needs attention" and before != "Needs attention" and running is not False:
            self.emit(Note("attention", f"{title} needs attention",
                           view.evidence.message or "Open Hosting for details.", "error", "View details",
                           lambda: self.ctx.open_view(HOSTING), HOSTING))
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
            return
        host = network.host
        if host is None:
            self.crew = None
        else:
            here = {member.name for member in host.members}
            connected = {member.name for member in host.members if member.state == "connected"}
            if self.crew is None:
                self.crew = set(connected)
            else:
                for name in sorted(connected - self.crew):
                    self.crew.add(name)
                    if self.ui.notify_players:
                        self.emit(Note("crew_joined", f"{name} joined your crew", "", "info", page=HOSTING))
                for name in sorted(self.crew - here):
                    self.crew.discard(name)
                    if self.ui.notify_players:
                        self.emit(Note("crew_left", f"{name} left your crew", "", "info", page=HOSTING))
        paths = {(world.world, member.name): member.path for world in network.worlds
                 for member in world.members if member.state == "connected" and member.path}
        for key, path in paths.items():
            if path == "relay" and self.paths.get(key) == "direct":
                self.emit(Note("relay", f"{key[1]} is on the relay now. Ping may be higher.", "", "info",
                               page=HOSTING))
        self.paths = paths
        problem = network.problem or next((world.problem for world in network.worlds if world.problem), "")
        before, self.network_problem = self.network_problem, problem
        if before is None or problem == before:
            return
        if problem:
            self.emit(Note("network_problem", "Sharever Network needs attention", problem, "warning",
                           "View details", lambda: self.ctx.open_view(HOSTING), HOSTING))
        else:
            self.emit(Note("network_ok", "Sharever Network is back to normal", "", "success", page=HOSTING))

    def check_handoff(self, evidence):
        """Once, when a world handed off from this PC has reached its new host."""
        safe = getattr(evidence, "safe_to_shutdown", False) is True
        if safe and not self.safe:
            self.emit(Note("safe_to_shutdown", "Your world is safe with your crew.", "You can turn off your PC.",
                           "success", page=HOSTING, lifetime=8000))
        self.safe = safe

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

    def check_news(self):
        """One "What's new" when a new release note arrives. The very first feed Connect sees is a baseline."""
        feed = self.ctx.feed
        new = feed.memory.remember(feed.feed.news_ids)
        releases = [item for item in feed.feed.news if item.id in new and item.tag == "release"]
        if releases:
            self.emit(Note("whats_new", "What’s new in Sharever", releases[0].title, "info", "Open News",
                           lambda: self.ctx.open_view(NEWS), NEWS, lifetime=8000))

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
        if was and not busy:
            if prep.ready and not prep.failed:
                self.emit(Note("files_ready", "Server files are ready", "This PC can host ARK worlds now.", "success",
                               "Start a world", lambda: self.ctx.open_view(WORLDS), WORLDS))
            elif prep.failed:
                self.emit(Note("files_failed", "Server files couldn’t be downloaded", prep.result, "error",
                               "View details", lambda: self.ctx.open_view(HOSTING), HOSTING))

    # Delivery --------------------------------------------------------------------------------
    def join(self):
        hosting = self.ctx.hosting
        if hosting is not None and hosting.evidence.join_target is not None:
            hosting.request_join()
        self.ctx.open_view(HOSTING)

    def emit(self, note):
        if not note.feedback and not self.ui.notifications:
            return
        self.noted.emit(note)
        self.deliver(note)
