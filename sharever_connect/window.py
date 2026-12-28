"""Native Windows shell: sidebar navigation, pages, notification-area lifecycle."""

import logging
import math
import sys
import time
from dataclasses import replace
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QActionGroup, QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QMenu, QScrollArea, QSizePolicy, QSpacerItem,
    QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget, QWidgetAction,
)

from . import SITE_ORIGIN, code_ahead
from .device_protocol import AGENT_VERSION
from .crash_guard import guarded
from .plain_buttons import QPushButton, plain
from .popover import Chevron, PopMenu, refuse, refuse_native
from .components import (
    ASSETS, COLORS, TOKENS, TONES, Avatar, Backdrop, Dialog, Dot, IconButton, NavButton, SearchButton, SelectionPill,
    ToastHost, button, confirm, dialog, divider, FrameGate, icon, label, lay_out_inside, plain_canvas, repaint_now,
    stable_gutter,
)
from .overlays import NotesPanel, SearchDrop, TopSearch
from .platform import game_in_front
from .theme import PageEnter, Scrim, SmoothScroll, font as theme_font, styled_menu

log = logging.getLogger("sharever.window")
from .device_session import ConnectionState
from .layouts import shows_at
from .page_trail import PageTrail
from .launch import breathe
from .local import Event, Preferences, StateError
from . import brand, title_bar
from .platform import set_dark_caption
from .refresh_all import AppRefresh
from .shortcuts import Shortcuts
from .views.common import (
    DIAGNOSTICS, FRIENDS, GAMES, HELP, HOME, HOSTING, MODS, NEW_WORLD, SETTINGS, SUPPORT, WORLDS, Context,
    save_and_stop,
    save_now,
)
from .views.friends import FriendsView, request_toast
from .views.diagnostics import DiagnosticsView
from .client_mods_qt import ClientModsModel
from .update_qt import UpdateModel
from .updates import install_after_exit
from .views.guide import SetupGuide, SetupProgress
from .views.games import GamesView
from .views.mods_page import ModsView
from .views.help import HelpView
from .views.home import HomeView
from .views.world_page import WorldPage as HostingPage
from .views.create_world import CreateStrip, CreateWorldView
from .views.idle import AutoStop, IdleTracker
from .views.shutdown import ShutdownAdapter, ShutdownUi
from .views.network import FirewallPrompt, network_of, visit_name
from .views.note_pictures import NotePicture, face_of, picture_for
from .views.notify import Notifier
from .views.settings import SettingsView
from .views.repairs import repair
from .views.support import SupportView
from .views.state import (CrewWorldsModel, DeviceModel, HandoffModel, HostingView, PreparationModel, TransferModel,
                          ago)
from .views.ui_state import UiState
from .views.unsaved import SaveStrip, may_quit
from .views.worlds import WorldsView
from .painting import ends_painters

UPDATE_PROMISE = ("Your worlds, saves, sign-in and settings stay. It takes about a minute.")

# (page, name) in the order the sidebar shows them. Hosting shows only while a world runs or the
# server files are on their way: the rest of the time it lives behind Worlds.
NAVIGATION = ((HOME, "Home"), (WORLDS, "Worlds"), (HOSTING, "Hosting"), (SETTINGS, "Settings"), (MODS, "Mods"),
              (FRIENDS, "Friends"))   # Games comes back with the second game; until then Help opens its page
NAV_NAMES = {**dict(NAVIGATION), GAMES: "Games"}
SIGNED_IN_MS = (120, 180)   # sign-in content out, then the sidebar and Home in (signin.HOME_OUT_MS, HOME_IN_MS)
GUIDE_AFTER_SIGNIN_MS = 1500   # a new player sees Home and "You're in" before the setup guide opens
WARM_APP_MS = 1200   # after the sign-in screen has settled: Home is laid out ahead, once
ACCOUNT_FIRST_LOOK_MS = 20_000   # the account's PCs, once a little after start (a new one toasts)
LATER = ()   # sidebar items shown greyed until their version (Games opened in build13)
OFFLINE_TEXT = ("Friends see you as offline. Your PCs don’t host, and you can’t join. A world that’s already "
                "running keeps running, but friends can’t find it.")
ACCOUNT_MENU_WIDTH = 300   # px: the account menu, its choices' detail lines wrapped inside it
ONLINE_TEXT = "Friends see that you’re online and what you play, and you can join each other’s worlds."


def whats_new(layout, sections):
    """Add "New / Better / Fixed" headings with short points to ``layout``."""
    for heading, items in sections:
        title = label(heading, "row-title")
        title.setAccessibleName(f"{heading}:")
        layout.addWidget(title)
        for item in items:
            point = label(f"•  {item}", "small", wrap=True)
            point.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(point)


def nav_position(page):
    """1-based position of a page in the sidebar (its Ctrl+ shortcut)."""
    return next(index for index, (item, _) in enumerate(NAVIGATION, 1) if item == page)


class HostActivity(Enum):
    IDLE = "idle"
    ACTIVE = "active"
    UNKNOWN = "unknown"


TRAY_SIZES = (16, 20, 24, 32, 40)   # 100 % to 250 %: each from the .ico's own drawing for that size


@ends_painters
def tray_icon(base, tone=None):
    """The app icon with a small status dot in the corner, at every tray size (the dot keeps its place)."""
    if tone is None:
        return base
    icon = QIcon()
    for size in TRAY_SIZES:
        image = base.pixmap(QSize(size, size)).copy()
        image.setDevicePixelRatio(1)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = size / 32
        painter.setPen(QColor(COLORS["canvas"]))
        painter.setBrush(QColor(TONES[tone]))
        painter.drawEllipse(QPointF(25 * scale, 25 * scale), 6 * scale, 6 * scale)
        painter.end()
        icon.addPixmap(image)
    return icon


ROOMY = 0.95        # the default size opens as it is while it takes at most this much of the work area …
SMALL_SCREEN = 0.9   # … on a smaller screen the window takes this much of it, so the desktop shows around it


