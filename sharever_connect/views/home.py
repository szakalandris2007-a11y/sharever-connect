"""Home, round 2: a welcome. The hero card, How it works with this PC's status, Get ready to play until it's
done, and Good to know. A world running here shows as a slim bar at the top; worlds themselves live on Worlds."""

import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtCore import QByteArray
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..popover import Chevron, Popover
from ..components import (Activity, Emblem, IconTile, Pill, button, card, divider, icon, label,
                          reveal)
from ..device_session import ConnectionState
from ..pages import header, page
from .common import HOSTING, WORLDS, LinkCard, StatusTile, map_badge
from .network import HandoffCard, VisitCard, network_of, visit_name
from .state import JOIN_TIP, live_line, ago, first_start_text, map_name, start_eta_text

def greeting(hour=None):
    """The page's eyebrow: a hello that follows the PC's clock."""
    hour = time.localtime().tm_hour if hour is None else hour
    return "Good morning" if 5 <= hour < 12 else "Good afternoon" if 12 <= hour < 18 else "Good evening"


GAP = 28   # Mossort: the space between cards
PAIR_GAP = 16   # between cards that sit side by side (design review)
HOW_IT_WORKS = (
    ("globe", "Pick a world", "Choose one of your worlds, or one a friend shared with you."),
    ("start", "Press Start", "Connect runs the game server on your PC. Nothing to set up."),
    ("friends", "Friends join", "Your friends press Join in Connect and play together."),
)


# The step pictures' own colours (design review): a bright glyph, the friend behind in a deeper red.
STEP_GLYPH, STEP_BACK, STEP_BADGE = "#FF5A5F", "#C81723", "#E5202E"
STEP_SVG = {
    "start": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256"><path fill="' + STEP_GLYPH + '" '
              'd="M208,40H48A24,24,0,0,0,24,64V176a24,24,0,0,0,24,24h72v16H96a8,8,0,0,0,0,16h64a8,8,0,0,0,0-16H136'
              'V200h72a24,24,0,0,0,24-24V64A24,24,0,0,0,208,40Zm0,144H48a8,8,0,0,1-8-8V160H216v16A8,8,0,0,1,208,184Z"/>'
              '</svg>'),
    "friends": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">'
                '<path fill="' + STEP_BACK + '" d="M252.38,195.48a95.87,95.87,0,0,0-47.13-37.56A60,60,0,0,0,144.7,'
                '54.59a4,4,0,0,0-1.33,6A75.83,75.83,0,0,1,147,150.53a4,4,0,0,0,1.07,5.53,112.32,112.32,0,0,1,29.85,'
                '30.83,23.92,23.92,0,0,1,3.65,16.47,4,4,0,0,0,3.95,4.64h60.3a8,8,0,0,0,7.73-5.93A8.22,8.22,0,0,0,'
                '252.38,195.48Z"/>'
                '<path fill="' + STEP_GLYPH + '" d="M164.47,195.63a8,8,0,0,1-6.7,12.37H10.23a8,8,0,0,1-6.7-12.37,'
                '95.83,95.83,0,0,1,47.22-37.71,60,60,0,1,1,66.5,0A95.83,95.83,0,0,1,164.47,195.63Z"/></svg>'),
}


class StepPicture(QWidget):
    """How it works' 64 px picture tile: a dark red glow, and on it a globe (36 px), a PC with a small red play
    badge (34 px), or two friends (36 px). Drawn once per size and screen. (Round 2 had 96 px tiles and 56 px
    pictures; build11 feedback: oversized next to Mossort, whose largest tile is 44 px.)"""

    SIZE = 64
    SCALE = 64 / 96   # the drawing below was made for 96
    _pictures = {}

    def __init__(self, kind):
        super().__init__()
        self.kind = kind
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAccessibleName({"globe": "A world", "start": "A PC starting the world", "friends": "Friends"}[kind])

    def paintEvent(self, event):
        from ..theme import blit
        ratio = self.devicePixelRatioF()
        key = (self.kind, ratio)
        picture = self._pictures.get(key)
        if picture is None:
            picture = QPixmap(self.size() * ratio)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            self.draw(painter)
            painter.end()
            self._pictures[key] = picture
        blit(QPainter(self), picture)

    def draw(self, painter):
        from ..components import COLORS
        from ..theme import filled_pixmap
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        shape = QPainterPath()
        shape.addRoundedRect(rect, 12, 12)
        glow = QRadialGradient(rect.center(), rect.width() * 0.62)
        glow.setColorAt(0, QColor("#4A1218"))
        glow.setColorAt(0.6, QColor("#22090C"))
        glow.setColorAt(1, QColor("#140708"))
        painter.fillPath(shape, glow)
        painter.setClipPath(shape)
        centre = rect.center()
        ratio = max(2.0, self.devicePixelRatioF())
        if self.kind == "globe":   # game-general: no dinosaur here
            side = 36
            globe = filled_pixmap("globe", STEP_GLYPH, side, ratio)
            if globe is not None:
                painter.drawPixmap(QPointF(centre.x() - side / 2, centre.y() - side / 2), globe)
            return
        side = 34 if self.kind == "start" else 36
        svg = STEP_SVG[self.kind]
        QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(
            painter, QRectF(centre.x() - side / 2, centre.y() - side / 2 - 2, side, side))
        if self.kind == "start":   # a small red play badge on the PC's corner
            badge = QRectF(centre.x() + 7, centre.y() + 4, 17, 17)
            painter.setPen(QPen(QColor("#140708"), 2))
            painter.setBrush(QColor(STEP_BADGE))
            painter.drawEllipse(badge)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#FFFFFF"))
            c = badge.center()
            triangle = QPainterPath(QPointF(c.x() - 2.5, c.y() - 3.5))
            triangle.lineTo(c.x() + 4, c.y())
            triangle.lineTo(c.x() - 2.5, c.y() + 3.5)
            triangle.closeSubpath()
            painter.drawPath(triangle)
