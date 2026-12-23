"""A world's own page (Mossort step 4): its picture, name and one main button at the top, then tabs.

Only tabs with something in them today: Overview (what a world card's details used to fold out), Saves (its
backups and save copies) and Live (what used to be Hosting: the world running on this PC). Settings, Mods and
People come later. The page keeps Hosting's place in the window (common.HOSTING), and anything asked of it that
it doesn't have itself is the Live tab's (``__getattr__``), so Hosting's controls stay where code looks for
them.
"""

import logging
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from ..components import Emblem, Pill, button, card, divider, icon, label, plain_tip, spaced_icon, square_icon, tip_words
from ..pages import header, page
from ..theme import TabStrip
from .common import WORLDS
from .hosting import HostingView
from .state import map_name
from ..painting import ends_painters

log = logging.getLogger(__name__)

TILE = 84   # the picture tile at the top (radius 16, emblem 62)
BANNER_MIN = 176
PREPARED_FOR_S = 20.0   # a page filled ahead (the pointer on a card) is shown as is if clicked within this
BANNER_SHADE = "#2A0A0E"


class BannerCard(QFrame):
    """The world page's header card (round 3 map art): the card's dithered gradient, and the map's banner at its
    right, bottom aligned, as tall as the card and never cropped, faded in from the left (in map_art, once per
    size). Drawn once per size; until the picture is decoded the gradient shows alone, then it fades in."""

    def __init__(self):
        super().__init__()
        self.setObjectName("bannerCard")
        self.setMinimumHeight(BANNER_MIN)
        self.map_name = ""
        self._cache = {}
        self._old = None
        self._mix = 1.0
        self._fade = None
        from .. import map_art
        map_art.store().ready.connect(self._ready)

    def set_map(self, name):
        if name != self.map_name:
            self.map_name = name
            self.update()

    def request(self):
        from ..map_art import banner_key
        return ("banner", banner_key(self.map_name), self.width(), self.height(), round(self.devicePixelRatioF(), 3))

    def _ready(self, request_key):
        try:
            if request_key != self.request():
                return
        except RuntimeError:
            return
        from ..components import reduces_motion
        if self.isVisible() and not reduces_motion():
            from ..frame_clock import ClockAnimation
            from ..map_art import FADE_MS
            self._old = self.picture(None)
            if self._fade is None:
                self._fade = ClockAnimation(self)
                self._fade.setStartValue(0.0)
                self._fade.setEndValue(1.0)
                self._fade.valueChanged.connect(self._faded)
                self._fade.finished.connect(self._faded_in)
            self._fade.setDuration(FADE_MS)
            self._fade.stop()
            self._mix = 0.0
            self._fade.start()
        self.update()

    def _faded(self, value):
        self._mix = float(value)
        self.update()

    def _faded_in(self):
        self._old, self._mix = None, 1.0
        self.update()

    @ends_painters
    def picture(self, art):
        from PySide6.QtCore import QPointF, QRectF
        from PySide6.QtGui import QPainter, QPainterPath, QPen, QColor
        from ..components import SURFACES
        from ..theme import dithered_gradient
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio, art.cacheKey() if art is not None else None)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        if len(self._cache) > 8:
            self._cache.clear()
        width, height = self.width(), self.height()
        device_w, device_h = max(1, round(width * ratio)), max(1, round(height * ratio))
        shade = dithered_gradient(device_w, device_h, QPointF(0, 0), QPointF(device_w, device_h * 0.18),
                                  ((0, SURFACES["hero"]), (0.46, SURFACES["hero"]), (1, BANNER_SHADE)))
        shade.setDevicePixelRatio(ratio)
        picture = QPixmap(device_w, device_h)
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        corners = QPainterPath()
        corners.addRoundedRect(QRectF(0, 0, width, height).adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
        painter.save()
        painter.setClipPath(corners)
        painter.drawImage(QPointF(0, 0), shade)
        if art is not None:
            art_w = art.width() / art.devicePixelRatio()
            painter.drawImage(QPointF(width - art_w, 0), art)
        painter.restore()
        painter.setPen(QPen(QColor(255, 255, 255, 23), 1))
        painter.drawPath(corners)
        painter.end()
        self._cache[key] = picture
        return picture

    @ends_painters
    def paintEvent(self, event):
        from PySide6.QtGui import QPainter
        from .. import map_art
        art = map_art.store().get(*self.request()) if self.width() > 0 and self.height() > 0 else None
        painter = QPainter(self)
        if self._old is not None and self._mix < 1.0:
            painter.drawPixmap(0, 0, self._old)
            painter.setOpacity(self._mix)
        painter.drawPixmap(0, 0, self.picture(art))
TABS = (("overview", "Overview"), ("settings", "Settings"), ("mods", "Mods"), ("people", "People"),
        ("saves", "Saves"), ("live", "Live"))
WORLD_TABS = ("overview", "settings", "mods", "people", "saves")   # every world's page (plan rev35); Live: running here
NO_SAVES = "No saves on this PC yet."
SAVES_SHOWN = 5   # the newest backups on the Saves tab; All backups… shows every one


def short_date(text):
    """ "03 Dec 2026 (9 days ago)" -> "Dec 3" (this year) or "Dec 3, 2025"."""
    from datetime import datetime
    try:
        day = datetime.strptime(text.split(" (")[0].strip(), "%d %b %Y")
    except ValueError:
        return ""
    words = f"{day.strftime('%b')} {day.day}"
    return words if day.year == datetime.now().year else f"{words}, {day.year}"


class Panes(QStackedWidget):
    """The tabs' bodies, as tall as the one shown: a short Overview never stretches to Live's height."""

    def __init__(self):
        super().__init__()
        self.currentChanged.connect(lambda _index: self.updateGeometry())

    def sizeHint(self):
        current = self.currentWidget()
        return current.sizeHint() if current is not None else super().sizeHint()

    def minimumSizeHint(self):
        current = self.currentWidget()
        return current.minimumSizeHint() if current is not None else super().minimumSizeHint()


def top_aligned(card_frame):
    holder = QWidget()
    column = QVBoxLayout(holder)
    column.setContentsMargins(0, 0, 0, 0)
    column.addWidget(card_frame)
    column.addStretch(1)
    return holder


STOPS_NOW = "This PC is saving and stopping the world. You can start it again in a moment."
NOT_KNOWN = "Connect is checking what this world is doing. You can start it in a moment."
EDIT_TABS = ("settings", "mods", "people")
_HISTORY = []


def player_history():
    """The one PlayerHistory of this PC (who played the worlds hosted here), read when first needed."""
    if not _HISTORY:
        from ..local import Paths
        from ..player_history import PlayerHistory
        _HISTORY.append(PlayerHistory(Paths.for_user().state / "players-seen.json"))
    return _HISTORY[0]   # a web world's tabs that read and save on sharever.app


def one_line(text):
    """The first sentence of ``text``, for a one-line reason under a world's name."""
    text = " ".join(str(text).split())
    for end in (". ", "! ", "? "):
        if end in text:
            return text.split(end, 1)[0] + end.strip()
    return text


class WorldPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.hosting_view = HostingView(ctx, embedded=True)
        self.key = None          # the Worlds card this page shows, or None for the world running here
        self.card = None         # ...and that card (its details, its main button)
        self.cancels = False     # the main button is Cancel start: this world starts here
        self.chosen = False      # a card was just opened: the next arrival keeps it
        self.created = None      # a world just made with New world (its id, lower case): one line says what's next
        self.setObjectName("page")
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.back = button("Worlds", lambda: ctx.open_view(WORLDS), "link", "Back")
        self.back.setAccessibleName("Back to Worlds")
        layout.addWidget(self.back, 0, Qt.AlignmentFlag.AlignLeft)
        from .create_world import CREATED_LINE
        self.created_line = label(CREATED_LINE, "row-title", wrap=True)
        self.created_line.hide()
        layout.addWidget(self.created_line)
        # The world's newest save looks damaged and is held (world_saves): one line, read off the UI thread.
        from .damaged_save import HELD_LINE
        self.held_line = label(HELD_LINE, "small", wrap=True)
        self.held_line.setObjectName("heldLine")
        self.held_line.hide()
        layout.addWidget(self.held_line)

        # Round 3: the header is a banner card with the map's picture at its right (map art v1).
        self.banner = BannerCard()
        top = QHBoxLayout(self.banner)
        top.setContentsMargins(28, 24, 28, 24)
        top.setSpacing(20)
        self.tile = Emblem("", radius=16)
        self.tile.setFixedSize(TILE, TILE)
        top.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignTop)
        # The small edit badge on the picture: the world picture picker (round 2, step 9).
        self.edit_picture = QPushButton(self.tile)
        self.edit_picture.setObjectName("pictureEdit")
        self.edit_picture.setIcon(icon("edit", "text", 14))
        self.edit_picture.setFixedSize(26, 26)
        self.edit_picture.move(TILE - 26 - 4, TILE - 26 - 4)
        self.edit_picture.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_picture.setAccessibleName("Change picture")
        self.edit_picture.setToolTip("Change picture")
        self.edit_picture.clicked.connect(self.change_picture)
        words = QVBoxLayout()
        words.setSpacing(6)
        self.eyebrow = label("", "eyebrow")
        self.eyebrow.setObjectName("eyebrow")
        words.addWidget(self.eyebrow)
        self.title = label("", "title", wrap=True)
        self.title.setAccessibleName("World")
        words.addWidget(self.title)
        state = QHBoxLayout()
        state.setSpacing(10)
        self.state = Pill("Stopped")
        state.addWidget(self.state)
        self.meta = label("", "page-subtitle", wrap=True)
        state.addWidget(self.meta, 1)
        words.addLayout(state)
        top.addLayout(words, 1)
        # The main buttons: the Live tab's own (Save, Stop, Join) while it is this world's, else the card's.
        self.actions = QHBoxLayout()
        self.actions.setSpacing(10)
        for name in ("save", "stop", "stop_start", "join"):
            control = getattr(self.hosting_view, name, None)
            if control is not None:
                self.actions.addWidget(control)
        self.main = button("Start", self.press_main, "primary", "Play")
        self.main.setProperty("scale", "large")   # the big accent button (Mossort review)
        self.main.hide()
        self.actions.addWidget(self.main)
        # build13 feedback: on a problem the page says why in one line and offers one way out.
        self.fix = button("Fix it", self.fix_problem, "primary", "Wrench")
        self.fix.setProperty("scale", "large")
        self.fix.setToolTip("See what went wrong and how to fix it")
        self.fix.hide()
        self.actions.addWidget(self.fix)
        # The ⋯ menu (Worlds step 1, boards 21-22): Rename, the save action that fits, Delete or Leave.
        from ..popover import PopMenu
        from .world_menu import WorldMenu
        self.world_menu = WorldMenu(self)
        self.more = button("", None, "ghost", "More")
        square_icon(self.more, 42)   # as tall as the large buttons beside it
        self.more.setAccessibleName("More for this world")
        self.more.setToolTip("More")
        self.more_menu = PopMenu(self.more)
        self.more.clicked.connect(self.open_more)
        self.more.hide()
        self.actions.addWidget(self.more)
        buttons = QHBoxLayout()   # under the words (round 3 banner): the big Start first
        buttons.setContentsMargins(0, 8, 0, 0)
        buttons.addLayout(self.actions)
        buttons.addStretch(1)
        words.addLayout(buttons)
        # Why the main button can't be pressed, in one muted line under it.
        self.why = label("", "small", wrap=True)
        self.why.setMaximumWidth(420)
        self.why.setMaximumHeight(self.why.fontMetrics().lineSpacing() * 2 + 2)
        self.why.hide()
        words.addWidget(self.why, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.banner)

        self.tabs = TabStrip()
        self.tab_buttons = {key: self.tabs.add(key, text, lambda k=key: self.show_tab(k)) for key, text in TABS}
        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(0, 0, 0, 0)
        tab_row.addWidget(self.tabs)
        tab_row.addStretch()
        self.tab_bar = QWidget()
        self.tab_bar.setLayout(tab_row)
        layout.addWidget(self.tab_bar)

        self.body = Panes()
        self.overview = QWidget()   # holds Overview's own two cards: no card around cards
        self.overview_layout = QVBoxLayout(self.overview)
        self.overview_layout.setContentsMargins(0, 0, 0, 0)
        self.overview_layout.setSpacing(16)
        self.saves, self.saves_layout = card(spacing=12, margins=(28, 24, 28, 24))
        self.panes = {"overview": top_aligned(self.overview), "saves": top_aligned(self.saves), "live": self.hosting_view}
        for key in ("settings", "mods", "people"):   # read only for now (Worlds step 1)
            holder = QWidget()
            column = QVBoxLayout(holder)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(16)
            setattr(self, f"{key}_layout", column)
            self.panes[key] = top_aligned(holder)
        for pane in self.panes.values():
            self.body.addWidget(pane)
        layout.addWidget(self.body)
        layout.addStretch(1)
        self.tab = "live"
        self.settings_tab = self.mods_tab = self.people_tab = None
        self._kept_tabs = {}
        hosting = getattr(ctx, "hosting", None)
        if hosting is not None:
            hosting.changed.connect(self.sync)
            hosting.completed.connect(self.sync)   # the Live tab fills its buttons again then: the header after it
        clock = getattr(self.hosting_view, "clock", None)
        if clock is not None:
            # The Live tab's "saved 4 min ago" ages on its own clock (only while it is on screen); the header
            # copies that line, so it follows the same tick instead of waiting for a hosting change.
            clock.timeout.connect(self.sync)
        self.show_live()

    def __getattr__(self, name):
        live = self.__dict__.get("hosting_view")
        if live is None or not name or name.startswith("_"):
            raise AttributeError(name)
        return getattr(live, name)

    # Which world ------------------------------------------------------------------------------
    def running_key(self):
        """The Worlds card of the world running on this PC, if Worlds has one."""
        view = getattr(self.ctx, "view", None)
        if view is None or not view.running:
            return None
        worlds = getattr(getattr(self.ctx, "window", None), "views", None)
        current = getattr(getattr(view, "evidence", None), "world", None)
        if not worlds or current is None:
            return None
        return ("local", current) if ("local", current) in worlds[WORLDS].rows_by_key() else None

    def picture_world(self):
        """The world whose picture the header shows: its card's, else the world running here."""
        if self.key is not None:
            return self.key
        view = getattr(self.ctx, "view", None)
        return getattr(getattr(view, "evidence", None), "world", None) if view is not None and view.running else None

    def show_picture(self):
        world = self.picture_world()
        if world is not None:
            self.tile.show_world(world)
        else:
            self.tile.world = None
            self.tile.set_emblem("rex", animate=False)
        self.edit_picture.setVisible(world is not None)

    def change_picture(self):
        from .picture_picker import open_picker
        return open_picker(self.window(), self.picture_world(), self.tile)

    def is_live(self):
        """True when this page shows the world running (or getting ready) here: the Live tab is its."""
        return self.key is None or self.key == self.running_key()

    def show_world(self, key, card):
        """Open a world's page from its Worlds card."""
        ready = self.ready_for(key, card)
        self.key, self.card, self.chosen = key, card, True
        tab = "live" if self.is_live() else "overview"
        if ready and tab == self.tab:
            self.sync()   # filled ahead, when the pointer came onto its card: the click only shows it
            return
        self.tab = tab
        self.fill()

    def prepare_world(self, key, card):
        """Fill the page for a world ahead (the pointer on its card), while the page is not on screen, so a
        click on the card only shows it (design, round 3)."""
        if self.isVisible() or self.ready_for(key, card):
            return
        self.key, self.card = key, card
        self.tab = "live" if self.is_live() else "overview"
        self.fill()
        self.prepared = (key, id(card), time.monotonic())

    def ready_for(self, key, card):
        prepared = getattr(self, "prepared", None)
        return prepared is not None and prepared[:2] == (key, id(card)) \
            and time.monotonic() - prepared[2] < PREPARED_FOR_S and self.key == key and self.card is card

    def show_live(self):
        """Open what used to be Hosting: the world running here, on its Live tab."""
        self.key, self.card = None, None
        self.tab = "live"
        self.fill()

    def arrive(self):
        """MainWindow.open_view(HOSTING): a card opened just now keeps its world, anything else shows Live."""
        if self.chosen:
            self.chosen = False
            return
        self.show_live()

    # Filling ---------------------------------------------------------------------------------
    def tabs_shown(self):
        shown = []
        if self.card is not None and getattr(self.card, "build_details", None) is not None:
            shown.append("overview")
        if self.source() is not None:
            shown += ["settings", "mods", "people", "saves"]
        elif self.card is not None and getattr(self.card, "saves", None):
            shown.append("saves")
        if self.is_live():
            shown.append("live")
        return shown

    def fill(self):
        self.prepared = None
        shown = self.tabs_shown()
        if self.tab not in shown:
            self.tab = shown[0] if shown else "live"
        for key, control in self.tab_buttons.items():
            control.setVisible(key in shown)
        self.tab_bar.setVisible(len(shown) > 1)   # one tab is no choice: just its page
        self.clear(self.overview_layout)
        self.clear(self.saves_layout)
        self.keep_edit_tabs()
        for key in ("settings", "mods", "people"):
            self.clear(getattr(self, f"{key}_layout"))
        for key in EDIT_TABS:
            if key not in self._kept_tabs:
                setattr(self, f"{key}_tab", None)   # cleared with the layout
        self.tab_buttons["mods"].setText("Mods")
        if self.source() is not None:
            try:
                self.fill_world_tabs()
            except Exception:   # noqa: BLE001 - one world's tabs never break the page
                log.exception("World tabs couldn’t be shown")
        if "overview" in shown:
            self.add_host_tools()
            try:
                self.card.build_details(self.overview_layout)
            except Exception:   # noqa: BLE001 - one world's details never break the page
                log.exception("World details couldn’t be shown")
                self.overview_layout.addWidget(label("Couldn’t load this world. Refresh Worlds and try again.", "small",
                                                     wrap=True))
        self.check_held()
        self._backups_token = None
        inline = self.fill_backups() if "saves" in shown else False
        if "saves" in shown and not self.card.saves and not inline:
            self.saves_layout.addWidget(label(NO_SAVES, "small", wrap=True))
        if "saves" in shown:
            for text, run in self.card.saves:
                if inline and text[0] == "Backups":
                    text = ("All backups", "All backups…", "Every copy kept on this PC, and cleaning up old ones.")
                row = QHBoxLayout()
                row.addWidget(label(text[0], "row-title"))
                row.addStretch()
                row.addWidget(button(text[1], run, "secondary"))
                self.saves_layout.addLayout(row)
                if len(text) > 2:
                    self.saves_layout.addWidget(label(text[2], "small", wrap=True))
        self.tabs.select(self.tab)
        self.body.setCurrentWidget(self.panes[self.tab])
        self.sync()

    def players_part(self, source):
        """Who plays now and who played before. The list is read on the PC that runs the world only."""
        from .world_players import WorldPlayers
        here = self.key is not None and self.key == self.running_key()
        host = getattr(self.ctx, "hosting", None) if here else None
        local = self.local_world()
        web = source[1] if source[0] == "web" else {}
        key = local.key if local is not None else str(web.get("worldId") or "")
        running = here or web.get("status") in ("running", "live")
        return WorldPlayers(host if host is not None and hasattr(host, "admin") else None, player_history(), key,
                            running, self.world_menu.toast)

    def add_host_tools(self):
        """Save now and a message to everyone for a world running on a friend's PC (owner or admin)."""
        from .world_host import RemoteHostTools, running_elsewhere
        here = self.key is not None and self.key == self.running_key()
        if running_elsewhere(self.source(), here):
            self.overview_layout.addWidget(RemoteHostTools(self.source(), getattr(self.ctx, "social", None),
                                                           self.world_menu.call, self.world_menu.toast))

    def fill_backups(self):
        """The newest backups of the world kept on this PC, each with Go back to this save (the current save is
        kept as a backup first; not while the world runs). They are read off the UI thread: "Loading backups…"
        until then. True when the world has a list here (its All backups… row)."""
        world = self.local_world() if self.source() is not None else None
        hosting = getattr(self.ctx, "hosting", None)
        self.restores = []
        if world is None or hosting is None or not hasattr(hosting, "snapshots"):
            return False
        from ..background import read_later
        from .worlds import LOADING_BACKUPS
        box = QWidget()
        box.setObjectName("backupsBox")
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        column.addWidget(label("Backups", "card-title"))
        loading = label(LOADING_BACKUPS, "small")
        column.addWidget(loading)
        self.saves_layout.insertWidget(0, box)
        token = self._backups_token = object()
        key = world.key

        def shown(items):
            if token is not self._backups_token:   # the page was filled again meanwhile
                return
            loading.hide()
            loading.deleteLater()
            self.show_backups(box, column, world, list(items or []))

        def failed(_error):
            log.warning("Backups couldn’t be read")
            shown([])

        read_later(self, "backups", lambda: list(hosting.snapshots(key) or []), shown, failed)
        return True

    def show_backups(self, box, column, world, items):
        from .worlds import (backup_blocked_reason, backup_rows, backups_running, restore_backup, share_held,
                             world_owner)
        if not items:
            if self.card is not None and not self.card.saves:
                column.addWidget(label(NO_SAVES, "small", wrap=True))
            else:
                box.hide()
            return
        reason = backup_blocked_reason(self.ctx)
        running = backups_running(self.ctx, world)
        owner = world_owner(self.ctx, world)
        share = (lambda seq, w=world: share_held(self.ctx, w, seq, then=self.refill_after_step)) if owner else None
        self.restores = backup_rows(column, items[:SAVES_SHOWN], reason,
                                    lambda seq, w=world: restore_backup(self.window(), self.ctx, w, seq), share,
                                    running=running, can_go_back=owner)
        if reason and not running:
            column.addWidget(label(reason, "small", wrap=True))
        column.addWidget(divider())

    def check_held(self):
        """Show HELD_LINE when this page's world's newest copy is held. The copies are read on a thread."""
        world = self.local_world() if self.source() is not None else None
        hosting = getattr(self.ctx, "hosting", None)
        if world is None or hosting is None or not hasattr(hosting, "snapshots"):
            self.held_line.hide()
            return
        from ..background import read_later
        key = world.key

        def newest_held():
            items = hosting.snapshots(key) or []
            return bool(items) and getattr(items[0], "held", False) is True   # newest first

        def shown(held):
            current = self.local_world() if self.source() is not None else None
            self.held_line.setVisible(bool(held) and current is not None and current.key == key)

        read_later(self, "held", newest_held, shown)

    def refill_after_step(self):
        """Fill the page again once the hosting step just asked for has ended (a hold cleared)."""
        hosting = getattr(self.ctx, "hosting", None)
        if hosting is None or not hasattr(hosting, "completed"):
            return
        from .damaged_save import after_step
        after_step(hosting, lambda error: self.fill())

    def source(self):
        """("web", summary) or ("local", World) for the card's world, or None."""
        source = getattr(self.card, "source", None) if self.card is not None else None
        return source if isinstance(source, tuple) and len(source) == 2 else None

    def edit_source(self):
        """Where the Settings, Mods and People tabs read and write: sharever.app for each of its worlds, also one
        kept on this PC. Its card is a local one from its first start on, and those tabs turned read-only then."""
        source = self.source()
        summary = getattr(self.card, "web_summary", None) if source is not None and source[0] == "local" else None
        return ("web", summary) if summary else source

    def why_not(self):
        """Why this sharever.app world can't be changed right now; "" for a world only on this PC."""
        from .world_tabs import GONE, NOT_READ
        kind, world = self.source()
        if kind != "local" or not getattr(world, "studio", False):
            return ""
        return GONE if getattr(self.card, "deleted_on_web", False) else NOT_READ

    def worlds_view(self):
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        return views[WORLDS] if views else None

    def local_world(self):
        """The World on this PC for the card's world: itself, or the one a web world becomes here."""
        kind, world = self.source()
        if kind == "local":
            return world
        view = self.worlds_view()
        return view.web_world(world) if view is not None and hasattr(view, "web_world") else None

    def fill_world_tabs(self):
        from ..world_config import world_settings_text
        from . import world_tabs
        source = self.edit_source()
        world = self.local_world()
        texts = {"GameUserSettings.ini": None, "Game.ini": None}
        if world is not None:
            for index, name in enumerate(texts):
                text = world_settings_text(world, index)
                # A web world this PC never hosted has no copy here: "" would read as all the game's defaults.
                texts[name] = None if text == "" and source[0] == "web" else text
        kept, self._kept_tabs = self._kept_tabs, {}
        for key, tab in kept.items():
            setattr(self, f"{key}_tab", tab)
            getattr(self, f"{key}_layout").addWidget(tab)
        if source[0] == "web":
            # Every setting and the mod list, editable (build13 feedback): read from sharever.app only once
            # the tab opens, so filling the page ahead (the pointer on a card) never calls the site.
            if self.tab in EDIT_TABS:
                self.open_edit_tab(self.tab)
        else:
            world_tabs.fill_settings(self.settings_layout, texts, self.why_not())
        view = self.worlds_view()
        prepared = []
        if world is not None and view is not None and hasattr(view, "world_mods"):
            prepared = list(view.world_mods(world) or [])
        rows = world_tabs.mod_rows(source, prepared)
        count = world_tabs.mod_count(source, prepared)
        if source[0] != "web":
            world_tabs.fill_mods(self.mods_layout, rows, count, self.why_not())
        self.tab_buttons["mods"].setText(f"Mods · {count}" if count else "Mods")
        # No "Manage people on sharever.app" (build12, the owner): people and invites come into Connect.
        if source[0] != "web":
            world_tabs.fill_people(self.people_layout, source, None, self.new_world, self.why_not())
            if self.tab == "people":
                self.open_edit_tab("people")

    def new_world(self):
        """New world, from a world that lives only on this PC (its People tab)."""
        window = getattr(self.ctx, "window", None)
        worlds = getattr(window, "views", {})
        from .common import WORLDS
        try:
            view = worlds[WORLDS]
        except (KeyError, IndexError, TypeError):
            return
        if hasattr(view, "open_create"):
            view.open_create()

    @staticmethod
    def clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                WorldPage.clear(item.layout())

    def keep_edit_tabs(self):
        """The open Settings and Mods tabs of the same world, taken out before the page is filled again (a
        Worlds refresh rebuilds the card): changes not saved yet stay, and the site isn't read again."""
        self._kept_tabs = {}
        source = self.edit_source()
        for key in EDIT_TABS:
            tab = getattr(self, f"{key}_tab", None)
            if tab is None or source is None or source[0] != "web" \
                    or str(source[1].get("worldId") or "") != tab.world_id:
                continue
            getattr(self, f"{key}_layout").removeWidget(tab)
            self._kept_tabs[key] = tab

    def open_edit_tab(self, key):
        source = self.edit_source()
        if key not in EDIT_TABS or source is None or getattr(self, f"{key}_tab", None) is not None:
            return
        if source[0] != "web":
            if key == "people":   # a world of this PC only: who plays it, read when the tab opens
                self.people_tab = self.players_part(source)
                self.people_layout.addWidget(self.people_tab)
            return
        if key == "settings":
            from .world_settings import WorldSettingsTab
            view = getattr(self.ctx, "view", None)
            running = bool(view is not None and getattr(view, "running", False) and self.is_live())
            tab = WorldSettingsTab(source, self.world_menu.call, self.world_menu.toast, running)
        elif key == "mods":
            from .world_mods import WorldModsTab
            tab = WorldModsTab(source, self.world_menu.call, self.world_menu.toast)
            # Mods part E hook: this PC's updates of the world's server mods, when it hosts the world (board 18)
            from .mods_host import attach_to
            attach_to(tab, self.ctx)
            # Mods Follow hook: the shared list the world uses, and its newer revision with What changed
            from .mods_follow import attach_follow
            attach_follow(tab, self.ctx)
        else:
            from .world_people import WorldPeopleTab
            tab = WorldPeopleTab(source, getattr(self.ctx, "social", None), self.world_menu.call,
                                 self.world_menu.toast, self.players_part(source),
                                 changed=self.world_menu.reload)
        setattr(self, f"{key}_tab", tab)
        getattr(self, f"{key}_layout").addWidget(tab)

    def back_one(self):
        """The mouse's back button: out of a tab's sub-page first (Settings' Review import)."""
        tab = self._kept_tabs.get(self.tab)
        back = getattr(tab, "back_one", None)
        return bool(callable(back) and back())

    def show_tab(self, key):
        self.open_edit_tab(key)
        self.tab = key
        self.tabs.select(key)
        self.body.setCurrentWidget(self.panes[key])

    def card_gone(self):
        """True when Worlds rebuilt or removed this page's card since the page took it: its widgets are deleted.
        build11: the page kept reading a deleted card's tag on every hosting change, 174 times in two minutes,
        and each showed "Something went wrong"."""
        import shiboken6
        card = self.card
        if card is None:
            return False
        parts = [card] if isinstance(card, QWidget) else []
        parts += [getattr(card, name, None) for name in ("line", "tag", "action")]
        return any(part is not None and not shiboken6.isValid(part) for part in parts)

    def take_fresh_card(self):
        """The newest card for this page's world from Worlds; without one (the world went) the world running
        here. Returns True when the page was filled again."""
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        try:
            rows = views[WORLDS].rows_by_key() if views else {}
        except Exception:   # noqa: BLE001 - Worlds being rebuilt right now: the world running here
            rows = {}
        self.follow_key(rows)
        card = rows.get(self.key)
        if card is not None and card is not self.card:
            self.card = card
            self.fill()
            return True
        self.show_live()
        return True

    def follow_key(self, rows):
        """A sharever.app world becomes one kept on this PC during its first start here, and its card's key
        changes with it: the page stays on the world."""
        if self.key is None or self.key in rows or self.key[0] != "web":
            return
        from .worlds import uuid_key
        here = ("local", uuid_key(self.key[1]))
        if here in rows:
            self.key = here

    def follow_card(self):
        """Worlds just built rows again (WorldsView.rebuild_rows): when this page's card was one of them, take
        the new card now. Nothing happens for a page that shows the world running here, or whose card stayed."""
        if self.card is None or self.key is None:
            return False
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        try:
            rows = views[WORLDS].rows_by_key() if views else {}
        except Exception:   # noqa: BLE001 - Worlds being rebuilt right now: the next sync follows
            return False
        if rows.get(self.key) is self.card:
            return False
        return self.take_fresh_card()

    def world_running(self):
        """True when this page's world runs: here, or anywhere as its card from sharever.app says."""
        source = self.source()
        web = source[1] if source is not None and source[0] == "web" else {}
        here = self.key is not None and self.key == self.running_key()
        return bool(here or web.get("status") in ("running", "live"))

    def tell_running(self):
        """The People tab hears whether the world runs: its Who can play card waits for a stop."""
        told = getattr(getattr(self, "people_tab", None), "set_running", None)
        if callable(told):
            import shiboken6
            if shiboken6.isValid(self.people_tab):
                told(self.world_running())

    def sync(self, *_):
        """The header follows the Live tab while the page is the world running here, else its card."""
        if self.card_gone():
            self.take_fresh_card()   # fills the page again, which syncs it
            return
        self.tell_running()
        live = self.is_live()
        for name in ("save", "stop", "stop_start", "join"):
            control = getattr(self.hosting_view, name, None)
            if control is not None and not live:
                control.hide()
        if live and self.card is None:
            heading = getattr(self.hosting_view, "heading", None)
            self.title.setText(heading.text() if heading is not None else "Hosting")
            eyebrow = getattr(heading, "eyebrow", None)
            self.eyebrow.setText(eyebrow.text() if eyebrow is not None else "HOSTING")
            subtitle = getattr(self.hosting_view, "subtitle", None)
            self.meta.setText(subtitle.text() if subtitle is not None else "")
            view = getattr(self.ctx, "view", None)
            if view is not None:
                word, tone, _ = view.status()
                self.state.set(word, tone)
                self.tile.set_map(map_name(view.evidence.map) if view.running else "")
                self.banner.set_map(map_name(view.evidence.map) if view.running else "")
            self.show_picture()
            self.state.setVisible(view is not None and (view.running or getattr(self.ctx.hosting, "busy", False)))
            self.main.hide()
            self.more.hide()
            self.why.hide()
            self.fix.hide()
            return
        title, map_id, status = getattr(self.card, "inspect", ("World", "", ""))
        self.title.setText(title)
        self.eyebrow.setText("ARK: SURVIVAL EVOLVED")   # the game (Mossort review)
        place = map_name(map_id) if map_id else ""
        self.meta.setText(" · ".join(self.header_facts(place if place != title else "")))
        self.tile.set_map(place)
        self.banner.set_map(place)
        self.show_picture()
        tag = getattr(self.card, "tag", None)
        heading = self.world_header(status)
        if heading is not None:
            # Worlds step 1: one state model's words (world_state); the line under the name says where it is.
            self.state.set(heading.label, heading.tone)
            self.state.show()
            if heading.line:
                self.meta.setText(heading.line)
        elif tag is not None:
            self.state.set(tag.text.text(), tag.property("tone") or "neutral")
            self.state.show()
        else:
            self.state.hide()
        self.more.setVisible(bool(self.menu_entries()))
        source = self.source()
        new = bool(self.created) and source is not None and source[0] == "web" \
            and str(source[1].get("worldId") or "").lower() == self.created
        self.created_line.setVisible(new)
        action = getattr(self.card, "action", None)
        # The card says Starting from the press of Start until the start ends (WorldsView.starting_key).
        self.cancels = not live and self.starting_here(heading, status)
        if self.cancels:
            self.show_cancel(action)
        elif live:
            self.main.hide()
            self.live_cancel()
        elif action is not None:
            self.main.setText(action.text())
            self.main.setIcon(action.icon())
            self.main.setEnabled(action.isEnabled())
            self.main.setToolTip(action.toolTip())
            self.main.show()
            why = "" if action.isEnabled() else (action.property("why") or tip_words(action.toolTip()))
            self.say_why(why)
        else:
            # No button on the card (it stops, or its state isn't known yet): the main one stays, off, and says why.
            stops = heading is not None and heading.state == "stopping"
            self.show_main("Save and stop" if stops else "Start", spaced_icon("Stop" if stops else "Play", "text", 16),
                           STOPS_NOW if stops else NOT_KNOWN)
        self.show_problem("" if self.cancels else self.problem_here())

    def starting_here(self, heading, word):
        """True while this page's world starts on this PC, as its card says it."""
        source = self.source()
        if heading is None or source is None or heading.state != "starting":
            return False
        from .world_tabs import facts_for
        return facts_for(source, word).host_here

    def say_why(self, why):
        """The reason under the main button, on one line where it fits: a wrapped label asks for a narrow column,
        and its second line was cut off."""
        self.why.setText(why)
        self.why.setToolTip(plain_tip(why))
        self.why.ensurePolished()
        metrics = self.why.fontMetrics()
        self.why.setMinimumWidth(min(self.why.maximumWidth(), metrics.horizontalAdvance(why) + 4) if why else 0)
        self.why.setMaximumHeight(metrics.lineSpacing() * 2 + 4)
        self.why.setVisible(bool(why))

    def show_main(self, text, picture, why=""):
        """The main button with ``text``; with ``why`` it is off and the line under it gives the reason."""
        self.main.setText(text)
        self.main.setIcon(picture)
        self.main.setEnabled(not why)
        self.main.setToolTip(plain_tip(why))
        self.main.show()
        self.say_why(why)

    def show_cancel(self, action):
        """Cancel start, the start card's own (WorldsView.stop_starting), as soon as there is work to end here."""
        from .start_steps import CANCEL_LATER, can_stop_start
        why = "" if can_stop_start(getattr(self.ctx, "hosting", None)) else CANCEL_LATER
        # While the newest save comes over, the card's button has its progress ("Getting save 35%").
        progress = action.text() if why and action is not None and "%" in action.text() else ""
        self.show_main("Cancel start", QIcon(), f"{progress} · {why}" if progress else why)
        self.main.setToolTip(plain_tip(why or "End this start. The world’s last save stays as it is."))

    def live_cancel(self):
        """The Live tab's Cancel start in the header. A web start keeps hosting busy until the world is up, but it can
        be ended all the while (hosting.stop_starting), like on the start card; else the reason is shown."""
        from .start_steps import CANCEL_LATER, STOPPABLE_KINDS
        control = getattr(self.hosting_view, "stop_start", None)
        shown = control is not None and not control.isHidden()
        if shown and getattr(getattr(self.ctx, "hosting", None), "web_kind", None) in STOPPABLE_KINDS:
            control.setEnabled(True)
        why = CANCEL_LATER if shown and not control.isEnabled() else ""
        self.say_why(why)

    def problem_here(self):
        """One line on what went wrong with this page's world on this PC, or "" (build13 feedback: the page of
        a world that crashed said Ready while the sidebar said Attention)."""
        view = getattr(self.ctx, "view", None)
        if view is None or not hasattr(view, "status") or self.source() is None:
            return ""
        try:
            word = view.status()[0]
            world = self.local_world()
        except Exception:   # noqa: BLE001 - no problem line rather than a broken page
            return ""
        evidence = getattr(view, "evidence", None)
        if word != "Needs attention" or world is None or evidence is None or evidence.world != world.key:
            return ""
        text = getattr(self.hosting_view, "error", "") or evidence.message or "The server stopped unexpectedly."
        return one_line(text)

    def show_problem(self, text):
        self.fix.setVisible(bool(text))
        self.main.setProperty("kind", "secondary" if text or self.cancels else "primary")
        self.main.style().unpolish(self.main)
        self.main.style().polish(self.main)
        if text:
            self.state.set("Needs attention", "error")
            self.state.show()
            self.meta.setText(text)
            self.meta.setToolTip(plain_tip(text))   # the server's own words

    def fix_problem(self):
        """Help with this problem looked up: its reason and its code."""
        text = self.problem_here()
        code = self.hosting_view.problem_code() if hasattr(self.hosting_view, "problem_code") else None
        self.ctx.open_help(text, code, "hosting")

    def menu_entries(self):
        """[(MenuItem, action name)] for this page's world, or [] (the world running here without a card)."""
        source = self.source()
        if source is None:
            return []
        from .world_menu import items
        try:
            return items(source, getattr(self.card, "inspect", ("", "", ""))[2], self.ctx)
        except Exception:   # noqa: BLE001 - no menu rather than a broken page
            log.exception("World menu couldn’t be worked out")
            return []

    def open_more(self):
        from ..components import icon
        menu = self.more_menu
        menu.clear()
        for item, name in self.menu_entries():
            tint = "error" if item.danger and item.enabled else "secondary"
            action = menu.addAction(icon(item.icon, tint, 16), item.text)
            action.setEnabled(item.enabled)
            action.setToolTip(item.why)
            action.triggered.connect(lambda checked=False, n=name: self.world_menu.run(n))
        from .world_share import add_to_menu   # Share this world’s setup (mods, settings or all of it)
        add_to_menu(menu, self)
        if not menu.isEmpty():
            menu.open()

    def world_header(self, word=""):
        """world_state.Header for the card's world, or None without a source."""
        source = self.source()
        if source is None:
            return None
        from .. import world_state
        from .world_tabs import facts_for
        try:
            return world_state.header(facts_for(source, word))
        except Exception:   # noqa: BLE001 - the card's own tag is shown instead
            log.exception("World state couldn’t be worked out")
            return None

    def header_facts(self, place):
        """The sub line's plain facts: map · how it plays · when it was made, only those Connect has."""
        from PySide6.QtWidgets import QLabel
        values = {}
        for item in self.overview.findChildren(QLabel):
            name = item.accessibleName()
            if item.property("role") == "fact-value" and ": " in name:
                key, value = name.split(": ", 1)
                values[key] = value
        play = values.get("Play style", values.get("Play", ""))
        mode = "PvE" if play.startswith("PvE") else "PvP" if play.startswith("PvP") else ""
        created = short_date(values.get("Created", ""))
        return [part for part in (place, mode, f"Created {created}" if created else "") if part]

    def press_main(self):
        if self.card_gone():
            self.take_fresh_card()
        if self.cancels:
            view = self.worlds_view()
            if view is not None:
                view.stop_starting()
                self.sync()
            return
        action = getattr(self.card, "action", None)
        if action is not None:
            action.click()
            self.sync()

    def refresh(self, *_):
        if self.card_gone():
            self.take_fresh_card()
            return
        if self.card is not None:
            fresh = getattr(getattr(self.ctx, "window", None), "views", None)
            rows = fresh[WORLDS].rows_by_key() if fresh else {}
            self.follow_key(rows)
            if self.key in rows and rows[self.key] is not self.card:
                self.card = rows[self.key]   # Worlds rebuilt the card: its newest details and button
                self.fill()
                return
        self.sync()
        if self.is_live() and hasattr(self.hosting_view, "refresh"):
            self.hosting_view.refresh()
            if self.card is not None:
                self.live_cancel()   # it switched its Cancel start off again (hosting is busy with this start)
