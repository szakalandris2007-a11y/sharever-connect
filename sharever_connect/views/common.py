"""Shared view context and building blocks used by several screens."""

from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..components import Activity, Dot, Emblem, IconTile, MapArt, OneLine, Pill, button, card, label, set_tip
from ..components import plain_tip
from .. import link_path
from ..device_session import ConnectionState
from .state import map_name

# One setting, on two pages (Settings → Network and Friends → Crews): the same words and the same way round
# (24 Dec; Settings asked the opposite). sharever.app keeps it as hostOptOut.
HOST_TITLE = "Let my PCs host crew worlds"
HOST_LINE = "On by default. When off, your PCs never host a crew’s world. You can still play in them."


def on_world_page(ctx):
    """Whether a world's own page is in front: it shows its start itself, so nothing is said over it."""
    stack = getattr(getattr(ctx, "window", None), "stack", None)
    return stack is not None and stack.currentIndex() == HOSTING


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
    shutdown: Any = None        # shutdown.ShutdownAdapter or None
    social: Any = None          # social_qt.SocialModel or None
    friends: Any = None         # friends_feed.FriendsFeed or None (the Friends page and its sidebar count)
    live: Any = None            # live.Live or None: sharever.app's "something changed", and refresh_all()
    updates: Any = None         # update_qt.UpdateModel or None
    crew: Any = None            # crew_hosting.CrewHosting or None (Start here on crew copies)
    account: Any = None         # account_settings.AccountSettings or None (Settings > Account and PCs)
    client_mods: Any = None     # client_mods_qt.ClientModsModel or None (mods for friends' worlds)
    reports: Any = None         # reports.Reports, only with the hidden SHAREVER_REPORTS switch (build13 step 6)
    toast: Callable = lambda *args, **kwargs: None  # in-app toast: (title, body="", tone="info", action=None)
    open_help: Callable = lambda query="", problem_code=None: None  # Help page, search prefilled


HOME, WORLDS, HOSTING, SETTINGS, DIAGNOSTICS = range(5)
SUPPORT = 5  # a sidebar item
HELP = 6     # a sidebar item
FRIENDS = 7  # a sidebar item (round 3, step one)
NEW_WORLD = 8  # New world, under Worlds (Worlds step 2)
GAMES = 9      # a sidebar item (build13 plan): the games Sharever runs, ARK on one big card
MODS = 10      # a sidebar item (0.5.0): Workshop mods, lists, codes and following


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


TILE_TAGS = {"success": "Ready", "warning": "Check", "danger": "Problem", "neutral": "Not ready"}


class StatusTile(QWidget):
    """A plain row of the "This PC" panel (build9 feedback: no cards inside the popup): a 36 px icon tile, the
    title (600) with a muted line under it, and a small status tag on the right. Padding 10 / 12, no border."""

    def __init__(self, caption, glyph="pc"):
        super().__init__()
        self.setObjectName("statusRow")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(12)
        row.addWidget(IconTile(glyph), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.title = label(caption, "row-title")
        self.title.setObjectName("statusRowTitle")
        self.headline = OneLine("", "small")
        self.detail = label("", "small", wrap=True)   # kept for the tooltip and screen readers
        self.detail.hide()
        words.addWidget(self.title)
        words.addWidget(self.headline)
        self.activity = Activity(f"{caption} in progress")
        self.activity.hide()
        words.addWidget(self.activity)
        row.addLayout(words, 1)
        self.dot = Dot("neutral", 7)   # the tone, read by the status pill; the tag shows it
        self.dot.hide()
        self.tag = Pill("Not ready", "neutral")
        row.addWidget(self.tag, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.caption = caption

    def set(self, headline, detail, tone, moving=False):
        if getattr(self, "_shown", None) == (headline, detail, tone, moving):
            return   # nothing new: no restyle, no events (pages refresh while things move)
        self._shown = (headline, detail, tone, moving)
        self.activity.setVisible(moving)
        self.headline.setText(headline)
        self.detail.setText(detail)
        self.dot.set_tone(tone)
        self.tag.set("Working" if moving else TILE_TAGS.get(tone, "Not ready"), tone)
        set_tip(self, plain_tip(detail or headline))
        self.setAccessibleName(f"{self.caption}: {headline}. {detail}")


class LinkCard(QWidget):
    """Device pairing: shows the code and the few actions that make sense in each state."""

    def sign_in(self, session):
        """Sign in: the sign-in screens where the window has them, else the old pairing code."""
        signin = getattr(getattr(self.ctx, "window", None), "request_signin", None)
        if not (callable(signin) and signin()):
            session.begin_pairing()

    def __init__(self, ctx, compact=False):
        super().__init__()
        self.ctx = ctx
        frame, layout = card(kind="card" if compact else "hero", spacing=10,
                             margins=(20, 18, 20, 18) if compact else (24, 22, 24, 22))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        self.title = label("Sign in to Sharever", "row-title" if compact else "section")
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
        self.link = button("Sign in", lambda: self.sign_in(session), "primary", "Link")
        self.web = button("Open sharever.app", lambda: ctx.open_web(link_path(ctx.device.connection.code)), "secondary",
                         "External")
        self.web.setToolTip("Approve this PC in your browser")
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
                           ("Approve this PC on Sharever" if connection.code else "Sign in to Sharever"))
        name = self.ctx.device.account_name if connected else None
        self.detail.setText(connection.detail if not connected else
                            (f"Signed in as {name}. This PC shows as {self.ctx.device.device_name}." if name else
                             f"Linked as {self.ctx.device.device_name}."))
        self.code.setText(connection.code or "")
        self.code.setVisible(bool(connection.code))
        self.copy.setVisible(bool(connection.code))
        self.copy.setText("Copy code")
        self.link.setText("Sign in again" if state is ConnectionState.RECONNECT else "Sign in")
        self.link.setVisible(state in (ConnectionState.NOT_CONNECTED, ConnectionState.RECONNECT))
        self.cancel.setVisible(state is ConnectionState.WAITING)
        # Only to approve a pairing code there (the sign-in plan). Your PCs come into Connect (roadmap), so no
        # "Your PCs on sharever.app" link out meanwhile (build12, the owner).
        self.web.setText("Open sharever.app")
        self.web.setVisible(bool(connection.code))


def map_badge(key, size=40, world=None):
    """A world's picture beside its name: the emblem chosen for ``world`` on this PC, the rex until one is
    chosen (round 2, step 9)."""
    badge = Emblem(map_name(key) if key else "", radius=max(8, round(size * 16 / 84)))
    badge.setFixedSize(size, size)
    if world is not None:
        badge.show_world(world)
    return badge
