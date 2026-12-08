"""Native Windows shell: sidebar navigation, pages, notification-area lifecycle."""

from dataclasses import replace
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QMenu, QScrollArea, QStackedWidget, QSystemTrayIcon, QVBoxLayout,
    QWidget,
)

from . import SITE_ORIGIN
from .components import (
    ASSETS, COLORS, TOKENS, TONES, Dialog, Dot, ToastHost, Toggle, button, confirm, dialog, divider, icon, label, mark_pixmap,
)
from .device_session import ConnectionState
from .local import Event, Preferences, StateError
from .platform import set_dark_caption
from .views.common import (
    DIAGNOSTICS, FRIENDS, GAMES, HELP, HOME, HOSTING, NEWS, SETTINGS, SUPPORT, WORLDS, Context, save_and_stop,
    save_now,
)
from .views.diagnostics import DiagnosticsView
from .update_qt import UpdateModel
from .updates import install_after_exit
from .views.feed import FeedModel
from .views.friends import FriendsView
from .views.games import GamesView
from .views.guide import SetupGuide, SetupProgress
from .views.help import HelpView
from .views.home import HomeView
from .views.hosting import HostingView as HostingPage
from .views.idle import AutoStop, IdleTracker
from .views.shutdown import ShutdownAdapter, ShutdownUi
from .views.news import NewsView
from .views.network import FirewallPrompt, network_of, visit_name
from .views.notify import Notifier
from .views.settings import SettingsView
from .views.support import SupportView
from .views.state import CrewWorldsModel, DeviceModel, HandoffModel, HostingView, PreparationModel, TransferModel
from .views.ui_state import UiState
from .views.worlds import WorldsView

UPDATE_PROMISE = ("Nothing will be lost: your worlds, saves, this PC’s link to sharever.app and your settings "
                  "stay as they are. Connect closes, updates and opens again in about a minute.")

# (page, name) in the order the sidebar shows them. Page numbers never change; new pages are appended.
NAVIGATION = ((HOME, "Home"), (WORLDS, "Worlds"), (FRIENDS, "Friends"), (GAMES, "Games"), (HOSTING, "Hosting"), (NEWS, "News"),
              (SETTINGS, "Settings"), (DIAGNOSTICS, "Diagnostics"))
NAV_NAMES = dict(NAVIGATION)
BOTTOM_NAVIGATION = DIAGNOSTICS  # sits at the bottom of the sidebar


def nav_position(page):
    """1-based position of a page in the sidebar (its Ctrl+ shortcut)."""
    return next(index for index, (item, _) in enumerate(NAVIGATION, 1) if item == page)


class HostActivity(Enum):
    IDLE = "idle"
    ACTIVE = "active"
    UNKNOWN = "unknown"


def tray_icon(base, tone=None):
    """The app icon with a small status dot in the corner."""
    if tone is None:
        return base
    image = base.pixmap(QSize(32, 32)).copy()
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor(COLORS["canvas"]))
    painter.setBrush(QColor(TONES[tone]))
    painter.drawEllipse(QPointF(25, 25), 6, 6)
    painter.end()
    return QIcon(image)


# Status words too long for the sidebar's Hosting item; the tooltip keeps the full word.
NAV_WORDS = {"Needs attention": "Attention"}


