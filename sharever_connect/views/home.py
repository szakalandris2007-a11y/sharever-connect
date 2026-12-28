"""Home, round 2: a welcome. The hero card, the Sharever tour with this PC's status (build13 plan: it replaced
How it works and Good to know), Get ready to play until it's done, and What's coming. A world running here shows
as a slim bar at the top; worlds themselves live on Worlds."""

import time

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..popover import Chevron, Popover
from ..components import plain_tip
from ..components import (Activity, Emblem, IconTile, Pill, SpillRow, button, card, divider, icon, label,
                          repolish, reveal, set_tip, set_shown, show_if)
from ..device_session import ConnectionState
from ..pages import header, page
from .common import HOSTING, WORLDS, LinkCard, StatusTile, map_badge
from .network import HandoffCard, network_of, visit_name
from .run_pill import RunPill
from .undo import later
from .state import JOIN_TIP, OFFLINE_HOST, appearing_offline, live_line, ago, first_start_text, map_name, start_eta_text

def greeting(hour=None):
    """The page's eyebrow: a hello that follows the PC's clock."""
    hour = time.localtime().tm_hour if hour is None else hour
    return "Good morning" if 5 <= hour < 12 else "Good afternoon" if 12 <= hour < 18 else "Good evening"


GAP = 28   # Mossort: the space between cards
PAIR_GAP = 16   # between cards that sit side by side (design review)
TOUR_TITLE = "Take the Sharever tour"
TOUR_START = "Start the tour"
TOUR_CONTINUE = "Continue the tour"
TOUR_LINE = "Everything Sharever does, one short step at a time."
TOUR_DONE_TITLE = "Sharever tour"
TOUR_DONE = "Completed ✓ · Every step is still here."
TOUR_AGAIN = "Take the tour again"
# The pages the tour visits, in its order, for the strip under its words (the owner, 20 Dec: keep the tour on Home
# after it's done, with more to see).
TOUR_STOPS = (("Home", "home"), ("Worlds", "globe"), ("Friends", "users"), ("Mods", "puzzle"), ("Help", "help"),
              ("Settings", "gear"), ("Support", "heart"))


class TourStops(QWidget):
    """The pages the tour visits: a small tile each with its name under it; a page the tour has shown is lit and
    wears a check (21 Dec, the owner: "more visuals, less text": no line, no "3 of 14 steps")."""

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.tiles = {}
        self.names = {}
        for name, glyph in TOUR_STOPS:
            stop = QVBoxLayout()
            stop.setSpacing(2)
            tile = QLabel()
            tile.setObjectName("tourStop")
            tile.setFixedSize(24, 24)
            tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tile.setToolTip(name)
            tile.setAccessibleName(name)
            self.tiles[name] = (tile, glyph)
            stop.addWidget(tile, 0, Qt.AlignmentFlag.AlignHCenter)
            words = label(name, "caption")
            words.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            words.setMaximumWidth(70)   # a page's name with its check, never more: the row's width is Home's
            self.names[name] = words
            stop.addWidget(words, 0, Qt.AlignmentFlag.AlignHCenter)
            row.addLayout(stop)
        self.count = label("", "caption")   # spoken only
        self.count.hide()
        row.addStretch(1)

    def show_progress(self, seen, total, steps):
        """``seen`` steps of ``total`` shown so far; ``steps`` the tour's steps (for their pages)."""
        from .common import FRIENDS, HELP, HOME, MODS, SETTINGS, SUPPORT, WORLDS
        names = {HOME: "Home", WORLDS: "Worlds", FRIENDS: "Friends", MODS: "Mods", HELP: "Help",
                 SETTINGS: "Settings", SUPPORT: "Support"}
        lit = {names.get(step.page) for step in steps[:seen]}
        for name, (tile, glyph) in self.tiles.items():
            on = name in lit
            tile.setProperty("lit", on)
            tile.setPixmap(icon(glyph, "accent" if on else "muted", 14).pixmap(14, 14))
            repolish(tile)
            self.names[name].setText(f"{name} ✓" if on else name)
        self.count.setText(f"All {total} steps seen" if seen >= total else
                           f"{seen} of {total} steps" if seen else f"{total} short steps")


