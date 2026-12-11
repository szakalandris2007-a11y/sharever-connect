"""Native Windows shell: sidebar navigation, pages, notification-area lifecycle."""

from dataclasses import replace
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QActionGroup, QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QMenu, QPushButton, QScrollArea, QStackedWidget, QSystemTrayIcon,
    QVBoxLayout, QWidget, QWidgetAction,
)

from . import SITE_ORIGIN
from .components import (
    ASSETS, COLORS, TOKENS, TONES, Backdrop, Dialog, Dot, ToastHost, button, confirm, dialog, divider, icon, label,
    mark_pixmap,
)
from .device_session import ConnectionState
from .local import Event, Preferences, StateError
from .platform import set_dark_caption
from .views.common import (
    DIAGNOSTICS, HELP, HOME, HOSTING, SETTINGS, SUPPORT, WORLDS, Context, save_and_stop, save_now,
)
from .views.diagnostics import DiagnosticsView
from .client_mods_qt import ClientModsModel
from .update_qt import UpdateModel
from .updates import install_after_exit
from .views.guide import SetupGuide, SetupProgress
from .views.help import HelpView
from .views.home import HomeView
from .views.hosting import HostingView as HostingPage
from .views.idle import AutoStop, IdleTracker
from .views.shutdown import ShutdownAdapter, ShutdownUi
from .views.network import FirewallPrompt, network_of, visit_name
from .views.notify import Notifier
from .views.settings import SettingsView
from .views.support import SupportView
from .views.state import CrewWorldsModel, DeviceModel, HandoffModel, HostingView, PreparationModel, TransferModel
from .views.ui_state import UiState
from .views.worlds import WorldsView

UPDATE_PROMISE = ("Nothing will be lost: your worlds, saves, this PC’s link to sharever.app and your settings "
                  "stay as they are. Connect closes, updates and opens again in about a minute.")

# (page, name) in the order the sidebar shows them. Hosting shows only while a world runs or the
# server files are on their way: the rest of the time it lives behind Worlds.
NAVIGATION = ((HOME, "Home"), (WORLDS, "Worlds"), (HOSTING, "Hosting"), (SETTINGS, "Settings"))
NAV_NAMES = dict(NAVIGATION)
MORE_PAGES = (HELP, DIAGNOSTICS, SUPPORT)   # behind "Help & more" at the bottom of the sidebar
OFFLINE_TEXT = ("Friends see you as offline. While you’re offline, your PCs don’t host or take over worlds, "
                "and you can’t join friends’ worlds. A world that’s already running keeps running, but friends can’t "
                "find it.")
