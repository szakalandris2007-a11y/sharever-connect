"""Home's way back into play (0.5.6), under the welcome: the world played last with one button, and the friends who
play right now. Someone who has never played doesn't get it."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .. import who_plays, world_state
from ..components import OneLine, SpillRow, button, card, divider, plain_tip, set_shown
from ..painting import ends_painters
from .common import WORLDS
from .run_pill import RunPill, since
from .start_join import words_for
from .state import ago, map_name
from .undo import hidden, world_ref
from .world_tabs import facts_for
from .worlds import FactTile

THUMB = (124, 70)
PLAYING = 3


def worlds_of(ctx):
    """[(key, title, map, source)] of the worlds on Worlds: this PC's first, then the rest of sharever.app's."""
    hosting = getattr(ctx, "hosting", None)
    view = worlds_view(ctx)
    found, seen = [], set()
    for world in tuple(getattr(hosting, "worlds", None) or ()):
        if hidden(ctx, world_ref(world.key)):
            continue   # just deleted: it waits for its Undo
        found.append((("local", world.key), world.title, world.map, ("local", world)))
        seen.add(world.key)
    for world in (getattr(getattr(view, "web", None), "worlds", None) or ()):
        key = str(world.get("worldId") or "")
        if key and key.replace("-", "").lower() not in seen and not hidden(ctx, world_ref(key)):
            found.append((("web", key), world.get("name") or "World", world.get("mapId") or "", ("web", world)))
    return found


def worlds_view(ctx):
    views = getattr(getattr(ctx, "window", None), "views", None)
    return views[WORLDS] if views else None


def last_first(ctx, worlds):
    """The world running or starting here, else the one played last, goes first."""
    view = getattr(ctx, "view", None)
    running = getattr(getattr(view, "evidence", None), "world", None) if view is not None and view.running else None
    page = worlds_view(ctx)
    starting = page.starting_key() if page is not None else None
    last = getattr(getattr(ctx, "ui", None), "last_world", None)

    def rank(item):
        key = item[0][1].replace("-", "").lower() if item[0][0] == "web" else item[0][1]
        return 0 if key in (running, starting) else 1 if item[1] == last else 2
    return sorted(worlds, key=rank)


def open_world(ctx, key):
    view = worlds_view(ctx)
    if view is not None:
        from .worlds import key_of
        shown = key_of(view.rows_by_key(), key)
        if shown is None:
            ctx.open_view(WORLDS)
        else:
            view.select(shown)


def listed_row(ctx, item):
    """The world's row on sharever.app as Worlds shows it now, {} without one."""
    view = worlds_view(ctx)
    kind, world = item[3]
    if kind == "local":
        from .worlds import web_world_id
        world = view.web.by_id().get(web_world_id(world) or "") if getattr(view, "web", None) is not None else None
    return view.as_now(world) if world else {}


def header_of(ctx, item):
    """world_state.Header for a world of worlds_of, with what this PC knows sooner than the site's list."""
    view = worlds_view(ctx)
    kind, world = item[3]
    if kind == "web":
        return world_state.header(facts_for(("web", view.as_now(world)), ""))
    now = getattr(ctx, "view", None)
    word = now.status()[0] if now is not None and now.running and now.evidence.world == world.key else ""
    if not word and view is not None and view.starting_key() == world.key:
        word = "Starting"
    if not word and view is not None:   # kept here, but another PC may be the one that runs it
        from .worlds import maybe_elsewhere
        listed = listed_row(ctx, item)
        if maybe_elsewhere(listed):
            return world_state.header(facts_for(("web", listed)))
    return world_state.header(facts_for(("local", world), word))


class MapThumb(QWidget):
    """A world's map as a small rounded picture, from the store the Worlds cards use."""

    def __init__(self, width=THUMB[0], height=THUMB[1], radius=10):
        super().__init__()
        self.setFixedSize(width, height)
        self.radius = radius
        self.place = self.picture = None

    def set_map(self, name):
        if name != self.place:
            from .. import map_art
            from ..map_tiles import _Picture
            self.place = name
            self.picture = _Picture(self, "card", map_art.card_key(name))
            self.update()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        if self.picture is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect, self.radius, self.radius)
        painter.setClipPath(shape)
        self.picture.draw(painter, rect)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(255, 255, 255, 23), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), self.radius, self.radius)