def tour_progress(ui):
    """(done, step): how far this PC has taken the Sharever tour."""
    done = bool(getattr(ui, "tour_done", False)) if ui is not None else False
    step = (getattr(ui, "tour_step", 0) or 0) if ui is not None else 0
    return done, step


class TourCard(QFrame):
    """The Sharever tour as a card of its own, the same as on Home (the owner, 20 Dec: Help gets it at the top
    too): its icon, title, one line, the pages it has shown and Take the tour (again)."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 12, 20, 12)
        row.setSpacing(12)
        row.addWidget(IconTile("compass"), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label(TOUR_TITLE, "row-heading")
        words.addWidget(self.title)
        self.line = label(TOUR_LINE, "small", wrap=True)   # its tooltip and spoken name; not on the card
        self.line.hide()
        words.addWidget(self.line)
        row.addLayout(words, 0)
        row.addSpacing(8)
        self.stops = TourStops()
        row.addWidget(self.stops, 1, Qt.AlignmentFlag.AlignVCenter)
        self.go = button(TOUR_TITLE, self.take, "secondary", "compass")
        row.addWidget(self.go, 0, Qt.AlignmentFlag.AlignVCenter)
        self.refresh()

    def take(self):
        window = getattr(self.ctx, "window", None) or self.window()
        if hasattr(window, "open_tour"):
            done, _step = tour_progress(getattr(self.ctx, "ui", None))
            window.open_tour(0 if done else None)

    def refresh(self):
        from .tour import STEPS
        done, step = tour_progress(getattr(self.ctx, "ui", None))
        started = step > 0
        self.title.setText(TOUR_DONE_TITLE if done else TOUR_CONTINUE if started else TOUR_TITLE)
        self.line.setText(TOUR_DONE if done else TOUR_LINE)
        self.setToolTip(self.line.text())
        self.go.setText(TOUR_AGAIN if done else TOUR_CONTINUE if started else TOUR_TITLE)
        self.stops.show_progress(len(STEPS) if done else min(step, len(STEPS)), len(STEPS), STEPS)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()


class StatusPill(Pill):
    """Home's header pill: the link's state while this PC isn't linked, else how ready this PC is. Clicking it
    opens a small panel with the three tiles that used to fold out under "This PC" (Mossort step 4)."""

    HEIGHT = 42

    def __init__(self, home):
        super().__init__("Not signed in", "neutral")
        self.home = home
        # Mossort review: 42 high, radius 21, 15 px words, a dot, the words and a muted chevron.
        self.setProperty("big", True)
        self.text.setProperty("big", True)
        self.setFixedHeight(self.HEIGHT)
        row = self.layout()
        row.setContentsMargins(16, 0, 14, 0)
        row.setSpacing(10)
        self.chevron = Chevron(14)
        row.addWidget(self.chevron)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setToolTip("This PC: account, ARK and server files")
        self.panel = None

    def refresh(self):
        home = self.home
        if home.linked_word is not None:
            headline, tone, detail = home.linked_word
            self.set(headline, tone)
            set_tip(self, plain_tip(detail or headline))
            return
        ready = [tile.dot.tone == "success" for tile in (home.account, home.game, home.files)]
        offline = appearing_offline(home.ctx)
        if self.panel is not None:
            self.show_offline(offline)
        if all(ready) and offline:   # it can't host now, whatever is ready
            self.set("Connected · You’re offline to friends", "neutral")
        elif all(ready):
            self.set("Connected · This PC is ready", "success")
        else:
            self.set(f"Connected · {sum(ready)} of 3 ready", "warning" if any(t.dot.tone == "warning" for t in
                                                                          (home.account, home.game, home.files))
                     else "neutral")
        set_tip(self, "This PC: account, ARK and server files")

    def mousePressEvent(self, event):
        self.pressed = event.button() == Qt.MouseButton.LeftButton
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        # Only a click that started here opens it (an open panel takes the press on the pill to close itself).
        pressed, self.pressed = getattr(self, "pressed", False), False
        if (pressed and event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.open_panel()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.open_panel()
            return
        super().keyPressEvent(event)

    def build(self):
        """The "This PC" panel, made once the tiles exist: 400 wide, a 17 px title with one line under it, then
        three plain rows (build9 feedback: no bordered cards inside a popup)."""
        home = self.home
        holder = QWidget()
        holder.setObjectName("thisPc")
        column = QVBoxLayout(holder)
        column.setContentsMargins(6, 8, 6, 6)
        column.setSpacing(0)
        head = QVBoxLayout()
        head.setContentsMargins(12, 4, 12, 8)
        head.setSpacing(2)
        self.panel_title = label("This PC", "panel-title")
        head.addWidget(self.panel_title)
        head.addWidget(home.summary)
        self.offline_line = label(OFFLINE_HOST, "small", wrap=True)
        head.addWidget(self.offline_line)
        self.online = button("Go online", self.go_online, "secondary", "Globe")
        head.addSpacing(6)
        head.addWidget(self.online, 0, Qt.AlignmentFlag.AlignLeft)
        column.addLayout(head)
        for tile in (home.account, home.game, home.files):
            column.addWidget(tile)
        self.panel = Popover(self, holder, "notes", width=PANEL_WIDTH)
        self.panel.chevron = self.chevron
        self.show_offline(appearing_offline(home.ctx))

    def show_offline(self, offline):
        """While the player appears offline, the panel says so in the summary's place, with the way back."""
        show_if(self.home.summary, not offline)
        show_if(self.offline_line, offline)
        show_if(self.online, offline)

    def go_online(self):
        from .web_worlds import go_online
        self.panel.close_popup()
        go_online(self.home.ctx)

    def open_panel(self):
        if self.panel is None:
            self.build()
        self.panel.open(align="right")
        return self.panel