ONLINE_TEXT = "Friends can see that you’re online and what you’re playing, and you can join each other’s worlds."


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
        # Mods for friends' worlds: Steam's download tool lives in Connect's "mods" folder.
        if social is not None and folder:
            server_root = (lambda: prep.jobs.root if prep.ready else None) if prep is not None else None
            self.ctx.client_mods = ClientModsModel(social, Path(folder).parent.parent / "mods", parent=self,
                                                   server_root=server_root)
            if prep is not None:   # server files just got ready: the hosts' mods can follow
                was_ready = [prep.ready]

                def files_changed():
                    if prep.ready != was_ready[0]:
                        was_ready[0] = prep.ready
                        if self.ctx.client_mods.lists:
                            self.ctx.client_mods.check()

                prep.changed.connect(files_changed)
            QApplication.instance().aboutToQuit.connect(self.ctx.client_mods.close)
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

        root = Backdrop()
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
        # Indexed by page number: Home 0, Worlds 1, Hosting 2, Settings 3, Diagnostics 4, Support 5, Help 6.
        self.ctx.open_help = self.open_help
        self.views = (HomeView(self.ctx), WorldsView(self.ctx), HostingPage(self.ctx), settings_view,
                      DiagnosticsView(self.ctx), SupportView(self.ctx), HelpView(self.ctx))
        for widget in self.views:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(widget)
            # setWidget turns on the page's own background fill: that hides the backdrop (a black page) and
            # leaves stale streaks while the page repaints. The page stays see-through to the backdrop.
            widget.setAutoFillBackground(False)
            scroll.viewport().setAutoFillBackground(False)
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
        if social is not None:
            social.changed.connect(lambda *_: self.update_account())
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
            control = button(name, lambda checked=False, i=index: self.open_view(i), "nav")
            control.setCheckable(True)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setIconSize(QSize(18, 18))
            control.setAccessibleName(name)
            control.setToolTip(f"{name} · Ctrl+{position}")
            self.nav[index] = control
            side.addWidget(control)
            shortcut = QShortcut(QKeySequence(f"Ctrl+{position}"), self)
            shortcut.activated.connect(lambda i=index: self.open_view(i, focus_nav=True))
            self.shortcuts.append(shortcut)
        # Ctrl+K: search Connect and the help pages from anywhere.
        find = QShortcut(QKeySequence("Ctrl+K"), self)
        find.activated.connect(self.open_search)
        self.shortcuts.append(find)
        side.addStretch()
        self.more_button = button("Help && more", None, "nav")
        self.more_button.setCheckable(True)
        self.more_button.setIcon(icon("Help", "secondary", 18))
        self.more_button.setIconSize(QSize(18, 18))
        self.more_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more_button.setAccessibleName("Help and more")
        self.more_button.setToolTip("Help, Diagnostics, Support and the Sharever website")
        self.more_menu = QMenu(self.more_button)
        self.more_menu.addAction(icon("Help", "secondary", 16), "Help", lambda: self.open_view(HELP)).setShortcut(
            QKeySequence("Ctrl+K"))
        self.more_menu.addAction(icon("Diagnostics", "secondary", 16), "Diagnostics",
                                 lambda: self.open_view(DIAGNOSTICS))
        self.more_menu.addAction(icon("Diagnostics", "secondary", 16), "Report a problem", self.report_problem)
        self.more_menu.addAction(icon("Heart", "secondary", 16), "Support Sharever", lambda: self.open_view(SUPPORT))
        self.more_menu.addSeparator()
        self.more_menu.addAction(icon("External", "secondary", 16), "Open sharever.app", lambda: self.open_web(""))
        self.more_button.clicked.connect(self.show_more_menu)
        side.addWidget(self.more_button)
        side.addSpacing(8)
        side.addWidget(divider())
        side.addSpacing(8)

        self.account = QPushButton()
        self.account.setObjectName("account")
        self.account.setCursor(Qt.CursorShape.PointingHandCursor)
        self.account.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        chip = QHBoxLayout(self.account)
        chip.setContentsMargins(10, 6, 8, 6)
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
        self.account_chevron = QLabel()
        self.account_chevron.setPixmap(icon("Expand", "secondary", 14).pixmap(14, 14))
        chip.addWidget(self.account_chevron)
        for child in (self.account_dot, self.account_title, self.account_detail, self.account_chevron):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.account_menu = QMenu(self.account)
        self.account_menu.setObjectName("presence")
        explain = QWidgetAction(self.account_menu)
        self.presence_text = label(ONLINE_TEXT, "small", wrap=True)
        self.presence_text.setFixedWidth(250)
        self.presence_text.setContentsMargins(12, 8, 12, 6)
        explain.setDefaultWidget(self.presence_text)
        modes = QActionGroup(self.account_menu)
        self.online_action = self.account_menu.addAction("Online")
        self.offline_action = self.account_menu.addAction("Appear offline")
        for action in (self.online_action, self.offline_action):
            action.setCheckable(True)
            modes.addAction(action)
        self.account_menu.addSeparator()
        self.account_menu.addAction(explain)
        self.online_action.triggered.connect(lambda: self.change_appear_offline(False))
        self.offline_action.triggered.connect(lambda: self.change_appear_offline(True))
        self.account.clicked.connect(self.show_account_menu)
        self.offline_busy = False
        side.addWidget(self.account)
        self.fit_account()
        return sidebar

    def fit_account(self):
        """A button sizes itself for one line of text and ignores the layout inside it: give the chip room for
        both lines, or the name and the status draw on top of each other."""
        margins = self.account.layout().contentsMargins()
        lines = self.account_title.sizeHint().height() + max(self.account_detail.sizeHint().height(),
                                                             self.account_detail.fontMetrics().height())
        self.account.setMinimumHeight(lines + margins.top() + margins.bottom())

    def update_account(self):
        device = self.ctx.device
        if device is None:
            self.account.hide()
            return
        headline, detail, tone = device.summary()
        connected = device.connection.state is ConnectionState.CONNECTED or (
            getattr(device, "settling", lambda: False)() and getattr(device, "was_connected", False))
        self.account_title.setText((device.account_name or device.device_name) if connected else "This PC")
        hidden = self.presence_usable() and getattr(self.ctx.social.session, "appear_offline", None) is True
        self.account_dot.set_tone("neutral" if hidden else tone)
        self.account_detail.setText("Appearing offline" if hidden else headline)
        self.fit_account()
        self.account.setToolTip(detail + ("\n\nOnline or offline: click to choose." if self.presence_usable() else ""))
        self.account.setAccessibleName(f"Sharever account: {'Appearing offline' if hidden else headline}. {detail}")
        self.update_offline()

    def presence_usable(self):
        """Online / Appear offline: once sharever.app takes it from Connect (contract 2.6)."""
        social = self.ctx.social
        return bool(social is not None and social.available and getattr(social, "requests", False))

    def appearing_offline(self):
        return self.presence_usable() and getattr(self.ctx.social.session, "appear_offline", None) is True

    def update_offline(self):
        usable = self.presence_usable()
        self.account_chevron.setVisible(usable and not getattr(self, "compact", False))
        self.account.setEnabled(usable or self.ctx.device is not None)
        hidden = self.appearing_offline()
        self.online_action.setChecked(not hidden)
        self.offline_action.setChecked(hidden)
        self.online_action.setEnabled(usable and not self.offline_busy)
        self.offline_action.setEnabled(usable and not self.offline_busy)
        self.presence_text.setText(OFFLINE_TEXT if hidden else ONLINE_TEXT)

    def show_account_menu(self):
        if not self.presence_usable():
            self.open_view(HOME)
            return
        self.update_offline()
        self.account_menu.popup(self.account.mapToGlobal(self.account.rect().topLeft())
                                - QPoint(0, self.account_menu.sizeHint().height() + 4))

    def report_problem(self):
        from .views.welcome import ReportDialog
        diagnostics = self.views[DIAGNOSTICS] if hasattr(self, "views") else None
        ReportDialog(self, getattr(diagnostics, "save_diagnostics", None)).exec()

    def show_more_menu(self):
        self.more_menu.popup(self.more_button.mapToGlobal(self.more_button.rect().topLeft())
                             - QPoint(0, self.more_menu.sizeHint().height() + 4))
        self.more_button.setChecked(self.stack.currentIndex() in MORE_PAGES)

    def change_appear_offline(self, value):
        social = self.ctx.social
        if not self.presence_usable() or self.offline_busy or value == self.appearing_offline():
            self.update_offline()
            return

        def done(result, error):
            self.offline_busy = False
            if error:
                self.toasts.show("Couldn’t change how friends see you", error, "error")
            elif type(result) is bool:
                social.session.appear_offline = result
                self.toasts.show("You appear offline" if result else "You’re online",
                                 OFFLINE_TEXT if result else ONLINE_TEXT, "info")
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
        hosting_nav = self.nav[HOSTING]
        short = NAV_WORDS.get(word, word)   # the sidebar is narrow: "Hosting · Attention", not a cut-off line
        text = "Hosting" if self.compact else (f"Hosting  ·  {short}" if live and word != "Hosting" else
                                               ("Hosting  ·  Live" if word == "Hosting" else "Hosting"))
        hosting_nav.setText("" if self.compact else text)
        prep = self.ctx.preparation
        busy = prep is not None and (prep.busy or not prep.ready)
        hosting_nav.setVisible(live or busy or self.stack.currentIndex() == HOSTING)
        hosting_nav.setToolTip(f"Hosting · {word} · Ctrl+{nav_position(HOSTING)}")
        self.update_tray(word, tone, live)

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
        self.more_button.setChecked(index in MORE_PAGES)
        self.more_button.setIcon(icon("Help", "text" if index in MORE_PAGES else "secondary", 18))
        if hasattr(self, "views"):
            self.update_live()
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
        for control, name in zip([self.nav[page] for page, _ in NAVIGATION] + [self.more_button],
                                 [name for _, name in NAVIGATION] + ["Help && more"]):
            control.setText("" if compact else name)
            control.setProperty("compact", compact)
            control.style().unpolish(control)
            control.style().polish(control)
        self.account_title.setVisible(not compact)
        self.account_detail.setVisible(not compact)
        self.update_offline()
        self.update_live()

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
                   "Connect saves your world first, then shuts the server down. Everyone playing will be disconnected.",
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
        message = ("Your world keeps running in the background, so your friends can keep playing. Open Connect "
                   "again to save or stop it.")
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
                   "Let the download finish, or choose Cancel next to it on the Hosting page that’s open now.",
                   confirm="OK", cancel=None).exec()
            return
        activity = self.activity()
        if activity != HostActivity.IDLE:
            self.restore_window()
            if activity == HostActivity.ACTIVE:
                detail = ("Your world is still running. Stop it first, or just close the window: Connect keeps "
                          "running in the notification area.")
            else:
                detail = "Connect couldn’t confirm whether a world is running. Check Home before quitting."
                self.open_view(DIAGNOSTICS)
            Dialog(self, "Connect needs to stay open", detail, confirm="OK", cancel=None).exec()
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
                if Dialog(self, "Your crew doesn’t have the last save yet",
                          "Keep Connect open for a minute so it can send it. If you quit now, your crew can’t "
                          "continue the world until this PC runs Connect again.",
                          confirm="Keep Connect open", cancel="Quit anyway").exec():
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
            return "Let the server files finish downloading first. Connect closes while it updates."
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
                               "Install it from Settings. Your worlds, link and settings stay as they are. It takes "
                               "about a minute.", "info",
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
        if (updates.file is None or updates.update is None
                or not install_after_exit(updates.file, updates.update.sha256)):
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