def opening_geometry(default, minimum, area=None, frame=(0, 0, 0, 0)):
    """(x, y, width, height) of the window's inside when it opens: ``default``, centred in the work ``area`` (x, y,
    width, height) together with its ``frame`` (left, top, right, bottom: Windows' title bar and borders). A screen
    without comfortable room for that gets 90% of its work area, never below ``minimum`` unless the area itself is
    smaller. The whole window, title bar included, always fits: on a small laptop the bar with Minimize and Close
    used to open above the screen's top edge. Without an area (no real screen) it sits at 0, 0."""
    if area is None:
        return (0, 0, *default)
    left, top, right, bottom = frame
    around = (left + right, top + bottom)
    room = (max(1, area[2] - around[0]), max(1, area[3] - around[1]))
    size = tuple(default)
    if any(default[i] + around[i] > area[2 + i] * ROOMY for i in (0, 1)):
        size = tuple(min(room[i], max(minimum[i], min(default[i], int(area[2 + i] * SMALL_SCREEN) - around[i])))
                     for i in (0, 1))
    return (area[0] + left + (room[0] - size[0]) // 2, area[1] + top + (room[1] - size[1]) // 2, *size)


def native_frame(scale):
    """(left, top, right, bottom) Windows puts around a normal window on a screen with this ``scale``, in Qt's own
    pixels, asked before the window exists. The usual sizes where Windows can't say."""
    usual = (8, 31, 8, 8)
    if sys.platform != "win32":
        return usual
    import ctypes
    from ctypes import wintypes
    try:
        box = wintypes.RECT(0, 0, 0, 0)
        style = 0x00CF0000   # WS_OVERLAPPEDWINDOW
        if not ctypes.windll.user32.AdjustWindowRectExForDpi(ctypes.byref(box), style, False, 0, round(96 * scale)):
            return usual
    except (AttributeError, OSError):
        return usual
    return tuple(math.ceil(abs(side) / scale) for side in (box.left, box.top, box.right, box.bottom))


# Status words too long for the sidebar's Hosting item; the tooltip keeps the full word.
NAV_WORDS = {"Needs attention": "Attention"}
WARM_DURING_FADE_MS = 120   # a page fade is running: try warming the next page again after this
WARM_PATIENCE = 25           # tries (x WARM_DURING_FADE_MS) a small motion may hold the warm-up back


def warm_page(page, area):
    """Style and lay out a page that is not on screen, without showing it."""
    if page is None:
        return
    page.ensurePolished()
    for child in page.findChildren(QWidget):
        child.ensurePolished()
    if page.size() != area.size():
        page.setGeometry(area)
    if page.layout() is not None:
        page.layout().activate()
    lay_out_inside(page)   # not the page on screen: it moved right after its frame was drawn, seen one frame late
    # Paint it once off screen: the first real paint no longer builds every glyph, emblem and text layout during
    # the click (the first visit to Worlds took 45 ms to draw for the fade).
    from PySide6.QtGui import QImage
    ratio = page.devicePixelRatioF()
    image = QImage(page.size() * ratio, QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.fill(0)
    page.render(image)


class FlushProbe(QWidget):
    """Lies over the content column for three paints, showing exactly what is there (measure_flush)."""

    def __init__(self, parent, picture, area):
        super().__init__(parent)
        self.picture = picture
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(area)
        self.show()
        self.raise_()

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        ratio = self.devicePixelRatioF()
        painter.scale(1 / ratio, 1 / ratio)
        painter.drawImage(0, 0, self.picture)


class _Nothing:
    """Answers anything a broken page is asked, doing nothing: the window's other parts keep working."""

    def __getattr__(self, _name):
        return self

    def __call__(self, *_args, **_kwargs):
        return self

    def __bool__(self):
        return False

    def __iter__(self):
        return iter(())


class BrokenPage(QWidget):
    """A page whose building failed: one BrokenPart, and nothing else for the window to trip over."""

    def __init__(self, name):
        super().__init__()
        from .components import BrokenPart
        from .pages import page

        self.inner, layout = page()
        layout.addWidget(BrokenPart(name))
        layout.addStretch()
        holder = QVBoxLayout(self)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(self.inner)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return _Nothing()


ABOUT_TEXT = ("Made by one person, with a lot of help from AI.\n"
              "Free forever and open source (GPL-3.0).")


class Sidebar(QWidget):
    """The sidebar's column. In a window too short for its 8 px gaps they shrink first, then the room above and
    below, so the account at the bottom is never cut (24 Dec: 7 px of it were, on a small laptop at 150 %)."""

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        column, tokens = self.layout(), TOKENS["season"]["layout"]
        if column is None:
            return
        gap, top, bottom = tokens["navPitch"] - tokens["navItem"][1], tokens["sidebarTop"], 16
        now, room = column.contentsMargins(), self.height()
        gaps = sum(shows_at(column, i) for i in range(column.count())) - 1
        rows = column.minimumSize().height() - now.top() - now.bottom() - gaps * column.spacing()
        over = rows + top + bottom + gaps * gap - room
        if over > 0:
            less = min(gap, -(-over // gaps))
            gap, over = gap - less, over - less * gaps
        if over > 0:
            above = min(top - 8, over)
            top, bottom = top - above, max(4, bottom - (over - above))
        if (gap, top, bottom) != (column.spacing(), now.top(), now.bottom()):
            column.setSpacing(gap)
            column.setContentsMargins(now.left(), top, now.right(), bottom)
            column.activate()


class _FriendsHover(QObject):
    """The pointer on the Friends sidebar item starts (and leaving it stops) the window's prepare timer. A class of
    its own, not one made inside each window: a class lives as long as Connect, and one defined per window kept
    that window (every page and model in it) alive after it closed."""

    def eventFilter(self, watched, event):   # noqa: N802 - Qt's name
        window = self.parent()
        if event.type() == QEvent.Type.Enter:
            window.friends_prepare.start(120)
        elif event.type() == QEvent.Type.Leave:
            window.friends_prepare.stop()
        return False


class MainWindow(QMainWindow):
    def __init__(self, store, diagnostics, host_activity=lambda: HostActivity.IDLE, *,
                 device_session=None, preparation=None, hosting=None, social=None, signin_auth=None):
        super().__init__()
        from .components import install_guard
        install_guard(QApplication.instance())   # also where Connect is built without __main__ (tests, tools)
        self.frame_gate = FrameGate(self)
        self.store = store
        self.diagnostics = diagnostics
        self.host_activity = host_activity
        self.preparation = preparation
        self.hosting = hosting
        self.device_session = device_session
        # The sign-in screens (round 1): shown instead of the sidebar and the pages while this PC has no key.
        # Only where Connect is given the sign-in service (``__main__``); tests and tools build without it.
        self.signin_auth = signin_auth
        self.signin = None
        self.signin_watching = False
        self.quitting = False
        self.compact = None
        self.setWindowTitle("Sharever Connect")
        self.app_icon = QIcon(str(ASSETS / "sharever.ico"))
        self.setWindowIcon(self.app_icon)
        settings = TOKENS["desktop"]
        self.setMinimumSize(*settings["minimumWindow"])
        self.resize(*settings["defaultWindow"])

        self.state_error = label("", "error", wrap=True)
        self.state_error.hide()
        self.can_save = True
        try:
            preferences = store.load()
        except StateError:
            preferences = Preferences()
            self.can_save = False
            diagnostics.record(Event.STATE_READ_FAILED)
            self.show_state_error("Couldn’t read your settings, so Connect uses the defaults. Your file is safe.")
        # One holder for every preference, so Settings switches and UI progress never overwrite each other.
        self.ui = UiState(store, preferences, writable=self.can_save)
        # World pictures chosen on this PC (round 2, step 9): every world picture follows them.
        from .components import Emblem
        from .world_pictures import WorldPictures
        self.pictures = WorldPictures(self.ui, self)
        Emblem.pictures = self.pictures
        self.pictures.changed.connect(Emblem.world_changed)
        self.open_at_default_size()
        QApplication.instance().setProperty("reduceMotion", self.preferences.reduce_motion)

        device = DeviceModel(device_session, self.record_device_state, self) if device_session is not None else None
        prep = PreparationModel(preparation, self) if preparation is not None else None
        if preparation is not None:   # Locate…'s folders, for the looks for ARK that have no Settings at hand
            from .game_discovery import set_located
            set_located(lambda: getattr(preparation, "manual", None))
        view = HostingView(hosting, prep) if hosting is not None and prep is not None else None
        self.ctx = Context(self, device, prep, hosting, view, diagnostics,
                           lambda index: self.open_view(index, focus_nav=False), self.open_web, self.ui,
                           toast=lambda *args, **kwargs: self.toast(*args, **kwargs))
        breathe()
        code_ahead.load(code_ahead.WITH_THE_WINDOW)
        breathe()
        if prep is not None and hosting is not None:
            QTimer.singleShot(20_000, self, lambda: prep.tidy(hosting))   # what an unfinished move left behind
        self.tray_target = None
        folder = getattr(store, "path", None)
        self.ctx.social = social
        # In-app reports: on by themselves once the reports/role probe says sharever.app published them
        # (server_features), with the copy-and-save dialog until then. SHAREVER_REPORTS=1 is a developer override
        # that shows them earlier, kept on this PC.
        self.reports_folder = Path(folder).parent if folder else None
        self.use_reports(getattr(getattr(social, "features", None), "available", False))
        self.friends_feed = None
        if social is not None:
            from .friends_feed import FriendsFeed
            attempts = getattr(social, "attempts", None)
            seen = attempts.with_name("friend-requests-seen.json") if attempts is not None else None
            self.friends_feed = self.ctx.friends = FriendsFeed(social, self, seen_path=seen)
            if hasattr(social, "features_known"):
                social.features_known.connect(self.features_known)   # a later yes (once the link is up)
            if hasattr(social, "crew_joined"):
                social.crew_joined.connect(self.crew_joined)   # "<name> joined <crew>", for crews you own
            if callable(getattr(social, "check_features", None)) and getattr(social, "available", False):
                # The reports/role probe once per start, off the UI thread: a yes turns in-app reports on.
                QTimer.singleShot(0, lambda: social.check_features(self.features_known))
        # Mods for friends' worlds: Steam's download tool lives in Connect's "mods" folder.
        if social is not None and folder:
            server_root = (lambda: prep.jobs.root if prep.ready else None) if prep is not None else None
            located = None
            if prep is not None:   # an ARK the player located by hand in Settings is the game for the Mods page too
                from .mod_copies import find_game
                located = lambda: find_game(tuple(prep.jobs.manual))   # noqa: E731
            self.ctx.client_mods = ClientModsModel(social, Path(folder).parent.parent / "mods", find_game=located,
                                                   parent=self, server_root=server_root)
            if prep is not None:   # server files just got ready: the hosts' mods can follow
                was_ready = [prep.ready]

                def files_changed():
                    if prep.ready != was_ready[0]:
                        was_ready[0] = prep.ready
                        if self.ctx.client_mods.lists:
                            self.ctx.client_mods.check()

                prep.changed.connect(files_changed)
            QApplication.instance().aboutToQuit.connect(self.ctx.client_mods.close)
            self.ctx.client_mods.look_for_interrupted()   # a mod download Connect was closed in: offered again
            # Back to the window after a while: the world mod lists read over 5 minutes ago are read again.
            QApplication.instance().applicationStateChanged.connect(self.client_mods_active)
        # Downloaded updates live next to the state folder, in Connect's "updates" folder.
        self.ctx.updates = UpdateModel(Path(folder).parent.parent / "updates" if folder else None, self)
        self.ctx.updates.changed.connect(self.update_changed)
        self.update_told = None          # the version a toast already announced
        self.update_requested = False    # the user clicked Update: install once it's downloaded
        self.ctx.notifier = Notifier(self.ctx, self.ui, self.deliver, self)
        self.ctx.notifier.resolved.connect(self.resolve_notes)
        self.ctx.firewall = FirewallPrompt(self.ctx, self) if hosting is not None else None
        self.ctx.crew_worlds = CrewWorldsModel(hosting) if hosting is not None else None
        self.ctx.handoff = HandoffModel(hosting) if hosting is not None else None
        self.ctx.transfers = TransferModel(hosting) if hosting is not None else None
        self.ctx.shutdown = ShutdownAdapter(hosting, self) if hosting is not None else None
        self.account_runner = None
        if signin_auth is not None and social is not None and device_session is not None:
            self.ctx.account = self.build_account(signin_auth, social, device_session, hosting)
        self.idle = IdleTracker(self.ctx, self.ui, self) if hosting is not None else None
        self.auto_stop = AutoStop(self.ctx, self.ui, self.idle, self) if self.idle is not None and view else None

        root = Backdrop()
        self.root = root
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setCentralWidget(root)
        self.top_bar = self.build_top_bar()
        self.full_screen = title_bar.FullScreen(self, self.top_bar)   # F11; never remembered
        self.search_panel   # the results under the search field exist before the first letter is typed
        outer.addWidget(self.top_bar)
        # Under the top bar: the app (sidebar and pages), or the sign-in screens while this PC has no key.
        self.shell = QStackedWidget()
        outer.addWidget(self.shell, 1)
        self.main_area = QWidget()
        layout = QHBoxLayout(self.main_area)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.shell.addWidget(self.main_area)
        self.sidebar = self.build_sidebar()
        self.keys = Shortcuts(self)   # F11, F5, the search, and Esc's last steps
        layout.addWidget(self.sidebar)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        # Need help? on the sign-in screens opens Help (it works offline); this leads back.
        self.help_back = QPushButton("‹  Back to sign in")
        self.help_back.setObjectName("help-back")
        self.help_back.setProperty("role", "link")
        self.help_back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.help_back.setAccessibleName("Back to sign in")
        self.help_back.clicked.connect(self.signin_help_closed)
        self.help_bar = QWidget()   # takes no room unless Help came from the sign-in screens
        back_row = QHBoxLayout(self.help_bar)
        back_row.setContentsMargins(36, 20, 0, 0)
        back_row.addWidget(self.help_back)
        back_row.addStretch(1)
        self.help_bar.hide()
        column.addWidget(self.help_bar)
        self.stack = QStackedWidget()
        self.trail = PageTrail(self)   # back and forward
        self.page_focus = {}   # page -> the control that had the focus when the page was left
        self.stack.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        column.addWidget(self.stack, 1)
        layout.addLayout(column, 1)
        # While the sidebar folds, the page keeps its width (start_fold_cover): the room it can't take goes here,
        # right of it, so the sidebar stays at the window's edge. Without it the box layout pushed the sidebar
        # 70 px right as it narrowed, and everything snapped back left when the fold ended (build14 feedback).
        layout.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))
        root.keep_plain(self.stack)   # the glow stays in the top bar and the sidebar
        # A page change is a 280 ms cross-fade with no movement, drawn as two pictures over the background,
        # then the page itself (nothing half-drawn shows while it fades).
        # Round 3: a fade-through on the content column only (ColumnFade); "crossfade" is round 2's.
        from .theme import PAGE_MOTION, ColumnFade
        self.page_enter = (ColumnFade if PAGE_MOTION == "column" else PageEnter)(root, self.stack)
        from . import map_art
        map_art.store().hold_during(self.page_enter)   # no picture decoding inside a page fade's frames

        self.toasts = ToastHost(root)
        self.shutdown_ui = ShutdownUi(self, self.ctx.shutdown) if self.ctx.shutdown is not None else None
        if hosting is not None:
            hosting.connect_in_front = self.in_front
        breathe()
        # A page that fails to build shows "This part couldn't load" in its place; Connect still starts.
        settings_view = guarded("The Settings page", lambda: SettingsView(self.ctx, self.preferences,
                                                                           self.change_preference, self.state_error),
                                lambda: BrokenPage("Settings"))
        self.preferences_controls = getattr(settings_view, "controls", None) or {}
        # Indexed by page number: Home 0, Worlds 1, Hosting 2, Settings 3, Diagnostics 4, Support 5, Help 6.
        self.ctx.open_help = self.open_help

        def build(name, make):
            breathe()
            return guarded(f"The {name} page", lambda: make(self.ctx), lambda: BrokenPage(name))

        self.views = (build("Home", HomeView), build("Worlds", WorldsView), build("world", HostingPage), settings_view,
                      build("Diagnostics", DiagnosticsView), build("Support", SupportView), build("Help", HelpView),
                      build("Friends", FriendsView), build("New world", CreateWorldView), build("Games", GamesView),
                      build("Mods", ModsView))
        for widget in self.views:
            breathe()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            stable_gutter(scroll)
            scroll.setWidget(widget)
            # the owner chose 240 Hz scrolling (16 Dec): the page is opaque plain canvas, so Qt scrolls it by moving
            # its pixels and paints only the strip that comes into view. The backdrop is plain canvas under the
            # stack too (Backdrop.keep_plain), so a fold or a page change drawn over it matches the page exactly.
            plain_canvas(widget)
            scroll.viewport().setAutoFillBackground(False)
            SmoothScroll(scroll)   # a wheel step glides (about 200 ms) instead of jumping
            self.stack.addWidget(scroll)
        world_page = self.views[HOSTING]
        self.save_strip = None
        if hasattr(type(world_page), "unsaved"):   # not when the page couldn't be built
            self.save_strip = SaveStrip(self.stack, HOSTING, world_page, self.toasts.keep_free)
            column.addWidget(self.save_strip)   # under the page: changes of a world that aren't saved yet
        self.list_strip = None
        if hasattr(type(self.views[MODS]), "strip"):   # not when the page couldn't be built
            from .views.mods_list import ListStrip
            self.list_strip = ListStrip(self.stack, MODS, self.views[MODS], self.toasts.keep_free)
            column.addWidget(self.list_strip)   # an open list's changes that aren't saved yet
        self.create_strip = None
        if isinstance(self.views[NEW_WORLD], CreateWorldView):   # not when the page couldn't be built
            self.create_strip = CreateStrip(self.stack, NEW_WORLD, self.views[NEW_WORLD], self.toasts.keep_free)
            column.addWidget(self.create_strip)   # Create world, always in sight under New world
        breathe()
        self.guide = SetupGuide(self.ctx, self.ui, root, on_close=self.guide_closed)
        from .views.tour import Tour
        self.tour = Tour(self, self.ui, root)   # the Sharever tour, over everything like the guide
        breathe()
        self.open_view(0)
        self.update_layout()
        breathe()
        self.setup_tray()
        if device is not None:
            device.changed.connect(lambda *_: self.update_account())
        if hosting is not None:
            hosting.changed.connect(self.update_live)
        if prep is not None:
            prep.changed.connect(self.update_live)
        if social is not None:
            social.changed.connect(self.update_account)   # a bound slot: let go when the window goes
        self.prepare_friends_ahead()
        if self.friends_feed is not None:
            self.friends_feed.changed.connect(self.update_friends_badge)
            self.friends_feed.changed.connect(self.update_account_name)   # the footer shows the username
            self.friends_feed.arrived.connect(self.friend_request_arrived)
            self.friends_feed.start()
        self.update_friends_badge()
        self.update_account()
        self.update_live()
        # Mossort step 5: the top bar as the title bar, opt-in until it has passed the manual checklist;
        # otherwise Windows' own dark caption (the step 2 state).
        self.title_frame = None
        if title_bar.wanted(getattr(self.ui, "custom_title_bar", False)):
            self.use_custom_title_bar()
        else:
            set_dark_caption(self)
        if self.tour_wanted():
            QTimer.singleShot(0, self, self.offer_tour)

    # Settings > Account and PCs ---------------------------------------------------------------------
    def build_account(self, auth, social, device_session, hosting):
        """What the Account and PCs group does, with this PC's guards read as they are at the moment."""
        from .account_calls import AccountCalls
        from .account_settings import AccountSettings
        from .views.signin import Runner
        self.account_runner = Runner(self)
        QApplication.instance().aboutToQuit.connect(self.account_runner.close)

        def running_here():
            if hosting is None or not hosting.active():
                return None
            key = getattr(getattr(hosting, "evidence", None), "world", None)
            named = getattr(hosting, "world_named", None)
            world = (named(key) if callable(named) else
                     getattr(getattr(hosting, "engine", None), "worlds", {}).get(key)) if key else None
            return getattr(world, "title", None) or "A world"

        def moving():
            transfers = self.ctx.transfers
            return bool(transfers is not None and transfers.moving())

        def has_saves():
            return bool(getattr(getattr(hosting, "engine", None), "worlds", None))

        def running_on(device_id):
            for view in getattr(self, "views", {}).values() if isinstance(getattr(self, "views", None), dict) \
                    else getattr(self, "views", ()) or ():
                for world in getattr(view, "worlds", None) or ():
                    if (isinstance(world, dict) and world.get("hostDeviceId") == device_id
                            and world.get("status") in ("running", "starting", "preparing")):
                        return world.get("name") or "A world"
            return None

        # The PCs this PC has seen, per account, in Connect's state folder (0.5.0): read and written on the
        # account runner's thread, never here.
        from .seen_store import SeenStore, account_key
        attempts = getattr(social, "attempts", None)
        store = SeenStore(attempts.with_name("seen-pcs.json") if attempts is not None else None)

        def account():
            return account_key(getattr(device_session, "device_id", None))

        def known():
            found = store.load(account())
            return set(found) if isinstance(found, list) else None

        def remember(ids):
            store.save(account(), sorted(ids))

        settings = AccountSettings(auth, AccountCalls(lambda: social.client), device_session, self.account_runner,
                                   running_here=running_here, moving=moving, has_saves=has_saves,
                                   running_on=running_on, known_pcs=known, remember_pcs=remember,
                                   toast=lambda words, pc: self.new_pc_toast(words, pc),
                                   open_url=lambda url: QDesktopServices.openUrl(QUrl(url)))
        QTimer.singleShot(ACCOUNT_FIRST_LOOK_MS, self, self.look_at_account)
        return settings

    def look_at_account(self):
        """The account's PCs once a little after start (and when Settings opens): a new one toasts (C7)."""
        account = self.ctx.account
        if account is not None and self.device_session is not None and self.device_session.has_key:
            account.load()

    def new_pc_toast(self, words, pc):
        """"New PC linked: <name>, <time>. Not you? Remove it": a notice (the bell keeps it) whose Remove opens the
        PC's own Remove, with its confirm."""
        from .views.account import new_pc_toast
        settings_view = self.views[SETTINGS] if hasattr(self, "views") else None
        rows = getattr(settings_view, "account_rows", None)

        def review():
            self.open_view(SETTINGS)
            if rows is not None:
                rows.manage_pcs()

        def remove():
            self.open_view(SETTINGS)
            dialog = rows.manage_pcs() if rows is not None else None
            if dialog is not None and hasattr(dialog, "ask_remove"):
                dialog.ask_remove(pc)

        notifier = getattr(self.ctx, "notifier", None)
        if notifier is None:
            return new_pc_toast(self.ctx, words, pc, review)
        from .views.notify import Note
        # feedback=True: a security notice is shown even with notifications turned off
        notifier.emit(Note("new_pc", "New PC on your account", words, "warning", "Remove", remove, SETTINGS, feedback=True,
                           lifetime=20_000))

    def crew_joined(self, joins):
        """"<name> joined <crew>" for each new member of a crew you own (SocialModel.crew_joined)."""
        notifier = getattr(self.ctx, "notifier", None)
        if notifier is None:
            return
        from .views.notify import Note, named
        for crew_name, member_name in joins[:5]:
            notifier.emit(Note("crew_join", "New crew member", f"{named(member_name)} joined {named(crew_name)}.", "info", page=FRIENDS))

    # Sign in -----------------------------------------------------------------------------------
    def request_signin(self):
        """A "Sign in" button outside the sign-in screens (a key sharever.app refused, a page that needs the
        account): the sign-in screens. A key that is still here is never thrown away for it: sharever.app is asked
        whether it still opens the account, and only its no brings the screens. Never while a world runs here.
        False when this window has no sign-in screens (the caller falls back)."""
        session = self.device_session
        if session is None or self.signin_auth is None:
            return False
        if self.signin is not None:
            self.shell.setCurrentWidget(self.signin)
            return True
        if self.hosting is not None and self.hosting.active() is not False:
            self.toast("Stop the world first, then sign in again.", tone="info")
            return True
        if session.ask_again():
            self.toast("Checking your sign-in", tone="info")   # refused: the screens follow (consider_signin)
        else:
            self.consider_signin()
        return True

    def check_signin(self):
        """Once the device session has read this PC's key (``start``): no key, the sign-in screens; a linked PC
        goes straight on to Home, and Welcome never flashes. Later, a PC that loses its key while nothing runs
        here (removed from the account, 90 days offline, signed out) comes back to Sign in."""
        session = self.device_session
        if self.signin_auth is None or session is None:
            return
        if not self.signin_watching:
            self.signin_watching = True
            if self.ctx.device is not None:
                self.ctx.device.changed.connect(lambda *_: self.consider_signin())
            if self.hosting is not None:
                self.hosting.changed.connect(self.consider_signin)
        self.consider_signin()

    def consider_signin(self, *_):
        session = self.device_session
        if self.signin is not None or session is None or session.has_key or self.quitting:
            return
        if session.connection.state not in (ConnectionState.NOT_CONNECTED, ConnectionState.RECONNECT):
            return   # linking from Settings, or checking: not now
        if self.hosting is not None and self.hosting.active() is not False:
            return   # a world runs (or may): its controls stay; Sign in comes once it has stopped
        self.show_signin(getattr(session, "signed_out_reason", None))

    def show_signin(self, reason=None):
        from .signin_flow import SignInFlow
        from .views.signin import Runner, SignInScreen, qt_after
        self.close_guide_for_signin()
        self.signin_runner = Runner(self)
        social = getattr(self.ctx, "social", None)
        account = None
        if social is not None and getattr(social, "client", None) is not None:
            from .account_calls import AccountCalls
            account = AccountCalls(lambda: social.client)
        flow = SignInFlow(self.signin_auth, self.device_session, self.signin_runner, qt_after(self),
                          open_url=lambda url: QDesktopServices.openUrl(QUrl(url)), reason=reason,
                          account=account)
        screen = SignInScreen(flow, AGENT_VERSION, self.ctx.device.device_name if self.ctx.device else "This PC")
        flow.on_change = lambda: screen.refresh()
        flow.on_done = self.signed_in
        QApplication.instance().aboutToQuit.connect(flow.close)   # quitting mid-way leaves nothing half-done
        screen.help_requested.connect(self.signin_help)
        self.signin = screen
        self.shell.addWidget(screen)
        self.shell.setCurrentWidget(screen)
        self.set_app_controls(False)
        screen.refresh(animate=False)
        flow.start()
        screen.focus_first()
        self.app_warmed = False
        QTimer.singleShot(WARM_APP_MS, self, self.warm_app)

    def warm_app(self):
        """While the sign-in screens wait for the player: the sidebar and Home styled, laid out and painted once
        off screen, so the way to Home has no slow frame (its first layout took about 40 ms)."""
        if self.signin is None or self.shell.currentWidget() is not self.signin or not self.isVisible():
            return
        view = self.views[0]
        if hasattr(view, "refresh"):
            guarded("refreshing Home ahead", view.refresh)
        # Shown under the sign-in screen and painted, then hidden, before Qt paints again (as show_ahead does
        # for pages): only a real showing settles the scroll bar and the wrapped words, so the pictures are made
        # at the sizes Home really has.
        area, focus = self.main_area, QApplication.focusWidget()
        area.setGeometry(self.shell.contentsRect())
        area.lower()
        try:
            area.setVisible(True)
            for _ in range(2):
                QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
                guarded("laying out Home ahead", lambda: warm_page(area, self.shell.contentsRect()))
        finally:
            area.setVisible(False)
        if focus is not None and focus.isVisible() and QApplication.focusWidget() is not focus:
            focus.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app_warmed = True

    def set_app_controls(self, shown):
        """The top bar keeps only the logo, the name and the window buttons while signing in."""
        for widget in (self.search_field, self.refresh_button, self.bell, self.more_button):
            widget.setVisible(shown)

    def close_guide_for_signin(self):
        for layer in (getattr(self, "guide", None), getattr(self, "tour", None)):
            if layer is not None and layer.isVisible():
                layer.hide()

    def signin_help(self):
        """Need help? Help opens even with no connection; the sidebar stays hidden, Back returns."""
        self.sidebar.hide()
        self.help_bar.show()
        self.shell.setCurrentWidget(self.main_area)
        code = self.signin.flow.current_code() if self.signin is not None else ""
        if code and hasattr(self.views[HELP], "prefill"):
            self.views[HELP].prefill(code, code, "help")   # the error on screen: Help searches its code
        self.open_view(HELP)
        self.main_area.setFocus(Qt.FocusReason.OtherFocusReason)   # no button lit (mouse first)

    def signin_help_closed(self):
        self.help_bar.hide()
        self.sidebar.show()
        if self.signin is not None:
            self.shell.setCurrentWidget(self.signin)
            self.signin.focus_first()

    def signed_in(self):
        """This PC has its key: the sign-in content fades out (120 ms), then the sidebar and Home fade in
        (180 ms). The background and the top bar stay. Then once: "You're in. This PC remembers you." """
        from .network_link import PROBLEMS
        self.resolve_notes("network_problem", PROBLEMS["unauthorized"])   # signing in was the fix
        screen = self.signin
        if screen is None or getattr(self, "signin_fade", None) is not None:
            return   # already on its way to Home
        from .components import FadeCover, backdrop_of, reduces_motion
        from .theme import Tween, soft_ease
        from .views.signin import _ease_in

        def finish():
            self.signin = None
            self.signin_cover = None
            self.signin_fade = None
            screen.flow.close()
            self.shell.removeWidget(screen)
            screen.deleteLater()
            self.signin_runner.close()
            view = self.views[0]
            if hasattr(view, "refresh"):
                QTimer.singleShot(0, self, view.refresh)   # once still: the link is new
            self.ctx.toast("You’re in. This PC remembers you.", tone="success")
            if self.tour_wanted():
                # The tour waited for the sign-in; Home and the toast are seen first.
                QTimer.singleShot(GUIDE_AFTER_SIGNIN_MS, self, self.offer_tour)

        def show_app():
            self.help_bar.hide()
            self.sidebar.show()
            self.set_app_controls(True)
            if self.stack.currentIndex() != 0:   # (Help, from Need help?)
                self.open_view(0, focus_nav=False)
            self.shell.setCurrentWidget(self.main_area)   # Home was laid out ahead (warm_app)
            if self.signin_cover is None:
                finish()
                return
            cover = self.signin_cover
            cover.follow()
            cover.raise_()

            def faded_in():
                cover.hide()
                cover.deleteLater()
                finish()

            self.signin_fade = Tween(self, 1.0, SIGNED_IN_MS[1], curve=soft_ease)
            self.signin_fade.changed.connect(cover.set_level)
            self.signin_fade.finished.connect(faded_in)
            self.signin_fade.to(0.0)

        backdrop = backdrop_of(self.shell)
        if reduces_motion() or backdrop is None or not self.isVisible():
            self.signin_cover = None
            self.signin_fade = True   # (no tween) guards a second call until finish()
            show_app()
            return
        self.signin_cover = FadeCover(self.shell, backdrop=backdrop)
        self.signin_cover.set_level(0.0)
        self.signin_fade = Tween(self, 0.0, SIGNED_IN_MS[0], curve=_ease_in)
        self.signin_fade.changed.connect(self.signin_cover.set_level)
        self.signin_fade.finished.connect(show_app)
        self.signin_fade.to(1.0)

    # Setup guide -----------------------------------------------------------------------------
    def open_guide(self, index=None):
        if self.signin is not None:
            return   # not over the sign-in screens: it comes once this PC is signed in
        tour = getattr(self, "tour", None)
        if tour is not None and tour.isVisible():
            tour.close_tour()   # one layer at a time
        self.guide.open(index)

    def guide_closed(self):
        # Closing the first-run layer closes the tour too: since build13 the tour is what a new player sees
        # first (it replaced the setup guide there), and only one of them is ever on screen.
        tour = getattr(self, "tour", None)
        if tour is not None and tour.isVisible():
            tour.close_tour()
        self.views[0].refresh()

    # The Sharever tour ---------------------------------------------------------------------------
    def tour_wanted(self):
        """Offered once on the first launch: never again after it was opened, and never once finished."""
        return not self.ui.tour_offered and not self.ui.tour_done

    def offer_tour(self):
        """The first launch's tour, only while the player is still on Home (it never pulls them off a page)."""
        if self.tour_wanted() and self.stack.currentIndex() == HOME:
            self.open_tour()

    def open_tour(self, start=None):
        if self.signin is not None:
            return   # not over the sign-in screens: it comes once this PC is signed in
        if self.guide.isVisible():
            self.guide.close_guide()
        self.tour.open(start)

    # Top bar ---------------------------------------------------------------------------------
    def build_top_bar(self):
        """Mossort's top bar (76 high, a 1 px line under it): the 44 px logo, "sharever." and "Connect" on the
        left; the search field (320 x 40), Refresh, the bell and the ☰ menu on the right."""
        layout = TOKENS["season"]["layout"]
        bar = QWidget()
        bar.setObjectName("topbar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar.setFixedHeight(layout["topBar"])
        row = QHBoxLayout(bar)
        row.setContentsMargins(24, 0, 16, 1)
        row.setSpacing(0)
        self.logo = QLabel()
        self.logo.setObjectName("logoTile")
        self.logo.setFixedSize(layout["logo"], layout["logo"])
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setPixmap(brand.pixmap(layout["logo"]))   # the Sharever icon (A), its own tile (Mossort step 6)
        self.logo.setAccessibleName("Sharever")
        row.addWidget(self.logo)
        row.addSpacing(14)
        self.wordmark = QLabel("sharever.")
        self.wordmark.setProperty("role", "wordmark")
        self.wordmark.setTextFormat(Qt.TextFormat.RichText)
        self.wordmark.setFont(theme_font("wordmark"))
        row.addWidget(self.wordmark, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(14)
        self.badge = label("Connect", "edition")
        self.badge.setFont(theme_font("wordmarkEdition"))
        row.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)   # centred on the bar, like Mossort
        row.addStretch(1)

        self.search_field = TopSearch()
        row.addWidget(self.search_field, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(12)

        self.refresh_button = IconButton("Refresh", "Refresh", self.refresh_page)   # the whole app's (22 Dec)
        self.refresh_button.setToolTip("Refresh (F5)")
        self.refresh_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.refreshing = AppRefresh(self, self.refresh_button)
        row.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addSpacing(4)

        self.notes = []          # (time, title, body, tone): what toasts and Windows notifications said, newest first
        self.notes_seen = 0      # how many of them were there when the list was last opened
        self.bell = IconButton("Bell", "Notifications", self.show_notes)
        self.notes_panel = NotesPanel(self, self.bell)
        self.bell_menu = self.notes_panel.menu
        row.addWidget(self.bell, 0, Qt.AlignmentFlag.AlignVCenter)
        self.update_bell()
        row.addSpacing(4)

        self.more_button = IconButton("Menu", "Menu")
        self.more_button.setToolTip("Updates, what's new, reports and diagnostics")
        self.more_menu = PopMenu(self.more_button, "main")
        self.more_menu.setObjectName("main")
        menu = self.more_menu
        self.update_action = menu.addAction(icon("Download", "accentHighlight", 16), "Update Connect", self.start_update)
        self.check_action = menu.addAction(icon("Download", "secondary", 16), "Check for updates", self.check_updates)
        menu.addAction(icon("Sparkle", "secondary", 16), "What's new", lambda: self.open_web("/releases"))
        menu.addSeparator()
        menu.addAction(icon("Alert", "secondary", 16), "Report a problem",
                       self.report_problem).setProperty("rightText", "F8")
        self.my_reports_action = menu.addAction(icon("Clock", "secondary", 16), "My reports", self.show_reports)
        self.my_reports_action.setVisible(self.ctx.reports is not None)
        # build13 feedback: one Diagnostics item for the checks, the activity log and saving a report; the logs
        # folder opens from that page.
        menu.addAction(icon("Activity", "secondary", 16), "Diagnostics", self.open_activity_log)
        menu.addSeparator()
        self.full_action = menu.addAction(icon("FullScreen", "secondary", 16), "Full screen",
                                          lambda: self.full_screen.toggle())
        self.full_action.setProperty("rightText", "F11")
        menu.addAction(icon("Info", "secondary", 16), "About", self.show_about)
        menu.addSeparator()
        menu.addAction(icon("Close", "secondary", 16), "Quit Sharever", self.request_exit)
        self.version_action = QWidgetAction(menu)
        # kept here: the menu lets go of it while it makes its rows anew, and an unheld one was gone for good
        caption = self.version_caption = label(f"Sharever Connect {AGENT_VERSION} · Early test", "menu-caption")
        caption.setContentsMargins(18, 6, 12, 4)
        self.version_action.setDefaultWidget(caption)
        menu.addAction(self.version_action)
        self.more_menu.aboutToShow.connect(self.update_more_menu)
        self.more_button.clicked.connect(self.show_more_menu)
        row.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignVCenter)
        return bar

    def update_more_menu(self):
        full = self.full_screen.on
        self.full_action.setText("Leave full screen" if full else "Full screen")
        self.full_action.setIcon(icon("LeaveFullScreen" if full else "FullScreen", "secondary", 16))
        updates = self.ctx.updates
        state = updates.state if updates is not None else "none"
        offered = state in ("available", "downloading", "ready", "failed")
        self.update_action.setVisible(offered)
        refuse(self.update_action, "You can install it once it’s here." if state == "downloading" else "")
        version = getattr(updates, "version", None)
        self.update_action.setText({"ready": "Install update", "downloading": "Downloading update…",
                                    "failed": "Update again"}.get(state, f"Update to {version}" if version
                                                                    else "Update Connect"))
        self.check_action.setVisible(updates is not None and not offered)
        refuse(self.check_action, "Connect is checking right now." if updates is not None
               and updates.checked == "checking" else "")

    def open_activity_log(self):
        """The bell's "Open activity log" and ☰ → Activity log: Diagnostics, where the log is."""
        self.open_view(DIAGNOSTICS)

    def save_diagnostics(self):
        """☰ → Save diagnostics: the same file Diagnostics saves (logs and checks, nothing private)."""
        diagnostics = self.views[DIAGNOSTICS] if hasattr(self, "views") else None
        if diagnostics is not None and hasattr(diagnostics, "save_diagnostics"):
            diagnostics.save_diagnostics()

    def show_about(self):
        """☰ → About, short and personal (build13 feedback): the version, who makes it, free forever, open
        source, and one button for the source and the licenses."""
        about = Dialog(self, f"Sharever Connect {AGENT_VERSION}",
                       ABOUT_TEXT, confirm="Close", cancel=None, header_icon="Sparkle")
        about.source = button("Source and licenses", self.open_licenses, "secondary", "Code")
        about.actions.insertWidget(1, about.source)
        self.about_dialog = about
        about.exec()

    def check_updates(self):
        """☰ → Check for updates: a card centred in the window that checks, then offers Download and Restart."""
        if not hasattr(self, "update_card"):
            from .overlays import UpdateCard
            self.update_card = UpdateCard(self)
        self.update_card.open()
        return self.update_card

    def open_logs(self):
        diagnostics = self.views[DIAGNOSTICS] if hasattr(self, "views") else None
        if diagnostics is not None:
            diagnostics.open_logs()

    def open_licenses(self):
        from .views.settings import find_licenses, open_licenses
        found = find_licenses()
        if found is None:
            self.open_web("/how-it-works#open-source")
        else:
            open_licenses(found)

    # Notifications list ----------------------------------------------------------------------
    def remember_note(self, title, body="", tone="info", action=None, kind="", picture=None):
        """Toasts leave after a few seconds: the bell keeps the last 30 so they can be read again (with their
        button, while it still does something). ``kind`` lets a condition's notice be marked resolved later;
        ``picture``: the face or the map it wears there (note_pictures)."""
        self.notes.insert(0, (time.time(), title, body, tone, action, kind, False,
                              picture or picture_for(self, title, body, kind)))
        del self.notes[30:]
        self.update_bell()

    def resolve_notes(self, kind, body=None):
        """``kind``'s condition is gone (notify.CONDITIONS): its notices in the bell say Resolved, without a button.
        With ``body``, only the notices that said exactly that."""
        changed = False
        for index, note in enumerate(self.notes):
            if len(note) > 6 and note[5] == kind and not note[6] and body in (None, note[2]):
                self.notes[index] = note[:4] + (None, kind, True) + note[7:]
                changed = True
        if changed and getattr(self, "notes_panel", None) is not None and self.notes_panel.menu.is_open():
            self.notes_panel.build(self.notes, self.notes_seen)

    def toast(self, title, body="", tone="info", action=None, lifetime=None, **kwargs):
        if action is None and tone in ("error", "warning"):
            action = repair(self.ctx, f"{title} {body}")   # what it says to do, in one press
        face = face_of(kwargs.get("tile"))   # a friend request: answered on the Friends page once the toast is gone
        kept = action if isinstance(action, tuple) else ("Show", lambda: self.open_view(FRIENDS)) if face else None
        self.remember_note(title, body, tone, kept, picture=face)
        picture = picture_for(self, title, body)
        if picture and kwargs.get("tile") is None:
            kwargs["tile"] = NotePicture(picture, tone, size=40)
        if lifetime is None:
            return self.toasts.show(title, body, tone, action, **kwargs)
        return self.toasts.show(title, body, tone, action, lifetime, **kwargs)

    def update_friends_badge(self):
        """The Friends item's count: requests that came in and haven't been seen on the Requests tab."""
        control = self.nav.get(FRIENDS) if hasattr(self, "nav") else None
        if control is not None:
            feed = self.friends_feed
            control.set_count(feed.badge() if feed is not None else 0)

    def prepare_friends_ahead(self):
        """Build the Friends page ahead: when the pointer rests on its sidebar item (120 ms), and once a few
        seconds after Connect starts; each time when nothing moves (as the world page is filled ahead)."""
        control = self.nav.get(FRIENDS)
        if control is None or not hasattr(self, "views"):
            return
        from .frame_clock import when_idle

        def prepare():
            import shiboken6
            if not shiboken6.isValid(self) or not shiboken6.isValid(self.stack):
                return   # the window went meanwhile
            view = self.views[FRIENDS]
            if hasattr(view, "prepare") and self.stack.currentIndex() != FRIENDS:
                guarded("preparing Friends", view.prepare)

        self.friends_prepare = QTimer(self)
        self.friends_prepare.setSingleShot(True)
        self.friends_prepare.timeout.connect(lambda: when_idle("prepare friends page", prepare))
        self.friends_hover = _FriendsHover(self)
        control.installEventFilter(self.friends_hover)
        QTimer.singleShot(3000, self, lambda: when_idle("prepare friends page", prepare))

    def friend_request_arrived(self, person):
        try:
            request_toast(self.ctx, self.friends_feed, person, self)
        except Exception:   # noqa: BLE001 - a toast that can't show never stops Connect
            log.exception("A friend request toast couldn't show")

    def update_bell(self):
        unread = len(self.notes) - self.notes_seen
        self.bell.set_badge(unread > 0)
        self.bell.setAccessibleName(f"Notifications, {unread} new" if unread > 0 else "Notifications")

    def show_notes(self):
        """The bell's panel: the newest notifications, and a link to the activity log."""
        self.notes_panel.build(self.notes, self.notes_seen)
        self.notes_seen = len(self.notes)
        self.update_bell()
        self.notes_panel.popup(self.bell)

    # Sidebar ---------------------------------------------------------------------------------
    def build_sidebar(self):
        """Mossort's sidebar: 280 wide, 20 px clear at the top, 256 x 50 items 58 px apart with one crimson pill
        behind them that slides to the open page; a divider between where you play (Home, Worlds, Hosting,
        Friends, Games) and the rest (Help, Support Sharever, Settings); the account at the bottom."""
        layout = TOKENS["season"]["layout"]
        sidebar = Sidebar()
        sidebar.setObjectName("sidebar")
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, layout["sidebarTop"], 12, 16)
        side.setSpacing(layout["navPitch"] - layout["navItem"][1])
        self.pill = SelectionPill(sidebar)

        self.nav = {}  # page number -> sidebar button
        self.shortcuts = []

        def add(index, name, position=None, words=None):
            control = NavButton(name, lambda checked=False, i=index: self.open_view(i), label=words)
            self.nav[index] = control
            side.addWidget(control)
            control.setToolTip(words or name)

        main = [item for item in NAVIGATION if item[0] not in (SETTINGS, HOSTING)]
        for index, name in main:
            add(index, name, nav_position(index))
        # Hosting opens from Home and the running world's row; while it is open, Worlds stays selected.
        # build13 (the owner): no keyboard shortcuts for the pages. build27, his wish: F11, F5 and a few (shortcuts.py).
        # Games is on its way: shown so the sidebar keeps its shape, but it does nothing yet.
        self.later = []
        for name in LATER:
            later = NavButton(name, None, tag=("Later", "later"))
            later.setEnabled(False)
            later.setAccessibleName(f"{name}, coming later")
            self.later.append(later)
            side.addWidget(later)
        # The divider is inset to x 24–256: 12 px inside the items' edges.
        rule = QWidget()
        inset = QHBoxLayout(rule)
        inset.setContentsMargins(12, 0, 12, 0)
        inset.addWidget(divider())
        side.addSpacing(12 - side.spacing() + 4)
        side.addWidget(rule)
        side.addSpacing(12 - side.spacing() + 4)
        add(HELP, "Help")
        add(SUPPORT, "Support", words="Support Sharever")
        add(SETTINGS, "Settings", nav_position(SETTINGS))
        self.nav[HELP].setToolTip("Help")
        self.nav[SUPPORT].setToolTip("Support Sharever")
        # Ctrl+K: search Connect and the help pages from anywhere.
        find = QShortcut(QKeySequence("Ctrl+K"), self)
        find.activated.connect(lambda: self.keys.search())
        self.shortcuts.append(find)
        side.addStretch()

        self.account = QPushButton()
        self.account.setObjectName("account")
        self.account.setCursor(Qt.CursorShape.PointingHandCursor)
        self.account.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        chip = self.account_chip = QHBoxLayout(self.account)
        chip.setContentsMargins(16, 8, 10, 8)
        chip.setSpacing(12)
        # Mossort's footer: an 8 px presence dot, the account's name, and Online / Appear offline. How
        # this PC's link to Sharever is doing shows in Home's header instead.
        self.account_dot = Dot("neutral", 8)
        chip.addWidget(self.account_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        words = self.account_words = QVBoxLayout()
        words.setSpacing(1)
        self.account_title = label("Not signed in", "account-title")
        self.account_detail = label("", "account-detail")
        words.addWidget(self.account_title)
        words.addWidget(self.account_detail)
        chip.addLayout(words, 1)
        self.account_chevron = Chevron(14)
        chip.addWidget(self.account_chevron)
        for child in (self.account_dot, self.account_title, self.account_detail, self.account_chevron):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.account_menu = PopMenu(self.account, "presence")
        self.account_menu.chevron = self.account_chevron
        self.account_menu.setObjectName("presence")
        # One width for the menu: the words under the choices wrap inside it (board M21).
        self.account_menu.fixed_width = ACCOUNT_MENU_WIDTH
        explain = self.presence_explain = QWidgetAction(self.account_menu)
        self.presence_text = label(ONLINE_TEXT, "small", wrap=True)
        self.presence_text.setContentsMargins(12, 8, 12, 6)
        explain.setDefaultWidget(self.presence_text)
        modes = QActionGroup(self.account_menu)
        self.online_action = self.account_menu.addAction("Online")
        # 0.5.0 (board M21): Invisible between them, once the site sends presenceMode (presence.py).
        self.invisible_action = self.account_menu.addAction("Invisible")
        self.invisible_action.setVisible(False)
        self.offline_action = self.account_menu.addAction("Appear offline")
        for action in (self.online_action, self.invisible_action, self.offline_action):
            action.setCheckable(True)
            modes.addAction(action)
        self.account_menu.addSeparator()
        self.account_menu.addAction(explain)
        # Mods 0.5.0 (board M12): an admin's Reported lists, with the open cases' count (views/mods_admin.py).
        self.reported_action = self.account_menu.addAction(icon("Alert", "secondary", 16), "Reported lists",
                                                           self.show_reported_lists)
        self.reported_action.setVisible(False)
        # Its badge is the Mods admin gate's waiting count (0 for a player, whose row stays hidden): the gate's
        # own once-a-minute read feeds it, nothing more is asked.
        from .views import mods_admin
        self.use_reported_count(mods_admin.gate_of(self).changed)
        # build13 feedback: Sign out sits at the bottom of this menu too (the same question as in Settings).
        self.sign_out_separator = self.account_menu.addSeparator()
        self.sign_out_action = self.account_menu.addAction(icon("Close", "secondary", 16), "Sign out",
                                                           self.ask_sign_out)
        self.online_action.triggered.connect(lambda: self.change_presence("online"))
        self.invisible_action.triggered.connect(lambda: self.change_presence("invisible"))
        self.offline_action.triggered.connect(lambda: self.change_presence("offline"))
        self.account.clicked.connect(self.show_account_menu)
        self.offline_busy = False
        # Fold the sidebar to icons and back (build13, the owner: like Mossort, animated); remembered. No shortcut (the owner: none beyond typing, Enter, Esc, Ctrl+K and clipboard).
        self.fold_button = NavButton("OpenPane", self.toggle_sidebar, label="Collapse")
        self.fold_button.setCheckable(False)
        self.fold_button.setToolTip("Collapse the sidebar")
        side.addWidget(self.fold_button)
        from .theme import Tween
        self.fold = Tween(self, 0.0, big="sidebar")   # the whole window moves: big motion, paced as folds were seen to cost
        self.fold.changed.connect(self.apply_fold)
        self.fold.finished.connect(self.end_fold_cover)
        self.fold_cover = None
        side.addWidget(self.account)
        self.fit_account()
        return sidebar

    def fit_account(self):
        """A button sizes itself for one line of text and ignores the layout inside it: give the chip room for
        both lines, or the name and the status draw on top of each other. Measured with the theme's fonts on
        (polished) and the unfolded margins: started folded, the words were hidden and still in Qt's default
        font, and the row stayed too short once unfolded (build20)."""
        title, detail = self.account_title, self.account_detail
        title.ensurePolished()
        detail.ensurePolished()
        lines = (max(title.sizeHint().height(), title.fontMetrics().height()) + self.account_words.spacing()
                 + max(detail.sizeHint().height(), detail.fontMetrics().height()))
        self.account.setMinimumHeight(lines + 2 * 8)   # the chip's 8 px above and below when unfolded

    def account_name(self):
        """The account's name from the PC's heartbeat, else the username (handle) from the account's profile."""
        device = self.ctx.device
        name = getattr(device, "account_name", None) if device is not None else None
        if name:
            return name
        feed = getattr(self, "friends_feed", None)
        return (feed.my_handle() or feed.my_name()) if feed is not None else ""

    def update_account_name(self):
        name = self.account_name()
        if name and name != self.account_title.text() and self.account_title.text() != "Not signed in":
            self.update_account()

    def update_account(self):
        device = self.ctx.device
        if device is None:
            self.account.hide()
            return
        headline, detail, tone = device.summary()
        connected = device.connection.state is ConnectionState.CONNECTED or (
            getattr(device, "settling", lambda: False)() and getattr(device, "was_connected", False))
        self.account_title.setText((self.account_name() or "Sharever account") if connected else "Not signed in")
        from . import presence as modes
        usable = self.presence_usable()
        mode = modes.current(self.ctx.social.session) if usable else "online"
        presence = modes.footer_word(self.ctx.social.session) if usable and mode != "online" else (
            "Online" if connected else "Offline")
        self.account_dot.set_tone("success" if connected and mode == "online" else "neutral")
        self.account_detail.setText(presence)
        home = self.views[HOME] if hasattr(self, "views") else None
        if home is not None and hasattr(home, "set_connection"):
            home.set_connection(headline, tone, detail)
        self.fit_account()
        from .components import plain_tip
        self.account.setToolTip(plain_tip(detail + ("\n\nOnline or offline: click to choose."
                                                    if self.presence_usable() else "")))
        self.account.setAccessibleName(f"Sharever account: {presence}. {headline}. {detail}")
        self.update_offline()

    def presence_usable(self):
        """Online / Appear offline: once sharever.app takes it from Connect (contract 2.6)."""
        social = self.ctx.social
        return bool(social is not None and social.available and getattr(social, "requests", False))

    def appearing_offline(self):
        return self.presence_usable() and getattr(self.ctx.social.session, "appear_offline", None) is True

    def update_offline(self):
        usable = self.presence_usable()
        # The muted chevron says the row opens the presence menu; without one (an older sharever.app) it opens
        # Home and wears none.
        self.account_chevron.setVisible(usable and not getattr(self, "compact", False)
                                        and not getattr(self, "folded_words", False))
        self.account.setEnabled(usable or self.ctx.device is not None)
        from . import presence as modes
        session = self.ctx.social.session if usable else None
        three = usable and modes.modes_live(session)
        mode = modes.current(session) if usable else "online"
        self.invisible_action.setVisible(three)
        self.offline_action.setText("Offline" if three else "Appear offline")
        for action, kind in ((self.online_action, "online"), (self.invisible_action, "invisible"),
                             (self.offline_action, "offline")):
            action.setChecked(mode == kind)
            refuse(action, "Sign in to Sharever first." if not usable else
                   "Your last choice is still on its way." if self.offline_busy else "")
        # Board M21: with three choices each says what it means on a line under it; the two-choice menu of an
        # older sharever.app keeps one longer line about the chosen one.
        for action, kind in ((self.online_action, "online"), (self.invisible_action, "invisible"),
                             (self.offline_action, "offline")):
            action.setProperty("detail", modes.DETAILS[kind] if three else "")
        self.presence_explain.setVisible(not three)
        if three:
            self.presence_text.setText(modes.DETAILS[mode])
        else:
            self.presence_text.setText(OFFLINE_TEXT if mode == "offline" else ONLINE_TEXT)

    def show_account_menu(self):
        if not self.presence_usable():
            self.open_view(HOME)
            return
        self.update_offline()
        self.update_reported_lists()
        self.refresh_reported_badge()
        can_sign_out = self.sign_out_rows() is not None
        self.sign_out_action.setVisible(can_sign_out)
        self.sign_out_separator.setVisible(can_sign_out)
        self.account_menu.open(align="left", vertical="above")

    def use_reports(self, published):
        """In-app reports for this session: with a client once sharever.app has them, kept here with the dev
        switch, else none (Report a problem copies and saves)."""
        from . import reports
        if self.reports_folder is None or not (published or reports.enabled()):
            return
        client = None
        social = getattr(self.ctx, "social", None)
        if published and getattr(social, "client", None) is not None:
            from .report_client import ReportsClient
            client = ReportsClient(social.client, social.features)
        if self.ctx.reports is None:
            self.ctx.reports = reports.Reports(reports.ReportStore(self.reports_folder / "reports.json"), client,
                                               AGENT_VERSION)
        elif client is not None and self.ctx.reports.client is None:
            self.ctx.reports.client = client
        action = getattr(self, "my_reports_action", None)
        if action is not None:
            action.setVisible(True)

    def features_known(self, features):
        if getattr(features, "available", False):
            self.use_reports(True)
        if getattr(features, "admin", False) and hasattr(self, "reported_action"):
            self.update_reported_lists()   # an admin: is there a Reported lists case waiting?
        social = getattr(self.ctx, "social", None)
        if callable(getattr(features, "has", None)) and features.has("mods") and \
                callable(getattr(getattr(social, "client", None), "route", None)):
            from . import workshop_search
            workshop_search.use_server(social.client.route)   # mod search through sharever.app's Steam key
        if callable(getattr(features, "has", None)) and features.has("roadmap"):
            roadmap = getattr(self.views[HOME], "roadmap", None) if hasattr(self, "views") else None
            if roadmap is not None and hasattr(roadmap, "votes_live"):
                roadmap.votes_live(social)

    def report_run(self):
        """How the report dialogs reach sharever.app: off the UI thread when sharever.app can be used."""
        social = getattr(self.ctx, "social", None)
        if self.ctx.reports is not None and self.ctx.reports.client is not None and \
                callable(getattr(social, "background", None)) and getattr(social, "available", False):
            return social.background
        return None

    @staticmethod
    def no_report_run(_work, _done):
        """Sharever can't be asked now: the form says so, and the window never waits for an answer."""
        return False

    def report_problem(self, words=""):
        """Report a problem; ``words``: what the player already wrote (a question to Sharever Help), to go on from."""
        diagnostics = self.views[DIAGNOSTICS] if hasattr(self, "views") else None
        if self.ctx.reports is not None:   # in-app reports, behind the hidden switch (build13 step 6)
            from .background import read_later
            from .views.reports_view import ReportComposer
            composer = ReportComposer(self, self.ctx.reports, getattr(diagnostics, "technical_text", None), self,
                                      run=self.report_run() or (self.no_report_run if self.ctx.reports.can_send
                                                                else None), later=read_later)
            if words:
                composer.what.setPlainText(words)
            composer.exec()
            composer.deleteLater()     # its pictures with it
            if composer.result is not None:
                entry, error = composer.result
                if entry.status == "sent":
                    self.toasts.show("Thanks, your report is on its way",
                                     error or "You can follow it under ☰ → My reports.", "success")
                elif error:
                    self.toasts.show("Report saved on this PC", error, "warning")
                else:
                    self.show_reports(saved_only=True)
            return
        from .views.welcome import ReportDialog
        dialog = ReportDialog(self, getattr(diagnostics, "save_diagnostics", None),
                              diagnostics_text=getattr(diagnostics, "technical_text", None))
        if words:
            dialog.note.setPlainText(words)
        dialog.exec()

    def show_reports(self, saved_only=False):
        if self.ctx.reports is None:
            return
        from .views.reports_view import ReportsDialog
        ReportsDialog(self, self.ctx.reports, saved_only, run=self.report_run()).exec()

    def show_more_menu(self):
        self.update_more_menu()
        self.more_menu.open(align="right")

    def sign_out_rows(self):
        settings_view = self.views[SETTINGS] if hasattr(self, "views") else None
        return getattr(settings_view, "account_rows", None)

    def ask_sign_out(self):
        rows = self.sign_out_rows()
        if rows is not None and may_quit(self, self.ask_sign_out):
            return rows.ask_sign_out()
        return None

    def update_reported_lists(self):
        """The account menu's Reported lists row: only for a Sharever admin, once sharever.app has the list
        moderation routes (views/mods_admin.py asks off the UI thread and sets the count)."""
        from .views import mods_admin
        mods_admin.update_menu_row(self, self.reported_action)

    def use_reported_count(self, source):
        """Feed the Reported lists row's badge from the admin model: ``source`` is a signal that carries the
        count, or a callable that returns it (read each time the account menu opens). One line to wire in."""
        if hasattr(source, "connect") and hasattr(source, "emit"):
            self.reported_count = None
            source.connect(self.set_reported_badge)
        else:
            self.reported_count = source if callable(source) else None
            self.refresh_reported_badge()

    def refresh_reported_badge(self):
        source = getattr(self, "reported_count", None)
        if source is not None:
            try:
                count = source()
            except Exception:   # noqa: BLE001 - a badge is not worth a broken menu
                log.exception("Reported lists count failed")
                return
            self.set_reported_badge(count)

    def set_reported_badge(self, count):
        """The number on the Reported lists row; shown only above 0. Once fed, it takes the place of the row's
        plain count on the right."""
        try:
            count = max(0, int(count or 0))
        except (TypeError, ValueError):
            count = 0
        action = self.reported_action
        if action.property("badge") == count:
            return
        action.setProperty("badge", count)
        action.setToolTip(f"Reported lists: {count} waiting" if count else "Reported lists")
        if self.account_menu.is_open():
            self.account_menu._changed()

    def show_reported_lists(self):
        from .views import mods_admin
        mods_admin.open_reported(self)

    def change_presence(self, mode):
        """Online, Invisible or Offline from the account menu (board M21). An older site has two choices and
        takes them as appearOffline."""
        from . import presence as modes
        social = self.ctx.social
        if not self.presence_usable() or not modes.modes_live(social.session):
            if mode != "invisible":
                self.change_appear_offline(mode == "offline")
            else:
                self.update_offline()
            return
        if self.offline_busy or mode == modes.current(social.session):
            self.update_offline()
            return

        def done(result, error):
            self.offline_busy = False
            if error:
                self.toasts.show("Couldn’t change how friends see you", error, "error")
            else:
                modes.keep(social.session, result)   # the dot and the tick say it: no toast (build13)
            self.update_account()
            self.views[WORLDS].refresh()

        self.offline_busy = True
        self.update_offline()
        if not social.set_presence_mode(mode, done):
            self.offline_busy = False
            self.update_offline()

    def change_appear_offline(self, value):
        social = self.ctx.social
        from . import presence as modes
        if self.presence_usable() and modes.modes_live(social.session):
            self.change_presence("offline" if value else "online")
            return
        if not self.presence_usable() or self.offline_busy or value == self.appearing_offline():
            self.update_offline()
            return

        def done(result, error):
            self.offline_busy = False
            if error:
                self.toasts.show("Couldn’t change how friends see you", error, "error")
            elif type(result) is bool:
                social.session.appear_offline = result   # the dot and the tick say it: no toast (build13)
            self.update_account()
            self.views[WORLDS].refresh()

        self.offline_busy = True
        self.update_offline()
        if not social.set_appear_offline(value, done):
            self.offline_busy = False
            self.update_offline()

    def update_live(self, *_):
        view = self.ctx.view
        if view is None:
            return
        word, tone, _ = view.status()
        live = word not in ("Stopped", "Checking")
        worlds_nav = self.nav[WORLDS]
        short = NAV_WORDS.get(word, word)   # the tag is small: "Attention", not a cut-off line
        worlds_nav.set_tag(("Live" if word == "Hosting" else short, tone) if live else None)
        worlds_nav.setToolTip(f"Worlds · {word} on this PC" if live
                              else "Worlds")
        self.update_tray(word, tone, live)

    # Navigation ------------------------------------------------------------------------------
    def restore_window(self):
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        self.diagnostics.record(Event.ACTIVATED)

    def go_back_page(self):
        """The mouse's back button: a step back inside the page first (a flow's earlier step, a settings
        sub-page), else the page the player came from. True when it went somewhere."""
        if getattr(self, "signin", None) is not None and self.shell.currentWidget() is self.signin:
            return False
        return self.trail.back()

    def step_back_inside(self):
        """A step back that stays on this page (Esc in full screen: before leaving it). True when there was one."""
        if getattr(self, "signin", None) is not None and self.shell.currentWidget() is self.signin:
            return False
        return self.trail.back_inside()

    def go_forward_page(self):
        """The mouse's forward button: the step back, taken again."""
        if getattr(self, "signin", None) is not None and self.shell.currentWidget() is self.signin:
            return False
        return self.trail.forward()

    def may_leave_world(self, index, then):
        """False while the world's page holds changes the player wants to keep: they stay there, or ``then`` runs
        once they are saved."""
        strip = getattr(self, "save_strip", None)
        if strip is None or self.stack.currentIndex() != HOSTING:
            return True
        page = strip.page
        if index == HOSTING and (page.chosen or page.key is None):
            return True   # the world just picked (it asked itself), or the page as it is
        if not page.guard.may_go(then):
            return False
        strip.put_away()
        return True

    def open_view(self, index, focus_nav=False):
        if not self.may_leave_world(index, lambda: self.open_view(index, focus_nav)):
            return
        if index == HOSTING and hasattr(self, "views") and hasattr(self.views[HOSTING], "arrive"):
            self.views[HOSTING].arrive()   # a world's page: the card just opened, or the world running here
        leaving = self.stack.currentIndex()
        if index == leaving or not hasattr(self, "page_enter"):
            self._open_view(index, leaving, focus_nav)
            return
        from . import map_art
        art = map_art.store()
        art.pause()   # the arriving page's pictures decode after the fade, not inside its first frame
        try:
            self._open_view(index, leaving, focus_nav)
        finally:
            art.unpause()

    def _open_view(self, index, leaving, focus_nav):
        page = self.stack.currentWidget()
        create_strip = getattr(self, "create_strip", None)
        if create_strip is not None and index != leaving:
            create_strip.put_away()
        list_strip = getattr(self, "list_strip", None)
        if list_strip is not None and index != leaving:
            list_strip.put_away()
        if index != leaving and hasattr(self, "page_enter"):
            self.page_enter.leave(page)   # the picture of the page being left, while it is still on screen
        focused = QApplication.focusWidget()
        if index != leaving and page is not None and focused is not None and page.isAncestorOf(focused):
            self.page_focus[leaving] = focused   # back on this page, the same control has the focus again
        if index != leaving and leaving >= 0:
            self.trail.leaving()   # the way back (build13 feedback)
        self.stack.setCurrentIndex(index)
        if index != leaving and not focus_nav:
            self.restore_focus(index)
        shown = WORLDS if index in (HOSTING, NEW_WORLD) else index   # the world page and New world belong to Worlds
        for page, control in self.nav.items():
            control.setChecked(page == shown)
        if hasattr(self, "views"):
            self.update_live()
        if getattr(self, "save_strip", None) is not None:
            self.save_strip.follow()
        if create_strip is not None:
            create_strip.follow()
        if list_strip is not None:
            list_strip.follow()
        self.pill.select(self.nav.get(shown))
        if getattr(self, "friends_feed", None) is not None:
            self.friends_feed.set_visible(index == FRIENDS)
        view = self.views[index] if hasattr(self, "views") else None
        fading = index != leaving and hasattr(self, "page_enter")
        if fading and view is not None and hasattr(view, "refresh"):
            # Read the page's state before the arriving picture is taken: a refresh after it changed the real
            # page under the fade, and its rows jumped into place when the fade ended (build9 feedback).
            guarded(f"opening page {index}", view.refresh)
        if fading:
            self.page_enter.play(self.stack.currentWidget())
        if focus_nav and index in self.nav:
            self.nav[index].setFocus(Qt.FocusReason.ShortcutFocusReason)
        if not fading and view is not None and hasattr(view, "refresh"):
            QTimer.singleShot(0, self, view.refresh)

    def restore_focus(self, index):
        widget = self.page_focus.get(index)
        try:
            if widget is not None and widget.isVisibleTo(self.stack.widget(index)) and widget.isEnabled():
                widget.setFocus(Qt.FocusReason.OtherFocusReason)
                return
        except RuntimeError:   # the control was rebuilt (a row of a list) since
            pass
        self.page_focus.pop(index, None)

    def refresh_page(self):
        """The top bar's Refresh: worlds, friends, requests, crews and your profile, on every page (refresh_all)."""
        return self.refreshing.press() if hasattr(self, "views") else False

    @property
    def search_panel(self):
        """The results under the top bar's search field (worlds, settings, Connect's places, codes, Help)."""
        if getattr(self, "_search_drop", None) is None:
            self._search_drop = SearchDrop(self, self.search_field)
        return self._search_drop

    def open_search(self):
        """Ctrl+K: type into the top bar's search field."""
        self.search_panel.open()
        return self.search_panel

    def take_me_there(self, page, target=None):
        """Help's "Take me there" (build13 plan): open ``page`` and light up the exact control: a setting's
        row with its group and Settings page opened, Check for updates, the account menu, a page's nav item."""
        from .components import SettingRow
        from .overlays import open_setting
        spot = None
        settings = self.views[SETTINGS]
        if target and target.startswith("setting:"):
            row = next((r for r in settings.findChildren(SettingRow) if r.title.text() == target[8:]), None)
            if row is not None:
                open_setting(self, row)
                spot = row
        if target == "report":   # Report a problem is the place itself
            self.report_problem()
            return None
        if target == "ready":   # Home's Get this PC ready (or this PC's status once it is)
            from .views.tour import target as tour_target
            self.open_view(HOME)
            spot = tour_target(self, "ready") or self.nav.get(HOME)
        elif target == "tour-card":   # the Sharever tour lives on Home only (21 Dec)
            self.open_view(HOME)
            spot = getattr(self.views[HOME], "tour", None) or self.nav.get(HOME)
        elif target == "diagnostics":
            self.open_view(DIAGNOSTICS)
            spot = getattr(self.views[DIAGNOSTICS], "status_card", None)   # the checks, not Save
        if spot is None:
            pages = {"diagnostics": DIAGNOSTICS, "hosting": HOSTING, "friends": FRIENDS, "support": SUPPORT,
                     "check-updates": SETTINGS, "world-action": WORLDS, "world-card": WORLDS, "new-world": WORLDS}
            self.open_view(pages.get(target, page))
            if target in ("world-action", "world-card", "new-world"):
                spot = self.worlds_spot(target)
            elif target == "check-updates" and hasattr(settings, "open_section"):
                settings.open_section("general", open_groups=False)
                spot = getattr(settings, "check_button", None)
            elif target == "account":
                spot = self.account
            else:
                spot = self.nav.get(WORLDS if self.stack.currentIndex() in (HOSTING, NEW_WORLD)
                                    else self.stack.currentIndex())
        self.light_up(spot)
        return spot

    def light_up(self, spot):
        """An accent ring around ``spot`` for a moment: what a search or an answer led to."""
        from .components import Spotlight
        if getattr(self, "spotlight", None) is None:
            self.spotlight = Spotlight(self.root)
        self.spotlight_target = spot
        # After the page has come in and laid out (and the row scrolled into view).
        QTimer.singleShot(0, self.spotlight, lambda: self.spotlight.show_on(spot))   # gone with the window

    def worlds_spot(self, target):
        """The control on Worlds an answer is about: a world's Start, Stop or Join (the first one shown), the
        world's card, or New world. Worlds' own nav item when the list has none of them."""
        from PySide6.QtWidgets import QFrame
        from .plain_buttons import QPushButton
        worlds = self.views[WORLDS]
        if target == "new-world":
            control = getattr(worlds, "new_world", None)
            return control if control is not None and control.isVisibleTo(worlds) else self.nav.get(WORLDS)
        plays = ("Start", "Stop", "Join", "Use the save on this PC…")
        action = next((b for b in worlds.findChildren(QPushButton)
                       if (b.property("web") or b.text() in plays) and b.isVisibleTo(worlds)), None)
        if action is None:
            return self.nav.get(WORLDS)
        if target == "world-card":
            holder = action.parentWidget()
            while holder is not None and holder is not worlds and not (
                    isinstance(holder, QFrame) and holder.objectName() in ("card", "worldCard")):
                holder = holder.parentWidget()
            return holder if holder is not None and holder is not worlds else action
        return action

    def open_help(self, query="", problem_code=None, origin="help"):
        """Help with the search already typed in, from a problem banner or Diagnostics."""
        self.views[HELP].prefill(query, problem_code, origin)
        self.open_view(HELP)

    def open_web(self, path):
        if not QDesktopServices.openUrl(QUrl(SITE_ORIGIN + path)):
            self.diagnostics.record(Event.WEB_OPEN_FAILED)
            dialog(self, "Couldn’t open your browser", "Open sharever.app in your browser to continue.", warning=True)

    def show_state_error(self, message):
        self.state_error.setText(message)
        self.state_error.show()

    def record_device_state(self, state):
        event = {
            ConnectionState.WAITING: Event.DEVICE_WAITING,
            ConnectionState.CONNECTED: Event.DEVICE_CONNECTED,
            ConnectionState.LOST: Event.DEVICE_LOST,
            ConnectionState.RECONNECT: Event.DEVICE_RECONNECT,
        }.get(state)
        if event is not None:
            self.diagnostics.record(event)
        linked = getattr(self.hosting, "device_linked", None)
        if callable(linked) and state in (ConnectionState.CONNECTED, ConnectionState.RECONNECT):
            linked(state is ConnectionState.CONNECTED)   # friends' worlds follow the link right away

    @property
    def preferences(self):
        return self.ui.preferences

    def change_preference(self, key, value):
        if self.can_save:
            updated = replace(self.preferences, **{key: value})
            try:
                self.store.save(updated)
            except StateError:
                self.diagnostics.record(Event.STATE_WRITE_FAILED)
                self.show_state_error("Couldn’t save that setting. Check that Connect can write to your user folder, then try again.")
            else:
                self.ui.preferences = updated
                QApplication.instance().setProperty("reduceMotion", updated.reduce_motion)
                self.state_error.hide()
                return
        control = self.preferences_controls[key]
        previous = control.blockSignals(True)
        control.setChecked(getattr(self.preferences, key))
        control.blockSignals(previous)

    FOLD_MS = 240

    def update_layout(self, animate=False):
        """Icons only when the window is narrow or the player folded the sidebar. The player's fold glides over
        240 ms on the frame clock; a window resized past the breakpoint changes at once, with the resize."""
        settings = TOKENS["desktop"]
        narrow = self.width() < settings["compactBreakpoint"]
        if self.fold_button.isHidden() != narrow:
            self.fold_button.setVisible(not narrow)
        # The top search keeps its width while the sidebar folds (build16: it shrank to an icon with the fold);
        # only a window too narrow for it makes it an icon.
        if getattr(self, "search_field", None) is not None:
            self.search_field.set_compact(narrow)
        compact = narrow or bool(getattr(self.preferences, "sidebar_collapsed", False))
        if self.compact == compact:
            return
        first = self.compact is None
        self.compact = compact
        animate = animate and not first and self.isVisible()
        if animate:
            self.start_fold_cover()
        self.fold.to(1.0 if compact else 0.0, animate=animate, name=self.FOLD_MS)
        if first:
            self.apply_fold(self.fold.value, force=True)

    def apply_fold(self, fold, force=False):
        settings = TOKENS["desktop"]
        wide, slim = settings["sidebar"], settings["compactSidebar"]
        width = round(wide + (slim - wide) * fold)
        if width != self.sidebar.width() or force:
            self.sidebar.setFixedWidth(width)
            side = round(12 - 3 * fold)
            kept = self.sidebar.layout().contentsMargins()   # above and below: the sidebar's own (Sidebar.fit)
            self.sidebar.layout().setContentsMargins(side, kept.top(), side, kept.bottom())
        for control in [*self.nav.values(), *self.later, self.fold_button]:
            control.set_fold(fold)
        icons = fold >= 0.5   # the words beside the sidebar switch half-way, while they are already faint
        if force or icons != getattr(self, "folded_words", None):
            self.folded_words = icons
            # The Connect badge stays when folded: the top bar keeps its width (21 Dec, the owner).
            self.account_title.setVisible(not icons)
            self.account_detail.setVisible(not icons)
            if not icons:
                self.fit_account()   # the words back: the row as tall as their two lines
            # Folded: the presence dot alone, exactly in the middle of the tile, at rest and on hover (the owner,
            # 21 Dec: it sat left of centre). The dot is then the row's only item, so it takes the whole tile:
            # no margins, so it stays centred however tall the tile is while the sidebar folds or is short.
            self.account_chip.setContentsMargins(*((0, 0, 0, 0) if icons else (16, 8, 10, 8)))
            self.account_chip.setStretch(1, 0 if icons else 1)   # the (empty) words take no width when folded
            self.account_chip.setAlignment(self.account_dot, Qt.AlignmentFlag.AlignCenter if icons
                                           else Qt.AlignmentFlag.AlignVCenter)
            self.fold_button.icon_name = "ClosePane" if icons else "OpenPane"
            self.fold_button.label = "Expand" if icons else "Collapse"
            self.fold_button.setAccessibleName("Expand the sidebar" if icons else "Collapse the sidebar")
            self.fold_button.setToolTip(("Expand" if icons else "Collapse") + " the sidebar")
            self.update_offline()
            self.update_live()
        self.sidebar.layout().activate()   # the buttons at this step's width first: the pill then fits them (it
        self.pill.follow()                 # lagged a step behind, a pixel off at the end of the selected item)
        if self.fold_cover is not None:
            self.main_area.layout().activate()   # the sidebar's new width, now
            self.fold_cover.follow()

    def start_fold_cover(self):
        """While the sidebar folds, the open page is a picture that slides with the pages' edge instead of laying
        itself out and painting at every width (Home: 24 ms a frame at 150 %). The page is laid out once, at the
        width it will have when the fold ends, before the first frame; the picture is of that layout, so the last
        frame of the fold is the page exactly as it stays, pixel for pixel (build16, the owner's 4K video: a picture
        of the old width was swapped for the new layout at the end, which jumped)."""
        if self.fold_cover is not None or self.stack.isHidden() or self.page_enter.isVisible():
            return
        from .components import FoldCover
        stack = self.stack
        top_left = stack.mapTo(self.main_area, QPoint(0, 0))
        gap = top_left.x() - self.sidebar.geometry().right() - 1
        height = stack.height()

        def room():   # right of the sidebar, to the window's edge
            left = self.sidebar.geometry().right() + 1 + gap
            return QRect(left, top_left.y(), self.main_area.width() - left, height)

        settings = TOKENS["desktop"]
        edge = settings["sidebar"] - settings["compactSidebar"]
        grow = edge if self.compact else -edge   # folding gives the page room; unfolding takes it back
        start_left = self.sidebar.geometry().right() + 1
        # A page centres its column: the room growing by d moves the column by about d/2, not d. The picture (the
        # new layout) starts with its column where the old column was, and slides on top of the edge's own move
        # until that offset is gone at the end.
        from .pages import Page
        page = next((p for p in stack.currentWidget().findChildren(Page) if p.isVisible() and not p.flush), None) \
            if stack.currentWidget() is not None else None
        offset = 0
        if page is not None:
            offset = page.sides_for(page.width())[0] - page.sides_for(page.width() + grow)[0]

        def shift():
            moved = start_left - (self.sidebar.geometry().right() + 1)   # how far the edge has gone
            left = 1.0 - (moved / grow) if grow else 0.0
            return round(offset * min(1.0, max(0.0, left)))

        # The page at its final width, laid out now and kept there (hidden under the picture) until the fold ends.
        self.fold_limits = (stack.minimumWidth(), stack.maximumWidth())
        final = max(1, stack.width() + grow)
        stack.setFixedWidth(final)
        stack.resize(final, height)
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        self.fold_cover = FoldCover(stack, self.main_area, room, shift if offset else None)   # grabs: updates on
        stack.setUpdatesEnabled(False)   # under the picture from here: no painting at every step

    def end_fold_cover(self):
        cover, self.fold_cover = self.fold_cover, None
        if cover is not None:
            self.stack.setMinimumWidth(self.fold_limits[0])
            self.stack.setMaximumWidth(self.fold_limits[1])
            self.stack.setUpdatesEnabled(True)
            # The page at its new width, laid out and painted before the picture goes: closed first, the frame
            # after the fold showed the page's old pixels at its old place for one refresh (a jump at the end).
            self.main_area.layout().activate()
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            repaint_now(self.stack)
            cover.close_cover()

    def toggle_sidebar(self):
        if self.width() < TOKENS["desktop"]["compactBreakpoint"]:
            return   # the window is too narrow for names: it stays icons only
        updated = replace(self.preferences, sidebar_collapsed=not self.preferences.sidebar_collapsed)
        if self.can_save:
            try:
                self.store.save(updated)
            except StateError:
                self.diagnostics.record(Event.STATE_WRITE_FAILED)   # still folds; only not remembered
        self.ui.preferences = updated
        self.update_layout(animate=True)

    def use_custom_title_bar(self):
        self.caption_buttons = title_bar.CaptionButtons(self)
        row = self.top_bar.layout()
        margins = row.contentsMargins()
        row.setContentsMargins(margins.left(), 0, 0, margins.bottom())
        row.addSpacing(12)
        row.addWidget(self.caption_buttons, 0, Qt.AlignmentFlag.AlignTop)
        self.title_frame = title_bar.TitleBarFrame(self, self.top_bar, self.caption_buttons)

    def nativeEvent(self, event_type, message):
        frame = getattr(self, "title_frame", None)
        if frame is not None:
            handled, result = frame.native_event(event_type, message)
            if handled:
                return True, result
        return super().nativeEvent(event_type, message)

    def client_mods_active(self, state):
        """The window came to the front: world mod lists older than CATCH_UP are read again (no timer)."""
        mods = getattr(self.ctx, "client_mods", None)
        if state == Qt.ApplicationState.ApplicationActive and mods is not None:
            mods.catch_up()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and getattr(self, "full_screen", None) is not None:
            if getattr(self, "title_frame", None) is not None:
                self.caption_buttons.sync()
            self.full_screen.state_changed()

    def keyPressEvent(self, event):
        """Keys nothing on the page took: Esc's last steps (shortcuts.py)."""
        if event.key() == Qt.Key.Key_Escape and self.keys.escape(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "title_frame", None) is not None:
            self.title_frame.apply_styles()   # Qt may reset the styles when it (re)creates the native window
        if getattr(self, "signin", None) is not None and self.shell.currentWidget() is self.signin:
            QTimer.singleShot(0, self, lambda: self.signin is not None and self.signin.focus_first())
        elif self.focusWidget() in (None, *self.nav.values()):
            QTimer.singleShot(0, self, self.stack.setFocus)
        self.schedule_flush_measure()
        self.watch_drives(True)
        if not getattr(self, "_warmed", False):
            self._warmed = True
            QTimer.singleShot(1500, self, self.warm_pages)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.watch_drives(False)

    def watch_drives(self, shown):
        prep = getattr(getattr(self, "ctx", None), "preparation", None)
        if prep is not None:
            prep.on_screen(shown)

    def show_ahead(self, index):
        """Show ``index`` under the page on screen and paint it, then hide it, all before Qt paints again, so
        nothing shows. A page's first showing styles and lays out every part that was waiting for it
        (38 ms for Worlds at 2560 x 1440, during the click); after this its first visit starts the fade at once.
        Skipped while someone types, a key or button is held, or a popup is open."""
        app = QApplication.instance()
        current = self.stack.currentIndex()
        focus = QApplication.focusWidget()
        if index == current or app.mouseButtons() != Qt.MouseButton.NoButton or (
                focus is not None and focus.inherits("QLineEdit")) or QApplication.activePopupWidget() is not None \
                or self.page_enter.running:
            return
        page = self.stack.widget(index)
        # Only this page shows and hides: the page on screen gets no Hide or Show, so nothing on it moves.
        page.setGeometry(self.stack.contentsRect())
        page.lower()
        try:
            page.setVisible(True)
            self.page_enter.picture(page)
        finally:
            page.setVisible(False)
        if focus is not None and focus.isVisible() and QApplication.focusWidget() is not focus:
            focus.setFocus(Qt.FocusReason.OtherFocusReason)

    def show_part_ahead(self, index, key):
        """The same for the page ``key`` inside page ``index`` (views' AHEAD): its first visit cost 53 ms in the press."""
        view = self.views[index]
        if index != self.stack.currentIndex():
            with view.standing_on(key) as there:
                if there:
                    self.show_ahead(index)

    def warm_pages(self, pages=None):
        """Lay out every page once, one per idle moment after the window opens, so the first visit to a page
        doesn't pay for styling and laying out its widgets during the click (build9: page changes felt slow)."""
        if pages is None:
            pages = [i for i in range(self.stack.count()) if i != self.stack.currentIndex()]
            # Worlds first: it is the page a first visit most often goes to, and the one whose map pictures
            # take longest to decode (they decode while it is drawn off screen here).
            pages.sort(key=lambda i: i != WORLDS)
            # The world list from sharever.app, read now while nothing moves: the first visit to Worlds lays
            # out from it at once instead of fetching it then and moving its rows after the fade.
            worlds = self.views[WORLDS] if hasattr(self, "views") else None
            if hasattr(worlds, "preload"):
                guarded("reading the world list ahead", worlds.preload)
        if not self.isVisible():
            return
        if getattr(self, "signin_fade", None) is not None:   # on the way to Home: after it
            QTimer.singleShot(400, self, lambda: self.warm_pages(pages))
            return
        from .frame_clock import clock
        # Step 8, 4K: nor while anything at all moves, for a while (the sidebar's pill still gliding after a
        # page change missed 22 ms frames under a page drawn ahead). Something that never stops (a spinner)
        # holds it back WARM_PATIENCE tries at most.
        tries = getattr(self, "_warm_tries", 0)
        small = bool(clock().running) and tries < WARM_PATIENCE
        self._warm_tries = tries + 1 if small else 0
        if small or self.page_enter.running or any(getattr(a, "big", False) for a in clock().running) \
                or clock().scrolled_lately():
            # 19 Dec: nor when the wheel turned in the last second (a glide and its pause): drawing Home ahead
            # (84 ms at 2400 x 1320) landed between two wheel flicks on Worlds and stalled the scroll.
            # Never during a page fade, nor during any other big motion (a group folding, a scroll): laying out
            # and painting a whole page here costs about 10-20 ms at 2560 and a fade frame has 20 (round 3: the
            # fade into Home missed its budget when this timer landed in it; build13: a Settings group closing
            # right after start stalled 25-45 ms three times, with Support and Home being drawn ahead).
            QTimer.singleShot(WARM_DURING_FADE_MS, self, lambda: self.warm_pages(pages))
            return
        if not pages:
            QTimer.singleShot(60, self, self.warm_popups)
            return
        index = pages.pop(0)
        if isinstance(index, tuple):   # a page inside a page (Settings' My game)
            guarded("showing a page's own page ahead", lambda: self.show_part_ahead(*index))
        else:
            guarded("laying out a page ahead", lambda: warm_page(self.stack.widget(index), self.stack.contentsRect()))
            guarded("showing a page ahead", lambda: self.show_ahead(index))
            view = self.views[index] if hasattr(self, "views") else None
            pages[:0] = [(index, key) for key in getattr(view, "AHEAD", ())]
        QTimer.singleShot(60, self, lambda: self.warm_pages(pages))

    def warm_popups(self):
        """Build, style and lay out every select's list and the top bar's menus while nothing moves, so the
        first opening only draws them (round 3: a select's first opening missed ten frames)."""
        from .theme import Select
        from .popover import PopMenu
        if not self.isVisible() or QApplication.activePopupWidget() is not None:
            return
        for select in self.findChildren(Select):
            guarded("preparing a list ahead", select.prepare)
        for menu in (getattr(self, "more_menu", None), getattr(self, "bell_menu", None)):
            if isinstance(menu, PopMenu) and not menu.is_open():
                def warm(menu=menu):
                    menu._rebuild_if_needed()
                    for widget in [menu, menu.body] + menu.body.findChildren(QWidget):
                        widget.ensurePolished()
                    if menu.body.layout() is not None:
                        menu.body.layout().activate()
                guarded("preparing a menu ahead", warm)
        backdrop = self.centralWidget()
        if hasattr(backdrop, "warm_straight"):
            guarded("preparing the background ahead", backdrop.warm_straight)
        from .frame_clock import clock, settle_heap
        # Then every page is built and loaded: out of the collector's way.
        code_ahead.load_the_rest(self, lambda: clock().when_idle("settle the heap", settle_heap))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "sidebar"):
            self.update_layout()
        from .frame_clock import clock
        clock().set_size((self.width(), self.height()))
        self.schedule_flush_measure()

    # The cadence of big motion -----------------------------------------------------------------
    def schedule_flush_measure(self):
        if not self.isVisible() or QApplication.platformName() in ("offscreen", "minimal"):
            return   # measured on a real screen only, and again when the window is shown or resized
        timer = getattr(self, "_flush_timer", None)
        if timer is None:
            timer = self._flush_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self.measure_flush)
        timer.start(600)

    def measure_flush(self):
        """How long one frame of a big motion takes to reach the screen at this window size: the content
        column's picture (copied from what is on screen, so nothing visibly changes) drawn and flushed three
        times. The clock then steps big motion at a cadence this window can hold (design, round 3)."""
        from .frame_clock import clock
        if not self.isVisible() or self.isMinimized() or not hasattr(self, "page_enter") \
                or QApplication.platformName() in ("offscreen", "minimal"):   # no real screen to measure
            return
        c = clock()
        if c.running or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self.schedule_flush_measure()   # not while anything moves or is held
            return
        enter = self.page_enter
        column = enter.column_of(self.stack.currentWidget()) if hasattr(enter, "column_of") else \
            self.stack.contentsRect()
        picture = enter.on_screen(column) if hasattr(enter, "column_of") else None
        if picture is None:
            return
        probe = FlushProbe(enter.parentWidget(), picture,
                           QRect(self.stack.mapTo(enter.parentWidget(), column.topLeft()), column.size()))
        try:
            samples = []
            for _ in range(3):
                started = time.perf_counter()
                repaint_now(probe)
                samples.append((time.perf_counter() - started) * 1000)
        finally:
            probe.hide()
            probe.deleteLater()
        c.set_flush(sorted(samples)[1])

    # Window size ---------------------------------------------------------------------------------
    def open_at_default_size(self):
        """Every start opens at the default size (1360 x 900), centred on the main screen's work area and made
        to fit it; nothing about the window is remembered (the redesign plan)."""
        settings = TOKENS["desktop"]
        app = QApplication.instance()
        screen = app.primaryScreen() if app is not None and app.platformName() not in ("offscreen", "minimal") \
            else None
        area = screen.availableGeometry().getRect() if screen is not None else None
        x, y, width, height = opening_geometry(tuple(settings["defaultWindow"]), tuple(settings["minimumWindow"]),
                                               area, self.frame_around(screen))
        self.setMinimumSize(min(width, settings["minimumWindow"][0]), min(height, settings["minimumWindow"][1]))
        self.setGeometry(x, y, width, height)

    def frame_around(self, screen):
        """What Windows draws around the window on ``screen``; nothing with Connect's own title bar."""
        if screen is None or title_bar.wanted(getattr(self.ui, "custom_title_bar", False)):
            return (0, 0, 0, 0)
        return native_frame(screen.devicePixelRatio())

    def keep_opening_size_as_minimum(self):
        """build13 (the owner): the window can't be made smaller than the size it opens at: 1360 x 900, or what fits
        a smaller screen. Minimize, maximize and close work as always. Called by the app's start (tests size their
        windows freely); a move to another screen, or a new scaling or taskbar there, sets it again."""
        self.lock_minimum()
        self.watched_screen = None
        self.watch_screen()
        handle = self.windowHandle()
        if handle is None:   # the native window comes with the first show
            self.winId()
            handle = self.windowHandle()
        if handle is not None:
            handle.screenChanged.connect(lambda _screen: (self.watch_screen(), self.lock_minimum()))

    def watch_screen(self):
        screen = self.screen()
        if screen is self.watched_screen:
            return
        if self.watched_screen is not None:
            try:
                self.watched_screen.availableGeometryChanged.disconnect(self.screen_resized)
            except (RuntimeError, TypeError):   # that screen was unplugged
                pass
        self.watched_screen = screen
        if screen is not None:
            screen.availableGeometryChanged.connect(self.screen_resized)

    def screen_resized(self, *_):
        """The same screen got another scaling, resolution or taskbar: the window fits it again if it doesn't."""
        self.lock_minimum()
        screen = self.screen()
        if screen is None or self.isMaximized() or self.isFullScreen() or self.isMinimized():
            return
        if not screen.availableGeometry().contains(self.frameGeometry()):
            settings = TOKENS["desktop"]
            self.setGeometry(*opening_geometry(tuple(settings["defaultWindow"]), tuple(settings["minimumWindow"]),
                                               screen.availableGeometry().getRect(), self.frame_around(screen)))

    def lock_minimum(self, area=None, frame=(0, 0, 0, 0)):
        settings = TOKENS["desktop"]
        if area is None:
            screen = self.screen()
            area = screen.availableGeometry().getRect() if screen is not None else None
            frame = self.frame_around(screen)
        _, _, width, height = opening_geometry(tuple(settings["defaultWindow"]), tuple(settings["minimumWindow"]),
                                               area, frame)
        self.setMinimumSize(width, height)

    # Notification area -----------------------------------------------------------------------
    def setup_tray(self):
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip("Sharever Connect")
        self.tray_menu = QMenu(self)
        self.tray_status = self.tray_menu.addAction("No world running")
        self.tray_status.setEnabled(False)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Open Sharever Connect", self.restore_window)
        self.tray_menu.addAction("Worlds", self.tray_worlds)
        self.save_action = self.tray_menu.addAction("Save now", self.tray_save)
        self.stop_action = self.tray_menu.addAction("Save and stop", self.tray_stop)
        self.tray_menu.addSeparator()
        self.detach_action = None
        if self.hosting is not None:
            self.detach_action = self.tray_menu.addAction("Quit, keep world running", self.request_detach)
        self.tray_menu.addAction("Quit Sharever Connect", self.request_exit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.messageClicked.connect(self.tray_message_clicked)
        self.update_tray("Stopped", "neutral", False)
        if self.tray_available():
            self.tray.show()

    def update_tray(self, word, tone, live):
        if not hasattr(self, "tray"):
            return
        view = self.ctx.view
        running = view is not None and view.running
        title = view.world_title() if running else ""
        if running:
            players = view.players_text()
            suffix = "" if players in ("—", "Checking…") else f" · {players} {'player' if players == '1' else 'players'}"
            # "Hosting Island Crew · 3 players", "Saving Island Crew", "Island Crew needs attention"
            status = (f"{word} {title}" if word in ("Hosting", "Starting", "Saving", "Stopping", "Preparing")
                      else f"{title} {word.lower()}" if word == "Needs attention" else f"{title} · {word}") + suffix
        else:
            status = "No world running" if not live else word
        network = network_of(self.ctx)
        if network is not None and network.guest is not None:
            visiting = f"Visiting {visit_name(self.ctx, network.guest)}"
            # "Hosting Island Crew · Visiting Bob's Ragnarok", or just "Visiting Bob's Ragnarok"
            status = f"{word} {title} · {visiting}" if running and word == "Hosting" else (
                f"{status} · {visiting}" if running or live else visiting)
            live = True
        self.tray_status.setText(plain(status))   # a world's name can have "&" in it
        self.save_action.setVisible(running)
        self.stop_action.setVisible(running)
        # Windows' own menu has no line for a reason: it follows the words.
        busy = "Connect is busy with another step" if running and self.hosting.busy else ""
        why = busy if running and view.can_control() else {
            "Starting": "the world is still starting", "Saving": "the world is being saved",
            "Stopping": "the world is stopping"}.get(word, "Connect is checking the world")
        refuse_native(self.save_action, "Save now", why)
        refuse_native(self.stop_action, "Save and stop", why)
        if self.detach_action is not None:
            self.detach_action.setVisible(running)
            refuse_native(self.detach_action, "Quit, keep world running", busy)
        self.tray.setToolTip(f"Sharever Connect · {status}" if live else "Sharever Connect")
        self.tray.setIcon(tray_icon(self.app_icon, tone if live and tone != "neutral" else None))

    def tray_worlds(self):
        self.restore_window()
        self.open_view(WORLDS)

    def tray_save(self):
        save_now(self.ctx)

    def tray_stop(self):
        if self.hosting is None:
            return
        self.restore_window()
        title = self.ctx.view.world_title() or "this world"
        if confirm(self, f"Stop {title}?",
                   "Connect saves it first. Everyone playing will be disconnected.",
                   "Save and stop"):
            save_and_stop(self.ctx)

    # Notifications ---------------------------------------------------------------------------
    def in_front(self):
        return self.isVisible() and not self.isMinimized() and self.isActiveWindow()

    def deliver(self, note):
        """In-app toast while Connect is in front, otherwise a Windows notification from the tray icon."""
        if not hasattr(self, "toasts"):
            return
        self.remember_note(note.title, note.body, note.tone,
                           (note.action, note.run) if note.action and note.run else None, note.kind)
        if self.in_front():
            action = (note.action, note.run) if note.action and note.run else None
            if action and note.more:
                action = [action, *note.more]
            picture = picture_for(self, note.title, note.body, note.kind)
            self.toasts.show(note.title, note.body, note.tone, action, note.lifetime,   # already in the list
                             tile=NotePicture(picture, note.tone, note.kind, 40) if picture else None)
            return
        if note.kind == "saving" or not self.ui.notifications or not self.tray_available():
            return
        if game_in_front():   # never over the game: the note waits in the bell
            return
        icons = {"error": QSystemTrayIcon.MessageIcon.Critical, "warning": QSystemTrayIcon.MessageIcon.Warning}
        self.tray_target = note
        self.tray.show()
        from .views.notify import BODY_MOST, TITLE_MOST, cut_at_word
        self.tray.showMessage(cut_at_word(note.title, TITLE_MOST), cut_at_word(note.body, BODY_MOST) or
                              "Sharever Connect", icons.get(note.tone, self.app_icon), 6000)

    def tray_message_clicked(self):
        note, self.tray_target = self.tray_target, None
        self.restore_window()
        if note is not None and note.kind == "idle_warning" and note.run is not None:
            note.run()  # clicking the warning keeps the world running
        if note is not None and note.page is not None:
            self.open_view(note.page)

    def tray_available(self):
        return QSystemTrayIcon.isSystemTrayAvailable()

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restore_window()

    # Lifecycle -------------------------------------------------------------------------------
    def activity(self):
        if self.hosting is not None:
            active = self.hosting.active()
            return {True: HostActivity.ACTIVE, False: HostActivity.IDLE, None: HostActivity.UNKNOWN}[active]
        try:
            status = self.host_activity()
            if isinstance(status, HostActivity):
                return status
        except Exception:
            pass
        self.diagnostics.record(Event.HOST_STATUS_UNAVAILABLE)
        return HostActivity.UNKNOWN

    def update_host_tray(self):
        self.update_live()

    def request_detach(self):
        if not self.hosting or self.hosting.busy or self.hosting.evidence.process_running is not True:
            return
        self.restore_window()
        message = ("Your world keeps running in the background, so your friends can keep playing. Open Connect "
                   "again to save or stop it.")
        if not may_quit(self, lambda: self.request_detach()):
            return
        if confirm(self, "Keep your world running?", message, "Quit Connect") and not self.hosting.busy:
            self.finish_exit()

    def closeEvent(self, event):
        if self.quitting:
            event.accept()
            return
        activity = self.activity()
        if self.tray_available() and (self.preferences.keep_in_tray or activity != HostActivity.IDLE):
            event.ignore()
            self.tray.show()
            self.hide()
            self.full_screen.leave()   # hidden already: it comes back from the tray at its normal size
            self.diagnostics.record(Event.TRAY)
        elif activity != HostActivity.IDLE or (self.preparation and self.preparation.busy):
            event.ignore()
            self.request_exit()
        elif not may_quit(self, lambda: self.request_exit()):
            event.ignore()
        else:
            event.accept()
            self.finish_exit()

    def request_exit(self):
        if self.preparation and self.preparation.busy:
            self.restore_window()
            self.open_view(HOSTING, focus_nav=True)
            doing = self.ctx.preparation.doing()
            Dialog(self, "Server files are still downloading" if doing == "Downloading" else
                   f"Connect is {doing.lower()} the server files",
                   "Let it finish first. It only takes a moment." if doing == "Deleting" else
                   f"Let the {'download' if doing == 'Downloading' else 'move' if doing == 'Moving' else 'check'} "
                   "finish, or press Cancel next to it.",
                   confirm="OK", cancel=None).exec()
            return
        activity = self.activity()
        if activity != HostActivity.IDLE:
            self.restore_window()
            if activity == HostActivity.ACTIVE:
                detail = ("Your world is still running. Stop it first, or just close the window: Connect stays by "
                          "the clock.")
            else:
                detail = "Connect couldn’t confirm whether a world is running. Check Home before quitting."
                self.open_view(DIAGNOSTICS)
            Dialog(self, "Connect needs to stay open", detail, confirm="OK", cancel=None).exec()
            return
        if not may_quit(self, lambda: self.request_exit()):
            return
        crew = getattr(self.ctx, "crew", None)
        unsent = getattr(crew, "unsent_last_saves", None)
        worlds = unsent() if callable(unsent) else []
        if worlds:
            # The crew can continue a world only from a save that reached them (0.4.8). Asked only when
            # another PC could host it: a world nobody else can host has nothing to wait for.
            online = getattr(crew, "crew_online", None)
            online = online(worlds) if callable(online) else None   # True / False / None (not known)
            others = self.crew_can_host(worlds)                       # True / False / None (not known)
            if online is None:
                online = None if others is not False else False       # nobody else can host: nothing to wait for
            if online is not False:
                self.restore_window()
                # Only a press on Quit anyway quits. Esc and the × close the question, never Connect (25 Dec review:
                # Quit anyway was the window's way back, so the × every dialog has now quit).
                if not confirm(self, "Your crew doesn’t have the last save yet",
                               "Keep Connect open for a minute so it can send it. If you quit now, your crew can’t "
                               "go on until Connect runs here again.", "Quit anyway", cancel=None,
                               recommend=("Keep Connect open", lambda: None)):
                    return
            elif others:
                self.restore_window()
                if not Dialog(self, "Your crew doesn’t have the last save yet",
                              "None of your crew’s PCs are online. They get the save the next time both PCs run "
                              "Connect.", confirm="Quit", cancel="Keep Connect open").exec():
                    return
        self.finish_exit()

    def crew_can_host(self, world_ids):
        """True when a crew of one of ``world_ids`` has another member who can host it, False when its crews
        are known and none does, None when Connect doesn't know the crews (yet)."""
        social = getattr(self.ctx, "social", None)
        crews = getattr(social, "crews", None)
        if not crews:
            return None
        wanted = {str(world_id).lower() for world_id in world_ids}
        for crew in crews:
            if wanted & {str(world_id).lower() for world_id, _ in getattr(crew, "worlds", ())}:
                hosts = [member for member in getattr(crew, "members", ()) if getattr(member, "can_host", False)]
                if len(hosts) >= 2:   # this PC's player and someone else
                    return True
        return False

    # Updates ---------------------------------------------------------------------------------
    def update_blocked(self):
        """Why Connect can't close for an update right now, or ""."""
        if self.preparation and self.preparation.busy:
            doing = self.ctx.preparation.doing()
            return ("Let the server files finish downloading first. Connect closes while it updates."
                    if doing == "Downloading" else
                    f"Connect is {doing.lower()} the server files. Let that finish first. Connect closes while it updates.")
        transfers = self.ctx.transfers
        if transfers is not None and transfers.moving():
            return "Wait until the world copy has finished. Connect closes while it updates."
        if self.hosting is not None and self.hosting.busy:
            return "Wait until Connect has finished with your world. Connect closes while it updates."
        activity = self.activity()
        if activity == HostActivity.ACTIVE:
            return "Save and stop your world first. Connect closes while it updates."
        if activity != HostActivity.IDLE:
            return "Connect couldn’t confirm that no world is running. Check Home first, then try again."
        crew = getattr(self.ctx, "crew", None)
        unsent = getattr(crew, "unsent_last_saves", None)
        worlds = unsent() if callable(unsent) else []
        if worlds:
            sender = getattr(crew, "sender", None)
            pending = getattr(sender, "final_pending", None)
            if callable(pending) and any(pending(world) for world in worlds):
                return "Wait until Connect has packed your world’s last save. Connect closes while it updates."
            online = getattr(crew, "crew_online", None)
            if callable(online) and online(worlds):
                return ("Wait until your crew has your world’s last save. It takes a minute or two. Connect "
                        "closes while it updates.")
        return ""

    def update_changed(self):
        updates = self.ctx.updates
        if updates.state == "available" and updates.version != self.update_told:
            self.update_told = updates.version
            if self.isVisible() and self.preferences.update_later != updates.version:
                QTimer.singleShot(0, self, lambda version=updates.version: self.offer_update_popup(version))
            else:
                self.ctx.toast(f"Sharever Connect {updates.version} is available",
                               "Your worlds and settings stay. It takes about a minute.", "info",
                               ("Update…", lambda: self.open_view(SETTINGS)))
        if updates.state == "ready" and self.update_requested:
            self.install_update()
        elif updates.state == "failed":
            self.update_requested = False

    def offer_update_popup(self, version):
        """Once per version: what's new and that nothing is lost. "Later" isn't asked again for it."""
        updates = self.ctx.updates
        if updates.state != "available" or updates.version != version:
            return
        notes = updates.update.notes if updates.update is not None else ""
        sections = updates.update.sections if updates.update is not None else ()
        dialog = Dialog(self, f"Sharever Connect {version} is ready", UPDATE_PROMISE,
                        confirm="Update now", cancel="Later")
        if sections:
            whats_new(dialog.body, sections)
        elif notes:
            dialog.body.addWidget(label("What’s new", "row-title"))
            dialog.body.addWidget(label(notes, "small", wrap=True))
        if dialog.exec() == Dialog.DialogCode.Accepted:
            self.start_update()
        else:
            self.change_preference("update_later", version)

    def start_update(self):
        """The user's click: download if needed, then close and install."""
        updates = self.ctx.updates
        blocked = self.update_blocked()
        if blocked:
            Dialog(self, "Update after your world stops", blocked, confirm="OK", cancel=None).exec()
            return False
        self.update_requested = True
        if updates.state == "ready":
            return self.install_update()
        return updates.start_download()

    def install_update(self):
        updates = self.ctx.updates
        self.update_requested = False
        blocked = self.update_blocked()
        if blocked:   # something started while the update downloaded
            Dialog(self, "Update downloaded", blocked + " Then choose Install update in Settings.",
                   confirm="OK", cancel=None).exec()
            return False
        if not may_quit(self, lambda: self.install_update()):
            return False
        if (updates.file is None or updates.update is None
                or not install_after_exit(updates.file, updates.update.sha256)):
            Dialog(self, "Couldn’t start the update",
                   "Download it from sharever.app instead. Your worlds and settings stay.",
                   confirm="OK", cancel=None).exec()
            return False
        self.finish_exit()
        return True

    def finish_exit(self):
        self.quitting = True
        self.tray.hide()
        self.diagnostics.record(Event.EXIT)
        QApplication.instance().quit()