class WorldLine(FactTile):
    """One world on one line: its map, name, state and one button. The whole of it opens the world's page."""

    def __init__(self, ctx):
        super().__init__(lambda _tile: self.open_page(), "Open this world")
        self.ctx = ctx
        row = SpillRow(self, spacing=16, room=300)
        row.setContentsMargins(14, 14, 18, 14)
        head = QHBoxLayout()
        head.setSpacing(16)
        self.map = MapThumb()
        head.addWidget(self.map, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(6)
        words.addStretch(1)
        self.title = OneLine("", "bar-title")
        self.title.setProperty("elides", True)
        words.addWidget(self.title)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.pill = RunPill("Ready")
        line.addWidget(self.pill)
        self.meta = OneLine("", "small")
        self.meta.setProperty("elides", True)
        line.addWidget(self.meta, 1)
        words.addLayout(line)
        words.addStretch(1)
        head.addLayout(words, 1)
        row.set_words(head)
        self.go = self.make_button()
        self.go.setProperty("scale", "large")
        self.go.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(self.go)


class VisitLine(WorldLine):
    """The friend's world this PC joins or is in: its state, what to pick in ARK, and Leave world. The steps and the
    connection's details are on its page (the owner, 25 Dec)."""

    def __init__(self, ctx):
        from .network import VisitNow
        super().__init__(ctx)
        self.now = VisitNow(ctx, self)
        self.now.changed.connect(self.refresh)
        self.hide()

    def make_button(self):
        return button("Leave world", self.press, "secondary")

    def press(self):
        self.now.leave(self.window())
        self.refresh()

    def open_page(self):
        from .network import show_visit
        show_visit(self.ctx, self.now.world())

    def refresh(self):
        """True while there is a visit."""
        from .way_in import presses
        said = self.now.read()
        set_shown(self, said is not None)
        if said is None:
            return False
        world = self.now.world()
        listed = getattr(getattr(worlds_view(self.ctx), "web", None), "by_id", dict)()
        place = (listed.get(world) or {}).get("mapId") or getattr(said.target, "map", "") or ""
        self.map.set_map(map_name(place) if place else "")
        self.title.setText(said.name)
        self.pill.set(said.word, said.tone)
        todo = " › ".join(presses(said.stage, said.target))
        self.meta.setText(said.problem or (f"In ARK: {todo}" if todo else said.line))
        self.go.setText(said.leave)
        self.go.setEnabled(said.leavable)
        self.go.setToolTip(plain_tip(said.leave_tip))
        return True


class ContinueCard(WorldLine):
    """The world played last, with Start and join (Join while it runs)."""

    def __init__(self, ctx):
        self.item, self.busy = None, False   # busy: it runs, starts or stops
        super().__init__(ctx)

    def make_button(self):
        return button("Start and join", self.press, "primary", "Play")

    def open_page(self):
        if self.item is not None:
            open_world(self.ctx, self.item[0])

    def press(self):
        """The world page's own button, with its checks and questions; its page shows how the start goes."""
        if self.item is None:
            return
        view = getattr(self.ctx, "view", None)
        if view is not None and view.running and view.evidence.world == self.item[0][1] \
                and view.evidence.join_target is not None:
            from .mods import join_own
            join_own(self.ctx)
            return
        self.open_page()
        from .common import HOSTING
        page = self.ctx.window.views[HOSTING]
        if page.key == self.item[0] and page.main.isEnabled() and not page.main.isHidden() and not page.cancels:
            page.press_main()

    def set_world(self, item, facts):
        self.item = item
        key, title, map_id, _ = item
        head = header_of(self.ctx, item)
        place = map_name(map_id) if map_id else ""
        self.map.set_map(place)
        self.title.setText(title)
        state = head.state
        self.busy = state in (world_state.RUNNING_HERE, world_state.STARTING, world_state.STOPPING)
        running = state in (world_state.RUNNING_HERE, world_state.RUNNING_ELSEWHERE)
        listed = listed_row(self.ctx, item) if running else {}
        self.pill.run(head.label, head.tone, since(self.ctx, ("web", listed) if listed else item[3]) if running else None)
        view = self.ctx.view
        parts = [place if place != title else ""]
        if state == world_state.RUNNING_HERE:
            parts.append(who_plays.playing(self.ctx, key[1]).words())
        elif (running or state == world_state.UNSURE) and head.line:
            parts.append(head.line)
        saved = facts.get("saved")
        if saved:
            parts.append(f"Saved {ago(saved).lower()}")
        self.meta.setText(" · ".join(filter(None, parts)))
        from .network import in_world
        joins = running and (state != world_state.RUNNING_HERE or view.evidence.join_target is not None) \
            and not in_world(self.ctx, listed.get("worldId") or "")   # the visit's line
        start = words_for(self.ctx, "Start")
        moment = {world_state.STARTING: "Starting…", world_state.STOPPING: "Stopping…"}.get(state, "")
        words = "Join" if joins else start if state == world_state.READY else moment
        set_shown(self.go, bool(words))
        if words:
            # As wide as its widest words: nothing beside it moves through a start, a save and a stop.
            self.go.setText(start)
            self.go.setMinimumWidth(self.go.sizeHint().width())
            self.go.setText(words)
        self.go.setEnabled(not moment and not getattr(self.ctx.hosting, "joining", False))


class HomeAgain(QWidget):
    """The last world, or the friend's world this PC is in; under it the friends who play right now."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.playing_shown = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        self.visit = VisitLine(ctx)
        column.addWidget(self.visit)
        self.card = ContinueCard(ctx)
        column.addWidget(self.card)
        self.playing, self.playing_body = card(spacing=0, margins=(18, 6, 18, 6), kind="card")
        self.playing.setAccessibleName("Friends in a world now")
        self.playing.hide()
        column.addWidget(self.playing)

    def refresh(self):
        """True when there is a world to continue. During a visit that one; a world that runs here stays under it."""
        visiting = self.visit.refresh()
        worlds = last_first(self.ctx, worlds_of(self.ctx))
        if worlds:
            self.card.set_world(worlds[0], self.facts(worlds[0]))
        busy = bool(worlds) and self.card.busy
        set_shown(self.card, bool(worlds) and (busy or not visiting))
        self.show_playing()
        return visiting or bool(worlds)

    def facts(self, item):
        hosting = self.ctx.hosting
        kind, world = item[3]
        if kind != "local" or not hasattr(hosting, "world_facts"):
            return {}
        try:
            return hosting.world_facts(world) or {}
        except Exception:   # noqa: BLE001 - no save time rather than a broken Home
            return {}

    def show_playing(self):
        """Friends who play, host or start a world right now, with Join when it lets you in."""
        feed = getattr(self.ctx, "friends", None)
        friends = getattr(getattr(feed, "friends", None), "friends", None) or ()
        people = [p for p in friends if p.presence is not None and p.presence.online and p.presence.world_id
                  and (p.presence.running or p.presence.activity == "starting")
                  and p.presence.activity != "connected"][:PLAYING]   # connected isn’t playing
        from .network import in_world
        now = in_world(self.ctx)
        shown = [(p.user_id, p.label, p.presence, p.presence.world_id == now) for p in people]
        set_shown(self.playing, bool(shown))
        if shown == self.playing_shown:
            return
        self.playing_shown = shown
        clear(self.playing_body)
        if not people:
            return
        from .friends import Avatar
        for index, person in enumerate(people):
            if index:
                self.playing_body.addWidget(divider())
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(0, 10, 0, 10)
            line.setSpacing(14)
            line.addWidget(Avatar(person, 40))
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(OneLine(person.label, "row-title"))
            where = OneLine(person.presence.text(), "small")
            where.setProperty("elides", True)
            words.addWidget(where)
            line.addLayout(words, 1)
            if person.presence.can_join and person.presence.world_id != now:
                join = button("Join", lambda checked=False, p=person: self.join(p), "primary", "Play")
                join.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                join.setAccessibleName(f"Join {person.label}")
                line.addWidget(join, 0, Qt.AlignmentFlag.AlignVCenter)
            self.playing_body.addWidget(holder)

    def join(self, person):
        from .network import join_friend
        from .web_worlds import joinable
        world = joinable(self.ctx, person.presence.world_id)
        if world is None:
            self.ctx.toast("That world isn’t ready to join yet", "Try again in a moment.", "info")
        else:
            join_friend(self.ctx, world)


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
