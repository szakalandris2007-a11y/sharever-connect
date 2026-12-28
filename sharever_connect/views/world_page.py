"""A world's own page (Mossort step 4): its picture, name and one main button at the top, then tabs.

Only tabs with something in them today: Overview (what a world card's details used to fold out), Saves (its
backups and save copies) and Live (what used to be Hosting: the world running on this PC). Settings, Mods and
People come later. The page keeps Hosting's place in the window (common.HOSTING), and anything asked of it that
it doesn't have itself is the Live tab's (``__getattr__``), so Hosting's controls stay where code looks for
them.
"""

import logging
import time

import shiboken6
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from ..components import Emblem, button, icon, label, plain_tip, spaced_icon, square_icon, still, tip_words
from ..page_trail import go_up
from ..pages import page
from ..plain_buttons import QPushButton
from ..theme import TabStrip
from ..world_truth import WorldTruth
from .common import WORLDS
from .hosting import HostingView
from .run_pill import RunPill, since
from .state import map_name
from .unsaved import Guard, NotInUse, OldSettings
from ..painting import ends_painters
from .start_join import WAITS, WORDS, words_for

log = logging.getLogger(__name__)

PICTURE = (150, 84)   # the header's own picture: the map with the world's emblem, as on its card
PICTURE_NARROW = (112, 63)   # ...with the buttons under the words
BANNER_MIN = 100
WHY_LEAST = 240     # the least room the reason under a world's name takes
BANNER_WORDS = 520  # the header's buttons sit beside its words where picture, name and state keep this much
PREPARED_FOR_S = 20.0   # a page filled ahead (the pointer on a card) is shown as is if clicked within this
BANNER_SHADE = "#2A0A0E"
WORDS_SHARE = 0.65   # a picture wider than this share of the card lies under the words...
SCRIM = ((0, 0.9), (0.55, 0.78), (0.85, 0.6), (1, 0.25))   # ...and is shaded this much from left to right


class BannerCard(QFrame):
    """A card with a map's banner (round 3 map art; Friends' empty page): the card's dithered gradient, and the banner at
    its right, bottom aligned, as tall as the card and never cropped, faded in from the left (in map_art, once per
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
        self._held = map_art.Held()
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
            if request_key != self.request() or self._held.request_key == request_key:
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
        from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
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
            # A narrow card has the picture under its words: shaded there, so grey and red words stay readable.
            under = min(1.0, max(0.0, (art_w / width - WORDS_SHARE) / 0.2))
            if under > 0:
                scrim = QLinearGradient(0, 0, width, 0)
                for at, alpha in SCRIM:
                    colour = QColor(SURFACES["hero"])
                    colour.setAlphaF(alpha * under)
                    scrim.setColorAt(at, colour)
                painter.fillRect(QRectF(0, 0, width, height), scrim)
        painter.restore()
        painter.setPen(QPen(QColor(255, 255, 255, 23), 1))
        painter.drawPath(corners)
        painter.end()
        self._cache[key] = picture
        return picture

    @ends_painters
    def paintEvent(self, event):
        from PySide6.QtGui import QPainter
        art = self._held.get(*self.request()) if self.width() > 0 and self.height() > 0 else None
        painter = QPainter(self)
        if self._old is not None and self._mix < 1.0:
            painter.drawPixmap(0, 0, self._old)
            painter.setOpacity(self._mix)
        painter.drawPixmap(0, 0, self.picture(art))


class HeaderCard(QFrame):
    """A world's header (0.5.6, the owner: no picture behind the buttons): a plain card with a soft red light from its
    left, behind the world's own small picture. Drawn once per size."""

    def __init__(self):
        super().__init__()
        self.setObjectName("worldHeader")
        self.setMinimumHeight(BANNER_MIN)
        self.resized = None   # called with every new size
        self._cache = {}

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if self.resized is not None:
            self.resized()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        from PySide6.QtCore import QPointF, QRectF
        from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
        from ..components import SURFACES
        from ..theme import dithered_gradient
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio)
        picture = self._cache.get(key)
        if picture is None:
            self._cache.clear()
            wide, tall = max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))
            light = dithered_gradient(wide, tall, QPointF(0, 0), QPointF(wide, tall * 0.18),
                                      ((0, BANNER_SHADE), (0.55, SURFACES["hero"]), (1, SURFACES["hero"])))
            light.setDevicePixelRatio(ratio)
            picture = QPixmap(wide, tall)
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            painter = QPainter(picture)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
            painter.save()
            painter.setClipPath(shape)
            painter.drawImage(QPointF(0, 0), light)
            painter.restore()
            painter.setPen(QPen(QColor(255, 255, 255, 23), 1))
            painter.drawPath(shape)
            painter.end()
            self._cache[key] = picture
        painter = QPainter(self)
        painter.drawPixmap(0, 0, picture)