PANEL_WIDTH = 400   # the "This PC" panel


RUNNING_FIRST = {"running": 0, "starting": 1, "preparing": 1, "stopping": 2}


class HomeView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setObjectName("page")
        widget, layout = page(roomy=True)
        margins = layout.contentsMargins()   # a welcome that fits one screen: a little less room below
        layout.setContentsMargins(margins.left(), margins.top(), margins.right(), 24)
        layout.setSpacing(20)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        # What's happening now, above everything (round 2), each only while it is: a world running here as a
        # slim bar, and a world moving between PCs. A friend's world you're in is the line under the welcome.
        self.hero = None
        self.now_box = QWidget()   # hidden while nothing happens, so no empty gap sits above the welcome
        cards = QVBoxLayout(self.now_box)
        cards.setSpacing(16)
        cards.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.now_box)
        self.cards = cards
        from .mods_interrupted import InterruptedCard
        self.interrupted = InterruptedCard(ctx, widget)   # only after a mod download was cut off; hidden otherwise
        layout.addWidget(self.interrupted)
        if ctx.hosting is not None:
            self.hero = self._build_hero()
            cards.addWidget(self.hero)
            self.handoff = HandoffCard(ctx, compact=True)
            cards.addWidget(self.handoff)
        # The welcome: the hero card (the owner's words, Start a world, Report a problem, the hills).
        from .welcome import WelcomeHero
        window = getattr(ctx, "window", None)
        self.welcome = WelcomeHero(ctx, lambda: ctx.open_view(WORLDS),
                                   lambda: ctx.window.report_problem() if getattr(ctx, "window", None) else None)
        layout.addWidget(self.welcome)
        self.heading, self.subtitle = self.welcome.title, self.welcome.line
        # This PC at a glance: How it works' status pill, which opens a small panel (Mossort step 4: no accordion).
        self.account = StatusTile("Sharever account", "user")
        self.game = StatusTile("Games on this PC", "pc")
        self.files = StatusTile("Server files", "drive")
        self.summary = label("", "small", wrap=True)   # one line on what this PC is doing, in the panel
        self.connection = StatusPill(self)
        self.connection.build()
        self.linked_word = None   # the link's own word while it isn't linked (set_connection)

        # One message bar at a time (a holiday note); the rest wait in the bell (Mossort step 4).
        from .holiday import HolidayCard
        self.holiday = HolidayCard(ctx)
        self.belled = set()

        self.setup = None
        self.show_setup = None
        if ctx.ui is not None:
            from .guide import SetupCard
            self.setup = SetupCard(ctx, ctx.ui, lambda index=None: ctx.window.open_guide(index))

        self.column = layout
        layout.addWidget(self.status_band())   # this PC's status on its own line, above the tour (the owner, 21 Dec)
        # Someone who has played before: their last world, one line under the welcome (0.5.6; the owner, 25 Dec).
        self.again = None
        if ctx.hosting is not None and window is not None:
            from .home_continue import HomeAgain
            self.again = HomeAgain(ctx)
            self.again.hide()
            layout.addWidget(self.again)
        layout.addWidget(self.holiday)
        layout.addWidget(self.tour_band())   # the Sharever tour, nothing else in its card
        self.link_card = LinkCard(ctx) if ctx.device is not None else None
        if self.link_card:
            layout.addWidget(self.link_card)
        # Get ready to play and What's coming: two half cards side by side, one under the other when narrow.
        self.pair_holder = QWidget()
        self.pair = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.pair_holder)
        self.pair.setContentsMargins(0, 0, 0, 0)
        self.pair.setSpacing(PAIR_GAP)
        if self.setup is not None:
            self.pair.addWidget(self.setup, 1)
            # Hidden once, never lost: the card comes back from here while setup isn't finished.
            self.show_setup = button("Getting started", self.bring_back_setup, "ghost", "Sparkle")
            self.show_setup.setToolTip("Show the getting-ready steps again")
            self.tour_actions.insertWidget(0, self.show_setup)
        # What's coming (build13 plan): Games, Features and Community.
        from .roadmap import RoadmapCard
        self.roadmap = RoadmapCard(ui=ctx.ui)   # its fold is remembered on this PC
        self.pair.addWidget(self.roadmap, 1)
        layout.addWidget(self.pair_holder)
        layout.addStretch(1)   # spare height goes below the cards, never into them (a wide, tall window)

        for source in (ctx.hosting, ctx.preparation):
            if source is not None:
                source.changed.connect(self.refresh)
        if ctx.device is not None:
            ctx.device.changed.connect(lambda *_: self.refresh())
        later(ctx).changed.connect(self.refresh)   # a world on its way out, or back with Undo
        self.clock = QTimer(self)
        self.clock.setInterval(30_000)
        self.clock.timeout.connect(self.refresh)
        # Only while on screen (redesign phase 7: no UI timers in the tray); a page shown after a longer break
        # refreshes at once (pause_clock / resume_clock).
        self.hidden_at = None
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.update_eta)
        self.starting = False
        self.first_start = None  # (install folder, phase) -> caption, so the history file isn't read on every change
        self.shown_worlds = None
        self.refresh()

    PAIR_SIDE_BY_SIDE = 900   # the two half cards sit side by side from this page width up
    BAND_ONE_ROW = 1100       # the tour band keeps this PC's pill on its own row below this

    def room(self):
        """The width there is to show: the scroll area's viewport, never the page's own, which side by side
        cards could hold wider than the window (and then they would never stack again)."""
        parent = self.parentWidget()
        while parent is not None and not parent.isWindow():
            if parent.objectName() == "qt_scrollarea_viewport":
                return min(self.width(), parent.width())
            parent = parent.parentWidget()
        return self.width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def eventFilter(self, watched, event):
        """The window narrowed while the page kept its width: stack the cards. A click on the hero card (not on its
        button) opens the running world's page."""
        if event.type() == QEvent.Type.Resize and watched.objectName() == "qt_scrollarea_viewport":
            self.arrange()
        elif watched is getattr(self, "hero", None) and event.type() == QEvent.Type.MouseButtonRelease \
                and event.button() == Qt.MouseButton.LeftButton and self.ctx.view.running:
            self.ctx.open_view(HOSTING)
            return True
        return super().eventFilter(watched, event)

    def watch_viewport(self):
        parent = self.parentWidget()
        while parent is not None and not parent.isWindow():
            if parent.objectName() == "qt_scrollarea_viewport":
                if getattr(self, "_watched", None) is not parent:
                    parent.installEventFilter(self)
                    self._watched = parent
                self.arrange()
                return
            parent = parent.parentWidget()

    def arrange(self):
        wide = self.room() >= self.PAIR_SIDE_BY_SIDE
        direction = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self.pair.direction() != direction:
            self.pair.setDirection(direction)
        band = (QBoxLayout.Direction.LeftToRight if self.room() >= self.BAND_ONE_ROW
                else QBoxLayout.Direction.TopToBottom)
        if self.tour_box.direction() != band:
            self.tour_box.setDirection(band)

    def showEvent(self, event):
        self.watch_viewport()
        super().showEvent(event)
        self.holiday.refresh()      # a new day may start or end a season
        self.resume_clock()
        self.sync_tick()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.pause_clock()
        self.sync_tick()

    def resume_clock(self):
        clock = getattr(self, "clock", None)
        if clock is None or clock.isActive():
            return
        hidden = self.hidden_at
        self.hidden_at = None
        clock.start()
        if hidden is not None and time.monotonic() - hidden >= clock.interval() / 1000:
            self.refresh()   # its "ago" words may have aged while nobody looked

    def pause_clock(self):
        clock = getattr(self, "clock", None)
        if clock is not None and clock.isActive():
            clock.stop()
            self.hidden_at = time.monotonic()

    def sync_tick(self):
        if self.starting and self.isVisible():
            if not self.tick.isActive():
                self.tick.start()
        else:
            self.tick.stop()

    def update_eta(self):
        if self.hero is None:
            return
        self.eta.setText(start_eta_text(self.ctx.view.evidence) if self.starting else "")
        self.eta.setVisible(bool(self.eta.text()))

    # The Sharever tour ------------------------------------------------------------------------
    def status_band(self):
        """This PC's status pill on its own line between the welcome and the tour, at the page's right edge, with
        Getting started (when the setup card is hidden) on the left (the owner, 21 Dec: inside the tour's card the
        pill looked like part of the tour)."""
        holder = QWidget()
        side = QHBoxLayout(holder)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(10)
        self.tour_actions = QHBoxLayout()
        self.tour_actions.setSpacing(10)
        self.continue_title = label("Continue", "section")
        self.continue_title.hide()
        side.addWidget(self.continue_title)
        side.addLayout(self.tour_actions)
        side.addStretch(1)
        side.addWidget(self.connection, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_row = holder
        return holder

    def tour_band(self):
        """The Sharever tour in its own card. Before the tour is finished, a card that offers it; after, one quiet
        line to take it again."""
        frame = QFrame()
        frame.setObjectName("card")
        self.tour_box = QBoxLayout(QBoxLayout.Direction.LeftToRight, frame)   # narrow: the pill goes under
        self.tour_box.setContentsMargins(20, 12, 20, 12)
        self.tour_box.setSpacing(12)
        row = SpillRow(spacing=14, room=410)   # a narrow window: the buttons under the words (the line got 1 px)
        self.tour_box.addLayout(row, 1)
        head = QHBoxLayout()
        head.setSpacing(14)
        self.tour_icon = IconTile("compass")
        head.addWidget(self.tour_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.tour_title = label(TOUR_TITLE, "row-heading")
        words.addWidget(self.tour_title)
        self.tour_line = label("", "small", wrap=True)   # only once it is done
        self.tour_line.hide()
        self.tour_stops = TourStops()
        words.addWidget(self.tour_line)
        # The words and the pages side by side, both in the card's middle: Home still fits one screen (1360 x 900).
        # Without room for both, the pages go under the words.
        beside = SpillRow(spacing=16, room=lambda: max(150, self.tour_title.sizeHint().width()))   # never a cut title
        beside.set_words(words)
        beside.addWidget(self.tour_stops)
        head.addLayout(beside, 1)
        row.set_words(head)
        self.tour_button = button(TOUR_START, self.take_tour, "secondary", "compass")
        row.addWidget(self.tour_button)
        self.tour_again = button(TOUR_AGAIN, self.take_tour, "secondary", "compass")
        row.addWidget(self.tour_again)
        # A quiet way to the full story on sharever.app (build13, the owner), shown once that page exists.
        from .. import HOW_IT_WORKS_PATH
        self.how_detail = button("How it works in detail", self.open_how_detail, "link")
        self.how_detail.setToolTip("Opens sharever.app in your browser")
        self.how_detail.setVisible(bool(HOW_IT_WORKS_PATH))
        row.addWidget(self.how_detail)
        self.tour_row = row
        self.tour = frame
        return frame

    def open_how_detail(self):
        from .. import HOW_IT_WORKS_PATH
        if HOW_IT_WORKS_PATH:
            self.ctx.open_web(HOW_IT_WORKS_PATH)

    def take_tour(self):
        window = getattr(self.ctx, "window", None)
        if window is not None and hasattr(window, "open_tour"):
            done = getattr(self.ctx.ui, "tour_done", False)
            window.open_tour(0 if done else None)

    def refresh_tour(self):
        ui = self.ctx.ui
        done = bool(getattr(ui, "tour_done", False)) if ui is not None else False
        step = (getattr(ui, "tour_step", 0) or 0) if ui is not None else 0
        started = step > 0
        # The card stays once the tour is done (the owner, 20 Dec): its title, a line and the pages it shows.
        self.tour_button.setVisible(not done)
        self.tour_again.setVisible(done)
        self.tour_title.setText(TOUR_DONE_TITLE if done or started else TOUR_TITLE)   # the button says the rest
        self.tour_line.setText(TOUR_DONE if done else "")
        set_shown(self.tour_line, done)
        self.tour_button.setText(TOUR_CONTINUE if started else TOUR_START)
        from .tour import STEPS
        self.tour_stops.show_progress(len(STEPS) if done else min(step, len(STEPS)), len(STEPS), STEPS)

    # Hero ------------------------------------------------------------------------------------
    def _build_hero(self):
        ctx = self.ctx
        # Round 2: a slim bar, shown only while a world runs here or something is happening to one.
        # One line (design review): the world's picture, "NAME is running" over the muted facts, then the
        # status tag and the one button on the right.
        frame, layout = card(kind="card", spacing=0, margins=(16, 12, 16, 12))
        frame.setObjectName("runningBar")
        body = QHBoxLayout()
        body.setSpacing(14)
        layout.addLayout(body)
        self.hero_map = Emblem("", radius=10)
        self.hero_map.setFixedSize(40, 40)
        body.addWidget(self.hero_map, 0, Qt.AlignmentFlag.AlignVCenter)

        self.world_title = label("", "bar-title", wrap=True)
        self.world_meta = label("", "muted", wrap=True)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(self.world_title)
        words.addWidget(self.world_meta)
        self.eta = label("", "small")
        self.eta.setAccessibleName("Start time")
        words.addWidget(self.eta)
        self.hint = label("", "small", wrap=True)
        words.addWidget(self.hint)
        body.addLayout(words, 1)
        self.activity = Activity("Server step in progress")
        body.addWidget(self.activity, 0, Qt.AlignmentFlag.AlignVCenter)
        self.pill = RunPill("Stopped")
        body.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        self.where = label("on this PC", "caption")
        body.addWidget(self.where)
        self.where.hide()   # the tag and the meta line say it (Mossort review)

        # One main button (Mossort review): saving, stopping and the PC's load live on the world's Live tab.
        self.primary = button("Join world", self.primary_action, "primary", "Play")
        self.primary.setMinimumWidth(140)
        body.addWidget(self.primary, 0, Qt.AlignmentFlag.AlignVCenter)
        frame.setCursor(Qt.CursorShape.PointingHandCursor)
        frame.setToolTip("Open this world’s page")
        frame.installEventFilter(self)
        return frame

    def primary_action(self):
        ctx = self.ctx
        view = ctx.view
        if view.running and view.evidence.join_target is not None:
            from .mods import join_own
            if join_own(ctx):
                ctx.open_view(HOSTING)
        elif view.running:
            ctx.open_view(HOSTING)
        elif ctx.preparation is not None and not ctx.preparation.ready:
            ctx.open_view(HOSTING)
        else:
            ctx.open_view(WORLDS)

    # Refresh ---------------------------------------------------------------------------------
    def set_connection(self, headline, tone, detail=""):
        """The link's state (MainWindow.update_account): while linked the pill speaks for the whole PC."""
        self.linked_word = None if tone == "success" else (headline, tone, detail)
        self.connection.refresh()

    def one_message(self):
        """At most one message bar above the hero: the welcome first; a holiday note waiting behind it goes to
        the bell once instead (Mossort step 4)."""
        if self.welcome.isHidden() or self.holiday.isHidden():
            return
        self.holiday.hide()
        key = self.holiday.key
        window = getattr(self.ctx, "window", None)
        if key and key not in self.belled and hasattr(window, "remember_note"):
            self.belled.add(key)
            window.remember_note("Sharever", self.holiday.text.text(), "info")

    def refresh(self, *_):
        ctx = self.ctx
        device = ctx.device
        linked = device is None or device.connection.state is ConnectionState.CONNECTED
        crew = getattr(ctx, "crew_worlds", None)
        if crew is not None and self.isVisible():
            crew.refresh()   # throttled; keeps friends' worlds fresh for Worlds and Start here
        self.welcome.refresh_title()   # "Welcome back" once this PC has played
        if self.setup is not None:
            self.setup.refresh()   # counts the steps left once (setup.left)
            wanted = self.setup.wanted_with(self.setup.left)
            self.show_setup.setVisible(not wanted and ctx.ui.setup_hidden
                                       and not getattr(ctx.ui, "ready_done", False) and self.setup.left > 0)
        self.refresh_tour()
        if self.link_card:
            # The setup card's first step covers linking, so the big pairing card only shows without it.
            self.link_card.setVisible(not linked and (self.setup is None or not wanted))  # even while it folds away

        if device is not None:
            self.account.set(*device.summary())
        else:
            self.account.set("Not available", "Account linking is off in this build", "neutral")

        prep = ctx.preparation
        files_ready = prep is not None and prep.ready   # one file lookup per refresh
        if prep is not None:
            found = prep.client_found()
            if found is None:
                self.game.set("Checking…", "Looking in your Steam libraries", "neutral")
            elif found:
                self.game.set("1 found · ARK: Survival Evolved", "Found in Steam", "success")
            elif prep.client_away():
                self.game.set(f"{prep.client_away()} isn’t connected", "ARK is on that drive. Plug it in, and Connect "
                              "finds it by itself.", "warning")
            else:
                self.game.set("None found", "Install ARK: Survival Evolved in Steam, or show Connect where it is in Settings", "warning")
            if prep.busy:
                progress = prep.progress
                percent = ""
                detail = progress.stage if progress else "Preparing"
                measured = bool(progress and progress.total)
                if measured:
                    percent = f" · {100 * (progress.done or 0) // progress.total}%"
                    transfer = prep.transfer_text()
                    detail += f" · {transfer}" if transfer else ""
                self.files.set(prep.doing() + percent, detail, "warning", moving=not measured)
            elif files_ready:
                self.files.set("Ready to host", "ARK server checked and good to go", "success")
            elif prep.drive_state == "away":
                self.files.set("Drive not connected", "Your server folder is on it. Only needed to host worlds", "neutral")
            elif prep.drive_state == "waiting":
                self.files.set("Checking…", "Waiting for the drive to answer", "neutral")
            else:
                self.files.set("Not downloaded", "Only needed to host worlds (about 36 GB)", "neutral")
        else:
            self.game.set("Not available", "", "neutral")
            self.files.set("Not available", "", "neutral")

        if not linked:
            summary = "Sign in to get started."
        elif prep is None:
            summary = "Hosting status isn’t available in this build."
        else:
            summary = "Ready to host."
        if self.hero is not None:
            summary = self.refresh_hero(linked) or summary
            self.handoff.refresh()
            summary = self.visit_words(summary)
            self.now_box.setVisible(any(not card.isHidden() for card in (self.hero, self.handoff)))
        elif prep is not None and not files_ready:
            summary = "Download server files to host worlds from this PC."
        self.summary.setText(summary)
        # What's coming steps aside while a world runs or moves here: its bar takes the room, so Home still fits.
        self.roadmap.setVisible(self.now_box.isHidden())
        self.connection.refresh()
        self.refresh_again()
        self.one_message()

    def refresh_again(self):
        """The welcome for everyone; under it the last world, for someone who has played, or the visited one."""
        from .welcome import returning
        again = self.again is not None and self.again.refresh() and (
            returning(self.ctx) or not self.again.visit.isHidden())
        if self.again is not None:
            self.again.setVisible(again)
        self.continue_title.setVisible(again)
        if again:
            self.hero.hide()   # the card below says it
            self.now_box.setVisible(not self.handoff.isHidden())

    def refresh_hero(self, linked):
        ctx = self.ctx
        view = ctx.view
        word, tone, _ = view.status()
        self.pill.set(word, tone)
        active = view.running or word in ("Starting", "Saving", "Stopping", "Preparing")
        # The slim bar: only while something happens, and never beside the big card that says the same
        reveal(self.hero, bool(active) and (self.again is None or self.again.isHidden()), animate=self.isVisible())
        self.starting = word == "Starting"
        self.update_eta()
        self.sync_tick()
        self.activity.setVisible(word in ("Starting", "Saving", "Stopping", "Preparing") or ctx.hosting.joining)
        self.hint.setVisible(False)
        self.primary.setToolTip("")
        busy = ctx.hosting.busy
        if view.running:
            evidence = view.evidence
            self.hero_map.set_map(map_name(view.world_map()))
            self.hero_map.show_world(evidence.world)
            self.world_title.setText(f"{view.world_title()} is running" if word == "Hosting" else view.world_title())
            players = view.players_text()
            playing = f"{players} playing" if players.isdigit() else ""
            saved = f"saved {ago(evidence.saved_at)}" if evidence.saved_at else ""
            self.world_meta.setText(" · ".join(part for part in (map_name(view.world_map()), playing, saved) if part))
            if word == "Hosting":
                self.pill.run("Running", tone, evidence.started_at)   # the facts line says who is playing
            joinable = evidence.join_target is not None
            self.primary.setText("Join world" if joinable else "Open world")
            self.primary.setToolTip(JOIN_TIP if joinable else "The world’s page: players, saves and this PC")
            self.primary.setEnabled(not ctx.hosting.joining)
            if word == "Hosting":
                return f"{view.world_title()} is live. {live_line(self.ctx)}"
            if word == "Needs attention":
                return f"{view.world_title()} needs attention. Open the world for details."
            return f"{view.world_title()} is {word.lower()}…"
        self.hero_map.set_map("")
        self.primary.setEnabled(not busy)
        prep = ctx.preparation
        if word == "Preparing":
            self.world_title.setText("Getting this PC ready")
            self.world_meta.setText("Downloading and checking the ARK server files. The first download usually "
                                    "takes 10–15 minutes.")
            self.primary.setText("View progress")
            return "Downloading the ARK server files (usually 10–15 minutes)."
        if word == "Starting" and busy:
            self.world_title.setText("Starting your world")
            self.world_meta.setText("Loading the map. This can take a few minutes.")
            self.primary.setText("View server")
            return "Starting a world…"
        if prep is not None and not prep.ready:
            self.world_title.setText("Host worlds from this PC")
            self.world_meta.setText("Download the ARK server files once, and friends can join worlds on your PC.")
            self.primary.setText("Get this PC ready")
            return "Download server files to host worlds from this PC." if linked else None
        self.world_title.setText("No world running right now")
        self.world_meta.setText("Start one of your worlds and your friends can hop in.")
        self.hint.setText(self.first_start_hint())
        self.hint.setVisible(bool(self.hint.text()))
        self.primary.setText("Choose a world")
        return "This PC is ready to host." if linked else None

    def visit_words(self, summary):
        """The panel's line, with the friend's world this PC is in."""
        guest = getattr(network_of(self.ctx), "guest", None)
        if guest is None:
            return summary
        name = visit_name(self.ctx, guest)
        return f"{summary} You’re also visiting {name}." if self.ctx.view.running else f"You’re visiting {name}."

    def first_start_hint(self):
        prep = self.ctx.preparation
        if prep is None:
            return ""
        key = (str(prep.jobs.root), self.ctx.view.evidence.phase)
        if self.first_start is None or self.first_start[0] != key:
            self.first_start = (key, first_start_text(self.ctx.hosting, prep.jobs.root))
        return self.first_start[1]

    def bring_back_setup(self):
        self.ctx.ui.set(setup_hidden=False)
        self.refresh()
