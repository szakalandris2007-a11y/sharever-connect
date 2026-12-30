"""Who plays in a world, and whether what Connect heard last still counts: decided here and nowhere else, so that Home,
Worlds, a world's page and Friends never say two different things.

- The number: from the PC the world runs on, which asks ARK itself. For a world running here that is this Connect;
  for one on another PC sharever.app passes it on ("players" in worlds/list; a site before 0093 doesn't have it).
- The names: here the ones ARK gives; elsewhere the friends sharever.app sees playing there. Somebody who is Invisible
  stays unnamed, and only counts.
- What isn't known is said as such or left out: never "Nobody playing" without an answer, never a number that is only
  the friends one happens to see.
- sharever.app's word is live only while it can be reached: after STALE seconds without an answer nobody is shown as
  online or playing, and no other PC's world as running."""

import uuid
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer

STALE = 150          # s; sharever.app itself counts a PC as online for two minutes after it was last heard
LOOK_MS = 5000       # how often the age of what sharever.app said is looked at
LIVE = ("running", "live", "stopping")
IDLE = ("draft", "not_started", "stopped", "starting", "preparing")   # nobody is in a world that isn't up


@dataclass(frozen=True)
class Playing:
    count: int | None = None      # None: not known
    names: tuple = ()             # the ones there is a name for

    def words(self, unknown=""):
        """"3 playing", "Nobody playing", "Anna playing" (the number isn't known), or ``unknown``."""
        if self.count is not None:
            return f"{self.count} playing" if self.count else "Nobody playing"
        return f"{listed(self.names)} playing" if self.names else unknown

    def who(self):
        """"Anna, Ben and 1 more" beside a number, or "" when there is no name for anybody."""
        if not self.count or not self.names:
            return ""
        return listed(self.names, self.count)


def listed(names, count=None):
    """At most two names, then how many more: a number, never a cut-off list."""
    count = max(count or 0, len(names))
    shown = tuple(names[:2])
    more = count - len(shown)
    if more:
        return f"{', '.join(shown)} and {more} more"
    return " and ".join(shown)


def world_uuid(value):
    """The world id as sharever.app writes it, from either spelling, or ""."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return ""


def stale(age):
    """``age``: seconds since sharever.app last answered, None before the first time."""
    return age is not None and age > STALE


def friends_in(ctx, world_id):
    """The friends sharever.app sees playing in this world now, by name."""
    feed = getattr(ctx, "friends", None)
    people = getattr(getattr(feed, "friends", None), "friends", None)
    if not isinstance(people, (list, tuple)) or not world_id:
        return ()
    return tuple(sorted((p.label for p in people if p.presence is not None and p.presence.online
                         and p.presence.activity == "playing" and p.presence.world_id == world_id), key=str.casefold))


def runs_here(ctx, world_id):
    """What this Connect knows of the world's run on this PC (hosting.evidence), or None: it doesn't run here."""
    evidence = getattr(getattr(ctx, "hosting", None), "evidence", None)
    if evidence is None or getattr(evidence, "process_running", None) is not True:
        return None
    running = str(getattr(evidence, "world", "") or "")
    if running != str(world_id) and (not world_uuid(running) or world_uuid(running) != world_uuid(world_id)):
        return None
    return evidence


def here(ctx, world_id):
    """Playing in the world that runs on this PC, or None: this one doesn't run here."""
    evidence = runs_here(ctx, world_id)
    if evidence is None:
        return None
    hosting = ctx.hosting
    count = getattr(evidence, "players", None)
    count = count if type(count) is int else None
    ask = getattr(getattr(hosting, "engine", None), "players_online", None)
    names = ask() if callable(ask) else None
    names = tuple(name for name in names if name) if isinstance(names, tuple) else ()
    return Playing(count, names if count is not None and len(names) <= count else ())