GOOD_TO_KNOW = (
    ("window", "Closing the window is fine", "Connect keeps running in the notification area, so your world "
                                              "keeps going."),
    ("Save", "Your progress travels with the world", "Saves move with the world to whichever PC hosts it next."),
    ("Lock", "Private by design", "Worlds run on your own PCs. Server passwords stay on this PC."),
    ("Heart", "Free, forever", "No Pro version, no subscription. Support is optional."),   # build13 (András)
)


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
            self.setToolTip(detail or headline)
            return
        ready = [tile.dot.tone == "success" for tile in (home.account, home.game, home.files)]
        if all(ready):
            self.set("Connected · This PC is ready", "success")
        else:
            self.set(f"Connected · {sum(ready)} of 3 ready", "warning" if any(t.dot.tone == "warning" for t in
                                                                          (home.account, home.game, home.files))
                     else "neutral")
        self.setToolTip("This PC: account, ARK and server files")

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
        column.addLayout(head)
        for tile in (home.account, home.game, home.files):
            column.addWidget(tile)
        self.panel = Popover(self, holder, "notes", width=PANEL_WIDTH)
        self.panel.chevron = self.chevron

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
        widget, layout = page()
        margins = layout.contentsMargins()   # a welcome that fits one screen: a little less room below
        layout.setContentsMargins(margins.left(), margins.top(), margins.right(), 24)
        layout.setSpacing(20)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        # What's happening now, above everything (round 2), each only while it is: a world running here as a
        # slim bar, a friend's world you're in, and a world moving between PCs.
        self.hero = None
        self.visit = None
        self.now_box = QWidget()   # hidden while nothing happens, so no empty gap sits above the welcome
        cards = QVBoxLayout(self.now_box)
        cards.setSpacing(16)
        cards.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.now_box)
        self.cards = cards
        if ctx.hosting is not None:
            self.hero = self._build_hero()
            cards.addWidget(self.hero)
            self.visit = VisitCard(ctx)
            cards.addWidget(self.visit)
            self.handoff = HandoffCard(ctx, compact=True)
            cards.addWidget(self.handoff)
        # The welcome: the hero card (András's words, Start a world, Report a problem, the hills).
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
        layout.addWidget(self.holiday)
        self.belled = set()

        self.setup = None
        self.show_setup = None
        if ctx.ui is not None:
            from .guide import SetupCard
            self.setup = SetupCard(ctx, ctx.ui, lambda index=None: ctx.window.open_guide(index))

        layout.addWidget(self.how_it_works())
        self.link_card = LinkCard(ctx) if ctx.device is not None else None
        if self.link_card:
            layout.addWidget(self.link_card)
        # Get ready to play and Good to know: two half cards side by side, one under the other when narrow.
        self.pair_holder = QWidget()
        self.pair = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.pair_holder)
        self.pair.setContentsMargins(0, 0, 0, 0)
        self.pair.setSpacing(PAIR_GAP)
        if self.setup is not None:
            self.pair.addWidget(self.setup, 1)
            # Hidden once, never lost: the card comes back from here while setup isn't finished.
            self.show_setup = button("Getting started", self.bring_back_setup, "ghost", "Sparkle")
            self.show_setup.setToolTip("Show the getting-ready steps again")
            self.how_actions.insertWidget(0, self.show_setup)
        self.pair.addWidget(self.good_to_know(), 1)
        layout.addWidget(self.pair_holder)
        layout.addStretch(1)   # spare height goes below the cards, never into them (a wide, tall window)

        for source in (ctx.hosting, ctx.preparation):
            if source is not None:
                source.changed.connect(self.refresh)
        if ctx.device is not None:
            ctx.device.changed.connect(lambda *_: self.refresh())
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
        if event.type() == QEvent.Type.Resize and watched.objectName() == "qt_scrollarea_viewport":
            self.arrange()   # the window narrowed while the page kept its width: stack the cards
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
        for row in (self.pair, self.steps_box):
            if row.direction() != direction:
                row.setDirection(direction)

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

    # How it works and Good to know ----------------------------------------------------------
    def how_it_works(self):
        """No outer card (design review): a heading row with this PC's status pill at its right, then three
        step cards, each a picture tile on the left and a numbered title over its words on the right."""
        frame = QWidget()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.how_title = label("How it works", "card-title")
        top.addWidget(self.how_title)
        # A quiet way to the full story on sharever.app (build13, András), shown once that page exists.
        from .. import HOW_IT_WORKS_PATH
        self.how_detail = button("How it works in detail", self.open_how_detail, "link")
        self.how_detail.setToolTip("Opens sharever.app in your browser")
        self.how_detail.setVisible(bool(HOW_IT_WORKS_PATH))
        top.addWidget(self.how_detail, 0, Qt.AlignmentFlag.AlignBaseline)
        top.addStretch(1)
        self.how_actions = QHBoxLayout()
        self.how_actions.setSpacing(10)
        top.addLayout(self.how_actions)
        top.addWidget(self.connection, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)
        self.steps_box = steps = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        steps.setSpacing(PAIR_GAP)
        self.steps = []
        for number, (picture, title, line) in enumerate(HOW_IT_WORKS, 1):
            step = QFrame()
            step.setObjectName("card")
            inner = QHBoxLayout(step)
            inner.setContentsMargins(16, 16, 16, 16)
            inner.setSpacing(16)
            inner.addWidget(StepPicture(picture), 0, Qt.AlignmentFlag.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(6)
            head = QHBoxLayout()
            head.setSpacing(10)
            badge = label(str(number), "step-number")
            badge.setFixedSize(26, 26)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            head.addWidget(badge)
            head.addWidget(label(title, "row-heading"), 1)
            words.addLayout(head)
            words.addWidget(label(line, "muted", wrap=True))
            words.addStretch(1)
            inner.addLayout(words, 1)
            steps.addWidget(step, 1)
            self.steps.append(step)
        layout.addLayout(steps)
        self.how = frame
        return frame

    def open_how_detail(self):
        from .. import HOW_IT_WORKS_PATH
        if HOW_IT_WORKS_PATH:
            self.ctx.open_web(HOW_IT_WORKS_PATH)

    def good_to_know(self):
        """Four points: rows with lines between them beside the checklist; once the checklist is gone, four
        columns inside the card (tile, title and words stacked), so the page stays one screen tall."""
        frame, layout = card(spacing=0, margins=(26, 20, 26, 8))
        layout.addWidget(label("Good to know", "card-title"))
        layout.addSpacing(6)
        self.good_rows = QWidget()
        rows = QVBoxLayout(self.good_rows)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        for index, (glyph, title, line) in enumerate(GOOD_TO_KNOW):
            if index:
                rows.addWidget(divider())
            row = QHBoxLayout()
            row.setContentsMargins(0, 6, 0, 6)   # four rows since build13: they still sit beside the checklist
            row.setSpacing(14)
            row.addWidget(IconTile(glyph), 0, Qt.AlignmentFlag.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(label(title, "row-heading"))
            words.addWidget(label(line, "small", wrap=True))
            row.addLayout(words, 1)
            rows.addLayout(row)
        layout.addWidget(self.good_rows)
        self.good_columns = QWidget()
        columns = QHBoxLayout(self.good_columns)
        columns.setContentsMargins(0, 10, 0, 12)
        columns.setSpacing(28)
        for glyph, title, line in GOOD_TO_KNOW:
            column = QVBoxLayout()
            column.setSpacing(6)
            column.addWidget(IconTile(glyph))
            column.addSpacing(4)
            column.addWidget(label(title, "row-heading", wrap=True))
            column.addWidget(label(line, "small", wrap=True))
            column.addStretch(1)
            columns.addLayout(column, 1)
        layout.addWidget(self.good_columns)
        self.good_columns.hide()
        layout.addStretch(1)   # beside a taller card: the rows stay at the top
        self.good = frame
        return frame

    def lay_out_good_to_know(self):
        alone = self.setup is None or self.setup.isHidden()
        if self.good_columns.isHidden() == alone:
            self.good_columns.setVisible(alone)
            self.good_rows.setVisible(not alone)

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
        self.pill = Pill("Stopped")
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

    def eventFilter(self, watched, event):
        """A click on the hero card (not on its button) opens the running world's page."""
        from PySide6.QtCore import QEvent
        if watched is self.hero and event.type() == QEvent.Type.MouseButtonRelease \
                and event.button() == Qt.MouseButton.LeftButton and self.ctx.view.running:
            self.ctx.open_view(HOSTING)
            return True
        return super().eventFilter(watched, event)

    def primary_action(self):
        ctx = self.ctx
        view = ctx.view
        if view.running and view.evidence.join_target is not None:
            ctx.hosting.request_join()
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
        if self.setup is not None:
            self.setup.refresh()
            self.show_setup.setVisible(not self.setup.wanted and ctx.ui.setup_hidden
                                       and not getattr(ctx.ui, "ready_done", False) and self.setup.remaining() > 0)
        self.lay_out_good_to_know()
        if self.link_card:
            # The setup card's first step covers linking, so the big pairing card only shows without it.
            self.link_card.setVisible(not linked and (self.setup is None or not self.setup.wanted))  # even while it folds away

        if device is not None:
            self.account.set(*device.summary())
        else:
            self.account.set("Not available", "Account linking is off in this build", "neutral")

        prep = ctx.preparation
        if prep is not None:
            found = prep.client_found()
            if found is None:
                self.game.set("Checking…", "Looking in your Steam libraries", "neutral")
            elif found:
                self.game.set("1 found · ARK: Survival Evolved", "Found in Steam", "success")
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
                self.files.set("Downloading" + percent, detail, "warning", moving=not measured)
            elif prep.ready:
                self.files.set("Ready to host", "ARK server checked and good to go", "success")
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
            summary = self.refresh_visit(summary)
            self.now_box.setVisible(any(not card.isHidden() for card in (self.hero, self.visit, self.handoff)))
        elif prep is not None and not prep.ready:
            summary = "Download server files to host worlds from this PC."
        self.summary.setText(summary)
        self.connection.refresh()
        self.one_message()

    def refresh_hero(self, linked):
        ctx = self.ctx
        view = ctx.view
        word, tone, _ = view.status()
        self.pill.set(word, tone)
        active = view.running or word in ("Starting", "Saving", "Stopping", "Preparing")
        reveal(self.hero, bool(active), animate=self.isVisible())   # the slim bar: only while something happens
        self.starting = word == "Starting"
        self.update_eta()
        self.sync_tick()
        self.activity.setVisible(word in ("Starting", "Saving", "Stopping", "Preparing") or ctx.hosting.joining)
        self.hint.setVisible(False)
        self.primary.setToolTip("")
        busy = ctx.hosting.busy
        if view.running:
            evidence = view.evidence
            self.hero_map.set_map(map_name(evidence.map))
            self.hero_map.show_world(evidence.world)
            self.world_title.setText(f"{view.world_title()} is running" if word == "Hosting" else view.world_title())
            players = view.players_text()
            playing = f"{players} playing" if players.isdigit() else ""
            saved = f"saved {ago(evidence.saved_at)}" if evidence.saved_at else ""
            self.world_meta.setText(" · ".join(part for part in (map_name(evidence.map), playing, saved) if part))
            if word == "Hosting":
                self.pill.set("Running", tone)   # the facts line says who is playing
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
            self.world_meta.setText("Download the ARK server files once, and friends can join worlds running on "
                                    "your PC. No rented server, no monthly bill.")
            self.primary.setText("Get this PC ready")
            return "Download server files to host worlds from this PC." if linked else None
        self.world_title.setText("No world running right now")
        self.world_meta.setText("Start one of your worlds and your friends can hop in.")
        self.hint.setText(self.first_start_hint())
        self.hint.setVisible(bool(self.hint.text()))
        self.primary.setText("Choose a world")
        return "This PC is ready to host." if linked else None

    def refresh_visit(self, summary):
        self.visit.refresh()
        self.handoff.refresh()
        network = network_of(self.ctx)
        if self.visit.isHidden():
            return summary
        name = visit_name(self.ctx, network.guest if network is not None else None)
        # The world you're in goes first; while you host, your own world stays on top.
        running = self.ctx.view.running
        hero, visit = self.cards.indexOf(self.hero), self.cards.indexOf(self.visit)
        if (visit > hero) == (not running):
            moved = self.hero if running else self.visit
            self.cards.removeWidget(moved)
            self.cards.insertWidget(min(hero, visit), moved)
        if running:
            return f"{summary} You’re also visiting {name}."
        return f"You’re visiting {name}."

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
