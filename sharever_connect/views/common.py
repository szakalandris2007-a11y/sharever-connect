"""Shared view context and building blocks used by several screens."""

from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..components import Activity, Dot, button, card, label
from ..device_session import ConnectionState
from .state import map_name, map_tag


@dataclass
class Context:
    window: Any
    device: Any = None          # DeviceModel or None
    preparation: Any = None     # PreparationModel or None
    hosting: Any = None         # HostingJobs or None
    view: Any = None            # HostingView or None
    diagnostics: Any = None
    open_view: Callable = lambda index: None
    open_web: Callable = lambda path: None
    ui: Any = None              # UiState (notification switches, setup progress)
    notifier: Any = None        # Notifier or None
    firewall: Any = None        # network.FirewallPrompt or None
    crew_worlds: Any = None     # state.CrewWorldsModel or None
    handoff: Any = None         # state.HandoffModel or None
    transfers: Any = None       # state.TransferModel or None
    feed: Any = None            # feed.FeedModel or None
    shutdown: Any = None        # shutdown.ShutdownAdapter or None
    social: Any = None          # social_qt.SocialModel or None
    updates: Any = None         # update_qt.UpdateModel or None
    crew: Any = None            # crew_hosting.CrewHosting or None (Start here on crew copies)
    toast: Callable = lambda *args, **kwargs: None  # in-app toast: (title, body="", tone="info", action=None)
    open_help: Callable = lambda query="", problem_code=None: None  # Help page, search prefilled


HOME, WORLDS, HOSTING, SETTINGS, DIAGNOSTICS = range(5)
SUPPORT = 5  # quiet sidebar entry, outside the main navigation
GAMES, NEWS = 6, 7  # added after Support so the earlier page numbers never change
HELP = 8  # quiet sidebar entry next to Support
FRIENDS = 9


def save_now(ctx):
    """Save now from any button: the job, plus "Saving…" and "World saved" feedback."""
    if ctx.hosting is not None and ctx.hosting.save() and ctx.notifier is not None:
        ctx.notifier.save_requested()


def save_and_stop(ctx):
    """The one Save and stop path. The stop that follows is expected, so it is never reported as a crash."""
    if ctx.hosting is None:
        return False
    if ctx.notifier is not None:
        ctx.notifier.expect_stop()
    return ctx.hosting.save(stop=True)


class StatusTile(QWidget):
    """Small card: dot + caption, headline, one line of detail."""

    def __init__(self, caption):
        super().__init__()
        frame, layout = card(spacing=4, margins=(18, 15, 18, 15))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.dot = Dot("neutral", 7)
        top.addWidget(self.dot)
        top.addWidget(label(caption, "caption"))
        top.addStretch()
        layout.addLayout(top)
        layout.addSpacing(4)
        self.headline = label("", "row-title", wrap=True)
        self.detail = label("", "small", wrap=True)
        layout.addWidget(self.headline)
        layout.addWidget(self.detail)
        self.activity = Activity(f"{caption} in progress")
        self.activity.hide()
        layout.addWidget(self.activity)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.caption = caption

    def set(self, headline, detail, tone, moving=False):
        self.activity.setVisible(moving)
        self.headline.setText(headline)
        self.detail.setText(detail)
        self.dot.set_tone(tone)
        self.setAccessibleName(f"{self.caption}: {headline}. {detail}")


class LinkCard(QWidget):
    """Device pairing: shows the code and the few actions that make sense in each state."""

    def __init__(self, ctx, compact=False):
        super().__init__()
        self.ctx = ctx
        frame, layout = card(kind="card" if compact else "hero", spacing=10,
                             margins=(20, 18, 20, 18) if compact else (24, 22, 24, 22))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        self.title = label("Link this PC to Sharever", "row-title" if compact else "section")
        self.detail = label("", "muted", wrap=True)
        layout.addWidget(self.title)
        layout.addWidget(self.detail)
        self.code = label("", "code")
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                          | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.code.setAccessibleName("Pairing code")
        layout.addWidget(self.code)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        session = ctx.device.session
        self.link = button("Link this PC", session.begin_pairing, "primary", "Link")
        self.web = button("Open sharever.app", lambda: ctx.open_web("/app/devices"), "secondary", "External")
        self.web.setToolTip("Approve or remove this PC in your browser")
        self.copy = button("Copy code", self.copy_code, "secondary", "Copy")
        self.cancel = button("Cancel", session.cancel_pairing, "ghost")
        for control in (self.link, self.web, self.copy, self.cancel):
            actions.addWidget(control)
        actions.addStretch()
        layout.addLayout(actions)
        ctx.device.changed.connect(self.refresh)
        self.refresh(ctx.device.connection)

    def copy_code(self):
        QApplication.clipboard().setText(self.ctx.device.connection.code or "")
        self.copy.setText("Copied")

    def refresh(self, connection):
        state = connection.state
        connected = state is ConnectionState.CONNECTED
        self.title.setText("Sharever account" if connected else
                           ("Approve this PC on Sharever" if connection.code else "Link this PC to Sharever"))
        name = self.ctx.device.account_name if connected else None
        self.detail.setText(connection.detail if not connected else
                            (f"Signed in as {name}. This PC is linked as {self.ctx.device.device_name}." if name else
                             f"Linked as {self.ctx.device.device_name}. Worlds you start on the website can run here."))
        self.code.setText(connection.code or "")
        self.code.setVisible(bool(connection.code))
        self.copy.setVisible(bool(connection.code))
        self.copy.setText("Copy code")
        self.link.setText("Link again" if state is ConnectionState.RECONNECT else "Link this PC")
        self.link.setVisible(state in (ConnectionState.NOT_CONNECTED, ConnectionState.RECONNECT))
        self.cancel.setVisible(state is ConnectionState.WAITING)
        self.web.setText("Manage devices" if connected else "Open sharever.app")
        self.web.setVisible(bool(connection.code) or state in (
            ConnectionState.CONNECTED, ConnectionState.LOST, ConnectionState.RECONNECT))


def map_badge(key, size=40):
    badge = label(map_tag(key), "tag")
    badge.setFixedSize(size, size)
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    badge.setToolTip(map_name(key))
    return badge