def playing(ctx, world_id, row=None, only_here=False):
    """Playing in one world. ``row``: its worlds/list row, which counts only while the world runs there;
    ``only_here``: no other PC can run it."""
    found = here(ctx, world_id)
    if found is not None:
        return found
    runs = getattr(getattr(getattr(ctx, "hosting", None), "evidence", None), "process_running", None)
    if only_here:   # not here, and nowhere else either; before Connect has looked, it doesn't know
        return Playing() if runs is None else Playing(0)
    if not isinstance(row, dict):
        return Playing()
    status = row.get("status")
    if status in IDLE or runs is False and row.get("hostIsThisDevice") and status in LIVE:
        return Playing(0)   # the second: it stopped here a moment ago, and sharever.app hasn't said so yet
    if status not in LIVE:
        return Playing()
    count, names = row.get("players"), friends_in(ctx, world_uuid(world_id))
    if type(count) is not int or count < 0:
        return Playing(None, names)
    return Playing(count, names if len(names) <= count else ())   # the PC that runs it asked ARK: its number counts


def seen(ctx):
    """What the pages say of friends, in one value: another one means they have to be drawn again."""
    people = getattr(getattr(getattr(ctx, "friends", None), "friends", None), "friends", None)
    return tuple((p.user_id, p.label, p.presence) for p in people) if isinstance(people, (list, tuple)) else ()


class Follow(QObject):
    """Home and a world's page say who plays too: they follow the friends' list, the list of worlds and the players
    here as they change, not their own clocks. And both lists are looked after while no page asks for them."""

    def __init__(self, window):
        super().__init__(window)
        from .views.common import HOME, HOSTING, WORLDS
        ctx, views = window.ctx, window.views
        self.ctx, self.home, self.page = ctx, views[HOME], views[HOSTING]
        self.web = getattr(views[WORLDS], "web", None)
        self.feed = getattr(ctx, "friends", None)
        self.told = seen(ctx)
        self.playing = None
        if self.feed is not None:
            self.feed.changed.connect(self.friends)
        if self.web is not None:
            self.web.changed.connect(self.worlds)
        if ctx.hosting is not None:
            ctx.hosting.changed.connect(self.players)
        self.timer = QTimer(self)
        self.timer.setInterval(LOOK_MS)
        self.timer.timeout.connect(self.look)
        self.timer.start()

    def draw_home(self):
        if self.home.isVisible():   # a hidden one draws itself when it is opened
            self.home.refresh()

    def worlds(self):
        self.draw_home()
        notifier = getattr(self.ctx, "notifier", None)
        if notifier is not None and self.web.answered_at is not None:   # before the first answer nothing is new
            notifier.check_others(self.web.worlds)

    def draw_page(self):
        from .views.world_overview import Overview
        for overview in self.page.findChildren(Overview) if self.page.isVisible() else ():
            overview.renew_people()

    def friends(self):
        now = seen(self.ctx)
        if now != self.told:
            self.told = now
            self.draw_home()
            self.draw_page()

    def players(self):
        evidence = self.ctx.hosting.evidence
        now = getattr(evidence, "world", None), getattr(evidence, "process_running", None), \
            getattr(evidence, "players", None), getattr(evidence, "people_change", None)
        if now != self.playing:
            self.playing = now
            self.draw_page()
        self.note_players(evidence)

    def note_players(self, evidence):
        """Everybody who plays in the world running here goes in "Played before", whatever page is open."""
        ask = getattr(self.ctx.hosting, "players_here", None)
        people = ask() if callable(ask) else None
        key = getattr(evidence, "world", None)
        if people is None or not key:
            return
        from .background import read_later
        from .views.world_page import player_history
        player_history().seen(key, people, write=lambda step: read_later(self, "who played", step, lambda _: None))

    def look(self):
        if self.web is not None:
            self.web.look()
        if callable(look := getattr(self.feed, "look", None)):
            look()


def follow(window):
    """Follow for this window (kept by it)."""
    window.who_plays = Follow(window)
    return window.who_plays