class HeaderActions(QFrame):
    """The header's buttons, side by side: there while at least one of them is. No frame around them (the owner, 25 Dec)."""

    def __init__(self):
        super().__init__()
        self.setObjectName("headerActions")
        self.line = QHBoxLayout(self)
        self.line.setContentsMargins(0, 0, 0, 0)
        self.line.setSpacing(8)
        self.buttons = []

    def add(self, control):
        self.buttons.append(control)
        self.line.addWidget(control)
        control.installEventFilter(self)

    def eventFilter(self, _watched, event):   # noqa: N802
        if event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent) and self.parentWidget() is not None:
            self.setVisible(any(not control.isHidden() for control in self.buttons))
        return False


TABS = (("overview", "Overview"), ("settings", "Settings"), ("mods", "Mods"), ("people", "People"),
        ("saves", "Saves"), ("live", "Live"))
WORLD_TABS = ("overview", "settings", "mods", "people", "saves")   # every world's page (plan rev35); Live: running here
NO_SAVES = "No save on this PC yet"   # the world has been saved, but this PC has none of its saves


class Panes(QStackedWidget):
    """The tabs' bodies, as tall as the one shown: a short Overview never stretches to Live's height."""

    def __init__(self):
        super().__init__()
        self.currentChanged.connect(lambda _index: self.updateGeometry())

    def hasHeightForWidth(self):   # noqa: N802
        """Qt would answer with the tallest tab opened so far, also a hidden one: the page then went on, black and
        empty, far below a short tab (23 Dec, the owner). The hints below give the shown tab's height instead."""
        return False

    def as_tall(self, size):
        """``size`` with the height the shown tab needs at this width."""
        current = self.currentWidget()
        if current.hasHeightForWidth() and self.width() > 0:
            size.setHeight(current.heightForWidth(self.width()))
        return size

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.updateGeometry()

    def sizeHint(self):
        current = self.currentWidget()
        return self.as_tall(current.sizeHint()) if current is not None else super().sizeHint()

    def minimumSizeHint(self):
        current = self.currentWidget()
        return self.as_tall(current.minimumSizeHint()) if current is not None else super().minimumSizeHint()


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
    unsaved = Signal()   # a tab's changes that wait for Save changes may be others now (views/unsaved.py)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.guard = Guard(self)             # asks before changes that aren't saved are left behind
        self.old_settings = OldSettings(ctx, self)
        self.old_settings.changed.connect(self.show_not_in_use)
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
        self.back = button("Worlds", lambda: go_up(ctx, WORLDS), "link", "Back")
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

        # The header: the world's own picture, its name and state, and its buttons.
        self.banner = HeaderCard()
        self.banner.resized = self.fit_banner
        top = QHBoxLayout(self.banner)
        top.setContentsMargins(18, 18, 18, 18)
        top.setSpacing(20)
        self.tile = Emblem("", radius=12)
        self.tile.band = self.tile.band_alone = True
        top.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        # The small edit badge on the picture: the world picture picker (round 2, step 9).
        self.edit_picture = QPushButton(self.tile)
        self.edit_picture.setObjectName("pictureEdit")
        self.edit_picture.setIcon(icon("edit", "text", 12))
        self.edit_picture.setFixedSize(22, 22)
        self.size_picture(PICTURE)
        self.edit_picture.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_picture.setAccessibleName("Change picture")
        self.edit_picture.setToolTip("Change picture")
        self.edit_picture.clicked.connect(self.change_picture)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addStretch(1)
        # The game's name waits for a second game (hidden: with one game it only took a line).
        self.eyebrow = label("", "eyebrow")
        self.eyebrow.setObjectName("eyebrow")
        self.eyebrow.hide()
        words.addWidget(self.eyebrow)
        self.title = label("", "world-title", wrap=True)
        self.title.setAccessibleName("World")
        words.addWidget(self.title)
        state = QHBoxLayout()
        state.setSpacing(10)
        self.state = RunPill("Stopped")
        state.addWidget(self.state)
        self.meta = label("", "small", wrap=True)
        state.addWidget(self.meta, 1)
        words.addLayout(state)
        self.banner_line = QBoxLayout(QBoxLayout.Direction.LeftToRight)   # words, then the buttons beside them
        self.banner_line.setSpacing(16)
        self.banner_line.addLayout(words, 1)
        top.addLayout(self.banner_line, 1)
        # The main buttons: the Live tab's own (Save, Stop, Join) while it is this world's, else the card's.
        self.actions = HeaderActions()
        for name in ("save", "stop", "stop_start", "join"):
            control = getattr(self.hosting_view, name, None)
            if control is not None:
                self.actions.add(control)
        self.main = button("Start", self.press_main, "primary", "Play")
        self.main.setProperty("scale", "large")   # the big accent button (Mossort review)
        self.main.hide()
        self.actions.add(self.main)
        # build13 feedback: on a problem the page says why in one line and offers one way out.
        self.fix = button("Fix it", self.fix_problem, "primary", "Wrench")
        self.fix.setProperty("scale", "large")
        self.fix.setToolTip("See what went wrong and how to fix it")
        self.fix.hide()
        self.actions.add(self.fix)
        # The ⋯ menu (Worlds step 1, boards 21-22): Rename, the save action that fits, Delete or Leave.
        from ..popover import PopMenu
        from .world_menu import WorldMenu
        self.world_menu = WorldMenu(self)
        self.more = button("", None, "secondary", "More")
        square_icon(self.more, 42)   # as tall as the large buttons beside it
        self.more.setAccessibleName("More for this world")
        self.more.setToolTip("More")
        self.more_menu = PopMenu(self.more, "worldMenu")
        self.more.clicked.connect(self.open_more)
        self.more.hide()
        self.actions.add(self.more)
        buttons = QHBoxLayout()
        buttons.addWidget(self.actions)
        buttons.addStretch(1)
        self.banner_line.addLayout(buttons)
        # Why the main button can't be pressed, in muted words under the world's state: as many lines as they need.
        self.why = label("", "small", wrap=True)
        self.why.setMaximumWidth(420)
        self.why.hide()
        why = QHBoxLayout()   # its real width, so its height is right too: aligned left it got a narrower guess
        why.addWidget(self.why, 1)
        why.addStretch(0)
        words.addLayout(why)
        words.addStretch(1)
        layout.addWidget(self.banner)
        # The start's steps, or why it didn't go ahead, for this page's world, above the tabs so every tab has them.
        # Worlds makes both cards and says what is on them; each sits in a holder this page shows and hides.
        self.start_boxes = []
        for _ in range(2):
            box = QWidget()
            inner = QVBoxLayout(box)
            inner.setContentsMargins(0, 0, 0, 0)
            box.hide()
            layout.addWidget(box)
            self.start_boxes.append(box)
        # A friend's world this PC joins or is in: what to pick in ARK, and Leave world. Join is pressed here, and
        # only Home said the rest (24 Dec walk: ARK opened and this page stayed as it was).
        from .network import VisitCard
        self.way_in = VisitCard(ctx, named=False)
        self.way_in_box = QWidget()
        inner = QVBoxLayout(self.way_in_box)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(self.way_in)
        self.way_in_box.hide()
        layout.addWidget(self.way_in_box)
        # Your own world while ARK can't know you as its admin: one line and the button that changes it.
        from .own_admin import NotAdminCard
        self.not_admin = NotAdminCard(ctx, lambda *a: self.world_menu.call(*a), lambda *a: self.world_menu.toast(*a))
        layout.addWidget(self.not_admin)
        self.not_in_use = NotInUse()   # it runs, and what was saved meanwhile waits for its next start
        layout.addWidget(self.not_in_use)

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
        self.saves = QWidget()
        self.saves_layout = QVBoxLayout(self.saves)
        self.saves_layout.setContentsMargins(0, 0, 0, 0)
        self.saves_layout.setSpacing(16)
        self.saves_tab = None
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
        self.filled = self.host_tools = self.saves_tab = None
        self.local_parts = {}   # what Settings, Mods and People of a world kept only here were filled with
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

    def fit_banner(self):
        """The buttons beside the words, or under them where both don't fit."""
        way = QBoxLayout.Direction
        beside = self.banner.width() >= BANNER_WORDS + self.buttons_width()
        wanted = way.LeftToRight if beside else way.TopToBottom
        if self.banner_line.direction() != wanted:
            self.banner_line.setDirection(wanted)
            self.banner_line.setSpacing(16 if beside else 12)
            self.size_picture(PICTURE if beside else PICTURE_NARROW)

    def size_picture(self, size):
        """The picture, with Change picture on its emblem's corner."""
        self.tile.setFixedSize(*size)
        self.edit_picture.move(14 + Emblem.BAND_EMBLEM - 16, size[1] - 12 - 16)

    def buttons_width(self):
        """What the buttons on the banner take side by side."""
        shown = [item for item in self.actions.buttons if not item.isHidden()]
        return sum(max(item.minimumWidth(), item.sizeHint().width()) + 8 for item in shown)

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
        if key != self.key and not self.guard.may_go(lambda: self.open_world(key)):
            self.chosen = True   # the page stays: open_view, which comes next, leaves it as it is
            return
        window = getattr(self.ctx, "window", None)
        if key != self.key and hasattr(window, "trail") and window.stack.currentWidget().isAncestorOf(self):
            window.trail.leaving()   # from one world's page straight to another's
        ready = self.ready_for(key, card)
        self.key, self.card, self.chosen = key, card, True
        tab = "live" if self.is_live() else "overview"
        if ready and tab == self.tab:
            self.sync()   # filled ahead, when the pointer came onto its card: the click only shows it
            return
        self.tab = tab
        self.fill()

    def open_world(self, key):
        """The world asked for while changes were waiting, now that they are saved."""
        view = self.worlds_view()
        if view is not None:
            view.select(key)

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

    def world_key(self):
        """The key of this page's world as a start is filed under it (worlds.start_key), or ""."""
        from .worlds import start_key
        return start_key(self.key[1]) if self.key is not None else ""

    def starts_here_now(self):
        """True while this page's world starts on this PC (WorldsView.starting_key, the cards' own answer)."""
        view = self.worlds_view()
        key = view.starting_key() if view is not None and hasattr(view, "starting_key") else None
        return bool(key and key == self.world_key())

    def show_start(self):
        """The start's steps, and why a start didn't go ahead, when they are about this page's world. A page without
        a card (the world running here) shows whatever goes on."""
        view = self.worlds_view()
        if view is None or not hasattr(view, "steps_for"):
            return
        mine = self.world_key()
        blocked = view.web.blocked or {}
        from .worlds import start_key
        for box, part, key in zip(self.start_boxes, (view.steps.widget, view.blocked.widget),
                                  (view.steps_for, start_key(blocked.get("worldId")))):
            if part.parentWidget() is not box:
                box.layout().addWidget(part)
            box.setVisible(not part.isHidden() and (self.key is None or key == mine))
        # A start is told once on the page: by its steps when they show, else by the Live tab.
        above = not self.start_boxes[0].isHidden() and not view.steps.failed
        if hasattr(self.hosting_view, "set_bar_above") and hasattr(self.hosting_view, "roster"):
            self.hosting_view.set_bar_above(above)
            self.hosting_view.set_failed_above(self.says_failed())

    def show_not_admin(self):
        """Not on People, which says it with its own button."""
        if self.tab == "people":
            self.not_admin.show_for(None)   # also an answer that is still on its way shows nothing there
        else:
            self.not_admin.show_for(self.edit_source() if self.card is not None else None)

    def show_way_in(self):
        """The visit's card, only on the page of the world it is about."""
        source = self.edit_source() if self.card is not None else None   # also a crew world with a copy here
        world = str(source[1].get("worldId") or "").lower() if source is not None and source[0] == "web" else ""
        mine = bool(world) and self.way_in.world() == world
        if mine:
            self.way_in.refresh()
        self.way_in_box.setVisible(mine and not self.way_in.isHidden())

    def says_failed(self):
        """True while the card above says why the last start of this page's world didn't finish."""
        view = self.worlds_view()
        return bool(view is not None and hasattr(view, "steps") and view.steps.failed
                    and not self.start_boxes[0].isHidden())

    def starting_card(self):
        """(key, card) of the world that starts here before its server runs, or None: nothing is live yet, so the
        page without a card would say no world runs while the world's own card says it starts."""
        view, here = self.worlds_view(), getattr(self.ctx, "view", None)
        if view is None or here is None or here.running or not hasattr(view, "starting_key"):
            return None
        starting = view.starting_key()
        if not starting:
            return None
        from .worlds import start_key
        return next(((key, card) for key, card in view.rows_by_key().items() if start_key(key[1]) == starting), None)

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
        starting = self.starting_card()
        if starting is not None:
            self.show_world(*starting)
            self.chosen = False
            return
        self.show_live()

    def place(self):
        """What the page shows, for the way back to it (page_trail)."""
        return (self.key, self.tab) if self.key is not None else None

    def go_to(self, place):
        """This world again, on the tab it was left on. False when it is gone."""
        key, tab = place
        view = self.worlds_view()
        if view is None or key not in view.rows_by_key():
            return False
        view.select(key)
        if self.key == key and tab != self.tab and tab in self.tabs_shown():
            self.show_tab(tab)
        return True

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

    def filled_with(self):
        """Which world, kept where, the page is filled for: while this stays the same, newer facts go in place."""
        source = self.edit_source()
        if self.card is None or source is None:
            return None
        kind, world = source
        local = self.source()[0]
        return kind, local, str(world.get("worldId") if kind == "web" else world.key), \
            tuple(sorted(name[0] for name, _run in getattr(self.card, "saves", None) or ()))

    def fill(self):
        """Put the world on the page. The same world again (its card was built anew, a step ended) keeps what is
        there and only changes what differs; everything is laid out in one frame (still)."""
        self.prepared = None
        shown = self.tabs_shown()
        if self.tab not in shown:
            self.tab = shown[0] if shown else "live"
        now = self.filled_with()
        same = now is not None and now == self.filled
        self.filled = now
        with still(self):
            for key, control in self.tab_buttons.items():
                control.setVisible(key in shown)
            self.tab_bar.setVisible(len(shown) > 1)   # one tab is no choice: just its page
            if not same:
                self.empty_tabs()
            self.show_not_admin()
            if self.source() is not None:
                try:
                    self.fill_tabs(same)
                except Exception:   # noqa: BLE001 - one world's tabs never break the page
                    log.exception("World tabs couldn’t be shown")
            if "overview" in shown:
                self.add_host_tools()
                try:
                    self.card.build_details(self.overview_layout)
                except Exception:   # noqa: BLE001 - one world's details never break the page
                    log.exception("World details couldn’t be shown")
                    self.clear(self.overview_layout)
                    self.filled = None
                    self.overview_layout.addWidget(label("Couldn’t load this world. Refresh Worlds and try again.",
                                                         "small", wrap=True))
            self.check_held()
            if "saves" in shown:
                self.fill_saves()
            else:
                self.clear(self.saves_layout)
                self.saves_tab = None
            self.tabs.select(self.tab)
            self.body.setCurrentWidget(self.panes[self.tab])
            self.sync()
        self.unsaved.emit()

    def empty_tabs(self):
        """Another world comes: everything the page holds of the last one goes."""
        self.clear(self.overview_layout)
        self.clear(self.saves_layout)
        self.host_tools = self.saves_tab = None
        self.local_parts = {}
        self.keep_edit_tabs()
        for key in EDIT_TABS:
            self.clear(getattr(self, f"{key}_layout"))
        for key in EDIT_TABS:
            if key not in self._kept_tabs:
                setattr(self, f"{key}_tab", None)   # cleared with the layout
        self.tab_buttons["mods"].setText("Mods")

    def fill_tabs(self, same):
        self.fill_world_tabs(same)
        if self.respawn_place is not None and shiboken6.isValid(self.respawn_place):
            self.respawn_place.renew()   # it became, or stopped being, a world its creator can plan for on this PC

    def no_saves(self):
        """Why the Saves tab is empty: the world was never saved, or its saves are on other PCs."""
        from .worlds import no_save_words, uuid_key, web_save_words
        source = self.source()
        if source is None:   # its card is just being built again
            return NO_SAVES
        kind, world = source
        if kind == "web":
            return web_save_words(world) or NO_SAVES
        view = self.worlds_view()
        listed = view.web.worlds if view is not None else ()
        return NO_SAVES if world.has_verified_save else no_save_words(
            world, next((w for w in listed if uuid_key(w.get("worldId")) == world.key), None))

    def players_part(self, source):
        """Who plays now and who played before. The list is read on the PC that runs the world only."""
        from .world_players import WorldPlayers
        here = self.key is not None and self.key == self.running_key()
        host = getattr(self.ctx, "hosting", None) if here else None
        local = self.local_world()
        web = source[1] if source[0] == "web" else {}
        key = local.key if local is not None else str(web.get("worldId") or "")
        # Not while it starts: ARK answers nobody yet, and its list would say the server is busy.
        running = (here and not self.starts_here_now()) or web.get("status") in ("running", "live")
        hosting = getattr(self.ctx, "hosting", None)
        saves = (lambda: list(hosting.snapshots(key) or [])) if local is not None and hasattr(
            hosting, "snapshots") else None
        return WorldPlayers(host if host is not None and hasattr(host, "admin") else None, player_history(), key,
                            running, self.world_menu.toast, lists=hosting, saves=saves)

    def add_host_tools(self):
        """Save now and a message to everyone for a world running on a friend's PC (owner or admin), above the
        tiles; they go when it stops there."""
        from .world_host import RemoteHostTools, running_elsewhere
        here = self.key is not None and self.key == self.running_key()
        there = self.host_tools if self.host_tools is not None and shiboken6.isValid(self.host_tools) else None
        if not running_elsewhere(self.source(), here):
            if there is not None:
                self.overview_layout.removeWidget(there)
                there.hide()
                there.deleteLater()
            self.host_tools = None
        elif there is None:
            self.host_tools = RemoteHostTools(self.source(), getattr(self.ctx, "social", None),
                                              self.world_menu.call, self.world_menu.toast)
            self.overview_layout.insertWidget(0, self.host_tools)

    def fill_saves(self):
        """The Saves tab: the saves kept on this PC on a timeline, and a crew world's copies on other PCs."""
        from .world_saves_tab import SavesTab
        source = self.source()
        web = (source[1] if source[0] == "web" else getattr(self.card, "web_summary", None)) if source else None
        handover = next((run for text, run in getattr(self.card, "saves", None) or () if text[0] == "Save copies"),
                        None)
        world = self.local_world() if source is not None else None
        if self.saves_tab is not None and shiboken6.isValid(self.saves_tab) \
                and self.saves_tab.renew(world, web=web, handover=handover):
            return
        self.clear(self.saves_layout)
        self.saves_tab = SavesTab(self, world, web=web, handover=handover)
        self.saves_layout.addWidget(self.saves_tab)

    @property
    def restores(self):
        """The Go back buttons shown now (none until the saves are read)."""
        return self.saves_tab.restores if self.saves_tab is not None else []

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

    def fill_world_tabs(self, same=False):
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
        kept, self._kept_tabs = ({} if same else self._kept_tabs), {}
        for key, tab in kept.items():
            setattr(self, f"{key}_tab", tab)
            getattr(self, f"{key}_layout").addWidget(tab)
        if source[0] == "web":
            # Every setting and the mod list, editable (build13 feedback): read from sharever.app only once
            # the tab opens, so filling the page ahead (the pointer on a card) never calls the site.
            if self.tab in EDIT_TABS:
                self.open_edit_tab(self.tab)
        elif self.differs("settings", (texts, self.why_not())):
            world_tabs.fill_settings(self.settings_layout, texts, self.why_not(), self.password_row,
                                     self.make_respawn_place)
        truth = WorldTruth(world, source[1] if source[0] == "web" else None, getattr(self.ctx, "hosting", None),
                           getattr(self.ctx, "client_mods", None))
        count = truth.mods
        if source[0] != "web":
            rows = world_tabs.mod_rows(source, truth.mod_list or ())
            if self.differs("mods", (rows, count, self.why_not())):
                world_tabs.fill_mods(self.mods_layout, rows, count, self.why_not())
        said = f"Mods · {count}" if count else "Mods"
        if self.tab_buttons["mods"].text() != said:
            self.tab_buttons["mods"].setText(said)
        # No "Manage people on sharever.app" (build12, the owner): people and invites come into Connect.
        if source[0] != "web" and self.differs("people", (repr(source[1]), self.world_running(), self.why_not())):
            self.people_tab = None
            world_tabs.fill_people(self.people_layout, source, None, self.new_world, self.why_not())
            if self.tab == "people":
                self.open_edit_tab("people")

    def differs(self, part, facts):
        """True when a tab of a world kept only here must be filled again; its old rows are gone then."""
        if self.local_parts.get(part) == facts:
            return False
        if part in self.local_parts:
            self.clear(getattr(self, f"{part}_layout"))
        self.local_parts[part] = facts
        return True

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
                    or str(source[1].get("worldId") or "") != getattr(tab, "world_id", None):   # none: a world only here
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
            tab = WorldSettingsTab(source, self.world_menu.call, self.world_menu.toast, running, self.password_row,
                                   self.make_respawn_place)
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
                                 changed=self.world_menu.reload, ingame=getattr(self.ctx, "hosting", None))
        setattr(self, f"{key}_tab", tab)
        getattr(self, f"{key}_layout").addWidget(tab)
        if key != "people":
            told = getattr(getattr(self.ctx, "social", None), "world_updated", None)
            if hasattr(told, "connect"):   # a save from another tab or page: this one shows it, at its revision
                told.connect(tab.world_updated)
            tab.saved.connect(lambda t=tab: self.guard.tab_saved(t))
            tab.waiting.connect(lambda t=tab: self.tab_waiting(t))

    def password_row(self, **look):
        """The server password's row of this world, or None."""
        view = self.worlds_view()
        return view.password_row(self.local_world(), **look) if hasattr(view, "password_row") else None

    respawn_place = None   # where the Settings tab has the rows that respawn wild creatures

    def make_respawn_place(self):
        from .wild_respawn import place_for
        self.respawn_place = place_for(self)
        return self.respawn_place

    def open_creatures(self):
        """The world's creatures, over its page (from Overview)."""
        from .world_creatures import open_creatures
        return open_creatures(self)

    def has_creatures(self):
        """Whether this world's creatures can be chosen: a world of sharever.app, whose lines the server keeps."""
        source = self.edit_source()
        return source is not None and source[0] == "web"

    def tab_waiting(self, tab):
        self.guard.tab_waiting(tab)
        self.unsaved.emit()

    def drop_tab(self, tab):
        """Changes the player gave up go with their tab. On screen again, it is read anew."""
        for key in EDIT_TABS:
            if getattr(self, f"{key}_tab", None) is tab:
                setattr(self, f"{key}_tab", None)
                if self.isVisible() and self.tab == key:
                    self.open_edit_tab(key)
        if shiboken6.isValid(tab):
            tab.hide()
            tab.deleteLater()

    def back_one(self):
        """The mouse's back button: out of a tab's sub-page first (Settings' Review import)."""
        tab = getattr(self, f"{self.tab}_tab", None) if self.tab in EDIT_TABS else None
        back = getattr(tab, "back_one", None)
        return back() if callable(back) else False

    def show_tab(self, key):
        with still(self):
            self.open_edit_tab(key)
            self.tab = key
            self.tabs.select(key)
            self.body.setCurrentWidget(self.panes[key])
            self.show_not_admin()
            self.tell_running()   # what the tab leaves out while the world is stopped is never drawn first
        self.unsaved.emit()

    def show_not_in_use(self):
        """The line that this world runs without what was saved meanwhile, while that is so."""
        source = self.edit_source()
        world = source[1].get("worldId") if source is not None and source[0] == "web" else None
        self.old_settings.listen()
        self.not_in_use.say(self.old_settings.line(world) if self.world_running() else "")

    def card_gone(self):
        """True when Worlds rebuilt or removed this page's card since the page took it: its widgets are deleted.
        build11: the page kept reading a deleted card's tag on every hosting change, 174 times in two minutes,
        and each showed "Something went wrong"."""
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
        tab = getattr(self, "people_tab", None)
        if tab is None or not shiboken6.isValid(tab):
            return
        told, follow = getattr(tab, "set_running", None), getattr(tab, "follow_world", None)
        if callable(told):
            told(self.world_running())
        if callable(follow):
            follow(*self.world_starting(), running=self.world_running())

    def world_starting(self):
        """(True while this page's world starts, the hosting panel when it is this PC's), for the People tab."""
        here = self.key is not None and self.key == self.running_key()
        source = self.source()
        web = source[1] if source is not None and source[0] == "web" else {}
        hosting = getattr(self.ctx, "hosting", None)
        return (self.starts_here_now() or web.get("status") == "starting",
                hosting if here and hasattr(hosting, "admin") else None)

    def sync(self, *_):
        self.sync_header()
        self.fit_banner()
        if self.saves_tab is not None and self.tab == "saves" and self.isVisible():
            self.saves_tab.follow()

    def sync_header(self):
        """The header follows the Live tab while the page is the world running here, else its card."""
        if self.card_gone():
            self.take_fresh_card()   # fills the page again, which syncs it
            return
        starting = self.starting_card() if self.key is None and self.isVisible() else None
        if starting is not None:   # a start began while the page showed that nothing runs: it is that world's now
            self.key, self.card = starting
            self.tab = "overview"
            self.fill()
            return
        self.show_start()
        self.show_way_in()
        self.tell_running()
        self.show_not_in_use()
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
                word, tone = getattr(self.hosting_view, "word", "") or word, getattr(self.hosting_view, "tone", "") or tone
                self.state.run(word, tone, view.evidence.started_at if word == "Hosting" else None)
                self.tile.set_map(map_name(view.world_map()) if view.running else "")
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
        self.meta.setText(place if place != title else "")
        self.tile.set_map(place)
        self.show_picture()
        tag = getattr(self.card, "tag", None)
        heading = self.world_header(status)
        if heading is not None:
            # Worlds step 1: one state model's words (world_state); the line under the name says where it is.
            runs = heading.state in ("running_here", "running_elsewhere")
            self.state.run(heading.label, heading.tone, since(self.ctx, self.source()) if runs else None)
            self.state.show()
            if heading.line:
                self.meta.setText(heading.line)
        elif tag is not None:
            self.state.set(tag.text.text(), tag.property("tone") or "neutral")
            self.state.show()
        else:
            self.state.hide()
        wish = getattr(self.worlds_view(), "start_join", None)
        if wish is not None and heading is not None and heading.state == "starting" and wish.waits(self.world_id()):
            self.meta.setText(f"{self.meta.text()} {WAITS}")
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
            self.main.setText(words_for(self.ctx, action.text()))   # Start and join, where this PC can play
            self.main.setIcon(action.icon())
            self.main.setEnabled(action.isEnabled())
            self.main.setToolTip(action.toolTip())
            self.main.show()
            why = "" if action.isEnabled() else (action.property("why") or tip_words(action.toolTip()))
            if action.property("offline") and self.meta.text() != action.toolTip():
                why = action.toolTip()   # another state's line stands above: why the button says Go online
            self.say_why(why)
        else:
            # No button on the card (it stops, or its state isn't known yet): the main one stays, off, and says why.
            stops = heading is not None and heading.state == "stopping"
            self.show_main("Save and stop" if stops else "Start", spaced_icon("Stop" if stops else "Play", "text", 16),
                           STOPS_NOW if stops else NOT_KNOWN)
        self.way_in.leave.setVisible(self.main.isHidden() or self.main.text() != "Leave")   # one way out, in one place
        self.show_problem("" if self.cancels else self.problem_here())

    def starting_here(self, heading, word):
        """True while this page's world starts on this PC, as its card says it."""
        source = self.source()
        if heading is None or source is None or heading.state != "starting":
            return False
        from .world_tabs import facts_for
        return facts_for(source, word).host_here

    def say_why(self, why):
        """Why the main button is off, under the world's state, on one line where it fits: a wrapped label asks for a
        narrow column, and its second line was cut off. Never so wide that the buttons can't go under the words."""
        self.why.setText(why)
        self.why.setToolTip(plain_tip(why))
        self.why.ensurePolished()
        metrics = self.why.fontMetrics()
        self.why.setMinimumWidth(min(WHY_LEAST, metrics.horizontalAdvance(why) + 4) if why else 0)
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
        if view is None or not hasattr(view, "status") or self.source() is None or self.starts_here_now():
            return ""   # while it starts, its card says so and its steps say what holds it up
        try:
            word = view.status()[0]
            world = self.local_world()
        except Exception:   # noqa: BLE001 - no problem line rather than a broken page
            return ""
        evidence = getattr(view, "evidence", None)
        if word != "Needs attention" or world is None or evidence is None:
            return ""
        if evidence.world is None and self.says_failed():
            return ""   # the card right below says it, with Try again
        if evidence.world is None and getattr(evidence, "ended_world", None) == world.key:
            return one_line(evidence.message or "The server stopped unexpectedly.")   # nothing runs any more
        if evidence.world != world.key:
            return ""
        text = getattr(self.hosting_view, "error", "") or evidence.message or "The server stopped unexpectedly."
        return one_line(text)

    def show_problem(self, text):
        self.fix.setVisible(bool(text))
        self.main.setProperty("kind", "secondary" if text or self.cancels or self.says_failed()
                              or self.main.text() == "Leave" else "primary")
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
        from ..popover import refuse
        from .world_menu import STOP_FIRST   # an item off without a reason of its own waits for the world to stop
        menu = self.more_menu
        menu.clear()
        if self.main.text() == WORDS and self.main.isEnabled() and not self.main.isHidden():
            menu.addAction(icon("Play", "secondary", 16), "Start without joining").triggered.connect(
                lambda checked=False: self.start_only())
        for item, name in self.menu_entries():
            tint = "error" if item.danger and item.enabled else "secondary"
            action = menu.addAction(icon(item.icon, tint, 16), item.text)
            refuse(action, "" if item.enabled else item.why or STOP_FIRST)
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
        from .web_worlds import offline_header
        from .world_tabs import facts_for
        try:
            return offline_header(world_state.header(facts_for(source, word)), getattr(self.card, "action", None))
        except Exception:   # noqa: BLE001 - the card's own tag is shown instead
            log.exception("World state couldn’t be worked out")
            return None

    def start_only(self):
        """Start without joining (the ⋯ menu): the PC hosts, the player doesn't play now."""
        self.press_main(join=False)

    def press_main(self, join=True):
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
            starts = self.starts(action)
            if starts and not self.guard.may_start(lambda: self.start_saved(join)):
                return
            wish = getattr(self.worlds_view(), "start_join", None) if starts and join \
                and self.main.text() == WORDS else None
            if wish is not None:
                wish.arm(self.world_id())
            action.click()
            self.sync()

    def start_saved(self, join=True):
        """Save and start, once it is saved: only while the button still starts the world. Another PC may have started
        it meanwhile, and then the button is Join."""
        if self.card_gone():
            self.take_fresh_card()
        action = getattr(self.card, "action", None)
        if action is not None and not self.cancels and self.starts(action):
            self.press_main(join)
        else:
            self.sync()

    def world_id(self):
        """This page's world as evidence and starting_key name it."""
        source = self.source()
        if source is None:
            return ""
        return source[1].key if source[0] == "local" else str(source[1].get("worldId") or "").replace("-", "").lower()

    @staticmethod
    def starts(action):
        """The card's button starts the world, some after a question of their own. It is also Join and more."""
        words = action.text()
        return action.isEnabled() and not words.startswith("Starting") and words.startswith(
            ("Start", "Clear and start here", "Use the save on this PC"))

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