class MainWindow(QMainWindow):
    def __init__(self, store, diagnostics, host_activity=lambda: HostActivity.IDLE, *,
                 device_session=None, preparation=None, hosting=None, social=None):
        super().__init__()
        self.store = store
        self.diagnostics = diagnostics
        self.host_activity = host_activity
        self.preparation = preparation
        self.hosting = hosting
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
            self.show_state_error("Couldn’t read your saved settings, so Connect is using the defaults. Your original file is safe.")
        # One holder for every preference, so Settings switches and UI progress never overwrite each other.
        self.ui = UiState(store, preferences, writable=self.can_save)
        QApplication.instance().setProperty("reduceMotion", self.preferences.reduce_motion)

        device = DeviceModel(device_session, self.record_device_state, self) if device_session is not None else None
        prep = PreparationModel(preparation, self) if preparation is not None else None
        view = HostingView(hosting, preparation) if hosting is not None and preparation is not None else None
        self.ctx = Context(self, device, prep, hosting, view, diagnostics,
                           lambda index: self.open_view(index, focus_nav=False), self.open_web, self.ui,
                           toast=lambda *args, **kwargs: self.toasts.show(*args, **kwargs))
        self.tray_target = None
        folder = getattr(store, "path", None)
        self.ctx.social = social
        self.ctx.feed = FeedModel(Path(folder).parent if folder else None, self, ui=self.ui)
        # Downloaded updates live next to the state folder, in Connect's "updates" folder.
        self.ctx.updates = UpdateModel(Path(folder).parent.parent / "updates" if folder else None, self)
        self.ctx.updates.changed.connect(self.update_changed)
        self.update_told = None          # the version a toast already announced
        self.update_requested = False    # the user clicked Update: install once it's downloaded
        self.ctx.notifier = Notifier(self.ctx, self.ui, self.deliver, self)
        self.ctx.firewall = FirewallPrompt(self.ctx, self) if hosting is not None else None
        self.ctx.crew_worlds = CrewWorldsModel(hosting) if hosting is not None else None
        self.ctx.handoff = HandoffModel(hosting) if hosting is not None else None
        self.ctx.transfers = TransferModel(hosting) if hosting is not None else None
        self.ctx.shutdown = ShutdownAdapter(hosting, self) if hosting is not None else None
        self.idle = IdleTracker(self.ctx, self.ui, self) if hosting is not None else None
        self.auto_stop = AutoStop(self.ctx, self.ui, self.idle, self) if self.idle is not None and view else None

        root = QWidget()
        self.root = root
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setCentralWidget(root)
        self.sidebar = self.build_sidebar()
        layout.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        self.stack.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        layout.addWidget(self.stack, 1)

        self.toasts = ToastHost(root)
        self.shutdown_ui = ShutdownUi(self, self.ctx.shutdown) if self.ctx.shutdown is not None else None
        settings_view = SettingsView(self.ctx, self.preferences, self.change_preference, self.state_error)
        self.preferences_controls = settings_view.controls
        # Indexed by page number: Home 0 … Support 5, then Games 6, News 7, Help 8 and Friends 9.
        self.ctx.open_help = self.open_help
        self.views = (HomeView(self.ctx), WorldsView(self.ctx), HostingPage(self.ctx), settings_view,
                      DiagnosticsView(self.ctx), SupportView(self.ctx), GamesView(self.ctx), NewsView(self.ctx),
                      HelpView(self.ctx), FriendsView(self.ctx))
        for widget in self.views:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(widget)
            self.stack.addWidget(scroll)
        self.guide = SetupGuide(self.ctx, self.ui, root, on_close=self.guide_closed)
        self.open_view(0)
        self.update_layout()
        self.setup_tray()
        if device is not None:
            device.changed.connect(lambda *_: self.update_account())
        if hosting is not None:
            hosting.changed.connect(self.update_live)
        if prep is not None:
            prep.changed.connect(self.update_live)
        self.ctx.feed.changed.connect(self.update_news_dot)
        self.update_news_dot()
        self.update_account()
        self.update_live()
        set_dark_caption(self)
        if not self.ui.guide_closed and SetupProgress(self.ctx, self.ui).next_open(0) is not None:
            QTimer.singleShot(0, self, self.open_guide)

    # Setup guide -----------------------------------------------------------------------------
    def open_guide(self, index=None):
        self.guide.open(index)

    def guide_closed(self):
        self.views[0].refresh()

    # Sidebar ---------------------------------------------------------------------------------
    def build_sidebar(self):
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 20, 12, 14)
        side.setSpacing(2)

        brand = QHBoxLayout()
        brand.setContentsMargins(10, 0, 4, 0)
        brand.setSpacing(9)
        mark = QLabel()
        mark.setPixmap(mark_pixmap(26))
        mark.setAccessibleName("Sharever")
        brand.addWidget(mark)
        self.wordmark = QLabel('sharever<span style="color:%s">.</span>' % COLORS["accent"])
        self.wordmark.setProperty("role", "wordmark")
        self.wordmark.setTextFormat(Qt.TextFormat.RichText)
        brand.addWidget(self.wordmark)
        brand.addStretch()
        self.badge = label("Connect", "badge")
        brand.addWidget(self.badge)
        side.addLayout(brand)
        side.addSpacing(22)

        self.nav = {}  # page number -> sidebar button
        self.shortcuts = []
        for position, (index, name) in enumerate(NAVIGATION, 1):
            if index == BOTTOM_NAVIGATION:
                side.addStretch()
            control = button(name, lambda checked=False, i=index: self.open_view(i), "nav")
            control.setCheckable(True)
            control.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            control.setIconSize(QSize(18, 18))
            control.setAccessibleName(name)
            control.setToolTip(f"{name} · Ctrl+{position}")
            self.nav[index] = control
            side.addWidget(control)
            shortcut = QShortcut(QKeySequence(f"Ctrl+{position}"), self)
            shortcut.activated.connect(lambda i=index: self.open_view(i, focus_nav=True))
            self.shortcuts.append(shortcut)
        # A small crimson dot on News while there are unseen items.
        self.news_dot = Dot("accent", 7)
        self.news_dot.setParent(self.nav[NEWS])
        self.news_dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.news_dot.hide()
        # Ctrl+K: search Connect and the help pages from anywhere.
        find = QShortcut(QKeySequence("Ctrl+K"), self)
        find.activated.connect(self.open_search)
        self.shortcuts.append(find)
        self.help_button = button("Help", lambda: self.open_view(HELP), "nav")
        self.help_button.setCheckable(True)
        self.help_button.setIconSize(QSize(18, 18))
        self.help_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.help_button.setAccessibleName("Help")
        self.help_button.setToolTip("Quick answers, and Sharever Help when you’re stuck")
        side.addWidget(self.help_button)
        self.support_button = button("Support", lambda: self.open_view(SUPPORT), "nav")
        self.support_button.setCheckable(True)
        self.support_button.setIconSize(QSize(18, 18))
        self.support_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.support_button.setAccessibleName("Support Sharever")
        self.support_button.setToolTip("Help keep Sharever free")
        side.addWidget(self.support_button)
        self.web_button = button("Sharever website", lambda: self.open_web(""), "nav")
        self.web_button.setIcon(icon("External", "secondary", 18))
        self.web_button.setIconSize(QSize(18, 18))
        self.web_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.web_button.setAccessibleName("Open Sharever website")
        self.web_button.setToolTip("Open sharever.app in your browser")
        side.addWidget(self.web_button)
        side.addSpacing(8)
        side.addWidget(divider())
        side.addSpacing(8)

        self.account = QWidget()
        chip = QHBoxLayout(self.account)
        chip.setContentsMargins(10, 2, 4, 2)
        chip.setSpacing(9)
        self.account_dot = Dot("neutral", 8)
        chip.addWidget(self.account_dot)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.account_title = label("This PC", "row-title")
        self.account_detail = label("", "small")
        words.addWidget(self.account_title)
        words.addWidget(self.account_detail)
        chip.addLayout(words, 1)
        self.offline = Toggle("Appear offline")
        self.offline.setToolTip("Appear offline: friends see you as offline. You can still host and play.")
        self.offline.toggled.connect(self.change_appear_offline)
        self.offline.hide()
        self.offline_busy = False
        chip.addWidget(self.offline)
        side.addWidget(self.account)
        return sidebar

    def update_account(self):
        device = self.ctx.device
        if device is None:
            self.account.hide()
            return
        headline, detail, tone = device.summary()
        self.account_dot.set_tone(tone)
        self.account_title.setText((device.account_name or device.device_name)
                                   if device.connection.state is ConnectionState.CONNECTED else "This PC")
        self.account_detail.setText(headline)
        self.account.setToolTip(detail)
        self.account.setAccessibleName(f"Sharever account: {headline}. {detail}")
        self.update_offline()

    def update_offline(self):
        """The Appear offline switch: shown once sharever.app takes it from Connect (contract 2.6)."""
        social = self.ctx.social
        usable = bool(social is not None and social.available and getattr(social, "requests", False))
        self.offline.setVisible(usable and not getattr(self, "compact", False))
        if usable and not self.offline_busy:
            hidden = getattr(social.session, "appear_offline", None) is True
            self.offline.blockSignals(True)
            self.offline.setChecked(hidden)
            self.offline.blockSignals(False)
            if hidden:
                self.account_detail.setText("Appearing offline")

    def change_appear_offline(self, value):
        social = self.ctx.social
        if social is None or not getattr(social, "requests", False) or self.offline_busy:
            self.update_offline()
            return

        def done(result, error):
            self.offline_busy = False
            self.offline.setEnabled(True)
            if error:
                self.toasts.show("Couldn’t change how friends see you", error, "error")
            elif type(result) is bool:
                social.session.appear_offline = result
            self.update_account()

        self.offline_busy = True
        self.offline.setEnabled(False)
        if not social.set_appear_offline(value, done):
            self.offline_busy = False
            self.offline.setEnabled(True)
            self.update_offline()

    def update_live(self, *_):
        view = self.ctx.view
        if view is None:
            return
        word, tone, _ = view.status()
        live = word not in ("Stopped", "Checking")
        hosting_nav = self.nav[HOSTING]
        short = NAV_WORDS.get(word, word)   # the sidebar is narrow: "Hosting · Attention", not a cut-off line
        text = "Hosting" if self.compact else (f"Hosting  ·  {short}" if live and word != "Hosting" else
                                               ("Hosting  ·  Live" if word == "Hosting" else "Hosting"))
        hosting_nav.setText("" if self.compact else text)
        hosting_nav.setToolTip(f"Hosting · {word} · Ctrl+{nav_position(HOSTING)}")
        self.update_tray(word, tone, live)

    def news_unread(self):
        feed = self.ctx.feed
        return bool(feed is not None and feed.unread)

    def update_news_dot(self):
        unread = self.news_unread()
        control = self.nav[NEWS]
        self.news_dot.move(24 if not self.compact else control.width() // 2 + 5, 8)
        self.news_dot.setVisible(unread)
        self.news_dot.raise_()
        control.setAccessibleName("News, new updates" if unread else "News")

    # Navigation ------------------------------------------------------------------------------
    def restore_window(self):
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        self.diagnostics.record(Event.ACTIVATED)

    def open_view(self, index, focus_nav=False):
        self.stack.setCurrentIndex(index)
        for page, control in self.nav.items():
            selected = page == index
            control.setChecked(selected)
            control.setIcon(icon(NAV_NAMES[page], "text" if selected else "secondary", 18))
        self.help_button.setChecked(index == HELP)
        self.help_button.setIcon(icon("Help", "text" if index == HELP else "secondary", 18))
        self.support_button.setChecked(index == SUPPORT)
        self.support_button.setIcon(icon("Heart", "accentHighlight" if index == SUPPORT else "secondary", 18))
        if focus_nav and index in self.nav:
            self.nav[index].setFocus(Qt.FocusReason.ShortcutFocusReason)
        view = self.views[index] if hasattr(self, "views") else None
        if view is not None and hasattr(view, "refresh"):
            QTimer.singleShot(0, self, view.refresh)

    def open_search(self):
        self.open_view(HELP)
        search = self.views[HELP].search
        search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        search.selectAll()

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

    def update_layout(self):
        settings = TOKENS["desktop"]
        compact = self.width() < settings["compactBreakpoint"]
        if self.compact == compact:
            return
        self.compact = compact
        self.sidebar.setFixedWidth(settings["compactSidebar" if compact else "sidebar"])
        self.wordmark.setVisible(not compact)
        self.badge.setVisible(not compact)
        for control, name in zip([self.nav[page] for page, _ in NAVIGATION]
                                 + [self.help_button, self.support_button, self.web_button],
                                 [name for _, name in NAVIGATION] + ["Help", "Support", "Sharever website"]):
            control.setText("" if compact else name)
            control.setProperty("compact", compact)
            control.style().unpolish(control)
            control.style().polish(control)
        self.account_title.setVisible(not compact)
        self.account_detail.setVisible(not compact)
        self.update_offline()
        self.update_live()
        if hasattr(self, "news_dot"):
            self.update_news_dot()

    def showEvent(self, event):
        super().showEvent(event)
        if self.focusWidget() in (None, *self.nav.values()):
            QTimer.singleShot(0, self, self.stack.setFocus)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "sidebar"):
            self.update_layout()

    # Notification area -----------------------------------------------------------------------
    def setup_tray(self):
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip("Sharever Connect")
        self.tray_menu = QMenu(self)
        self.tray_status = self.tray_menu.addAction("No world running")
        self.tray_status.setEnabled(False)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Open Sharever Connect", self.restore_window)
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
        controllable = running and view.can_control() and not self.hosting.busy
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
        self.tray_status.setText(status)
        self.save_action.setVisible(running)
        self.stop_action.setVisible(running)
        self.save_action.setEnabled(controllable)
        self.stop_action.setEnabled(controllable)
        if self.detach_action is not None:
            self.detach_action.setVisible(running)
            self.detach_action.setEnabled(running and not self.hosting.busy)
        self.tray.setToolTip(f"Sharever Connect · {status}" if live else "Sharever Connect")
        self.tray.setIcon(tray_icon(self.app_icon, tone if live and tone != "neutral" else None))

    def tray_save(self):
        save_now(self.ctx)

    def tray_stop(self):
        if self.hosting is None:
            return
        self.restore_window()
        title = self.ctx.view.world_title() or "this world"
        if confirm(self, f"Stop {title}?",
                   "Connect saves your world first, then shuts the server down. Everyone playing gets disconnected.",
                   "Save and stop"):
            save_and_stop(self.ctx)

    # Notifications ---------------------------------------------------------------------------
    def in_front(self):
        return self.isVisible() and not self.isMinimized() and self.isActiveWindow()

    def deliver(self, note):
        """In-app toast while Connect is in front, otherwise a Windows notification from the tray icon."""
        if not hasattr(self, "toasts"):
            return
        if self.in_front():
            action = (note.action, note.run) if note.action and note.run else None
            self.toasts.show(note.title, note.body, note.tone, action, note.lifetime)
            return
        if note.kind == "saving" or not self.ui.notifications or not self.tray_available():
            return
        icons = {"error": QSystemTrayIcon.MessageIcon.Critical, "warning": QSystemTrayIcon.MessageIcon.Warning}
        self.tray_target = note
        self.tray.show()
        self.tray.showMessage(note.title, note.body or "Sharever Connect", icons.get(note.tone, self.app_icon), 6000)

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
        message = "Your world keeps running in the background, so your crew can keep playing. Open Connect again to save or stop it."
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
            self.diagnostics.record(Event.TRAY)
        elif activity != HostActivity.IDLE or (self.preparation and self.preparation.busy):
            event.ignore()
            self.request_exit()
        else:
            event.accept()
            self.finish_exit()

    def request_exit(self):
        if self.preparation and self.preparation.busy:
            self.restore_window()
            self.open_view(HOSTING, focus_nav=True)
            Dialog(self, "Server files are still downloading",
                   "Let the download finish, or cancel it on the Hosting page before quitting.",
                   confirm="OK", cancel=None).exec()
            return
        activity = self.activity()
        if activity != HostActivity.IDLE:
            self.restore_window()
            if activity == HostActivity.ACTIVE:
                detail = ("Your world is still running. Stop it first, or close the window and Connect keeps "
                          "running in the notification area.")
            else:
                detail = "Connect couldn’t confirm whether a world is running. Check Hosting before quitting."
                self.open_view(DIAGNOSTICS)
            Dialog(self, "Connect needs to stay open", detail, confirm="OK", cancel=None).exec()
            return
        self.finish_exit()

    # Updates ---------------------------------------------------------------------------------
    def update_blocked(self):
        """Why Connect can't close for an update right now, or ""."""
        if self.preparation and self.preparation.busy:
            return "Let the server files download finish first. Connect closes while it updates."
        transfers = self.ctx.transfers
        if transfers is not None and transfers.moving():
            return "Wait until the world copy has finished. Connect closes while it updates."
        if self.hosting is not None and self.hosting.busy:
            return "Wait until Connect has finished with your world. Connect closes while it updates."
        activity = self.activity()
        if activity == HostActivity.ACTIVE:
            return "Save and stop your world first. Connect closes while it updates."
        if activity != HostActivity.IDLE:
            return "Connect couldn’t confirm that no world is running. Check Hosting first."
        return ""

    def update_changed(self):
        updates = self.ctx.updates
        if updates.state == "available" and updates.version != self.update_told:
            self.update_told = updates.version
            if self.isVisible() and self.preferences.update_later != updates.version:
                QTimer.singleShot(0, self, lambda version=updates.version: self.offer_update_popup(version))
            else:
                self.ctx.toast(f"Sharever Connect {updates.version} is available",
                               "Update from Settings. Your link and settings stay as they are.", "info",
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
            from .views.news import whats_new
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
        if updates.file is None or not install_after_exit(updates.file):
            Dialog(self, "Couldn’t start the update",
                   "Download it from sharever.app instead. Your link and settings stay as they are.",
                   confirm="OK", cancel=None).exec()
            return False
        self.finish_exit()
        return True

    def finish_exit(self):
        self.quitting = True
        self.tray.hide()
        self.diagnostics.record(Event.EXIT)
        QApplication.instance().quit()
