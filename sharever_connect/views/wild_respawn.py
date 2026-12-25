"""Respawn wild creatures (0.5.4): the world's own choice (its Settings tab) and the card on Live.

Not ARK's setting "Respawn wild creatures after", which says how fast single creatures come back. Everything shown
comes from the engine (evidence.respawn, wild_wipe.View) or from what this PC keeps (wild_wipe_host.Plan); nothing
here decides anything. Reading and writing the choice happens off the UI thread.
"""

import logging
import math
import time

import shiboken6
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ..background import read_later
from ..components import IconTile, OneLine, Toggle, button, card, divider, hinted, label, reveal, set_shown
from ..theme import Select
from .parts import PictureRow
from .settings_board import PICTURE
from .state import ago

log = logging.getLogger(__name__)

HOURS_TITLE = "Respawn all wild creatures"
HOURS_TEXT = ("Counts only while the world runs. Players are warned in the game 15, 5 and 1 minutes before. "
              "Tamed creatures stay.")
CHOICES = ((0, "Off"), (6, "Every 6 hours"), (12, "Every 12 hours"), (24, "Every 24 hours"))
NEXT_START_BOX = "Respawn wild creatures at the next start"   # beside a change to a world's creatures
STAY = "Wild creatures that are there now stay until they are respawned."
ONCE_TITLE = "Respawn them once after the next start"
ONCE_TEXT = "Once, about a minute after the world is up. Players are warned first. Tamed creatures stay."
ONCE_SENT = ("The last one may have happened already. Switch it on to do it once more after the next start.")
ONCE_SENT_SHORT = "The last one wasn’t confirmed.", "Not confirmed"
FRIENDS_PCS = "Friends’ PCs get a change with the world, after it has run on this PC again."
NOT_KEPT = "Couldn’t save this"
NOT_KEPT_TEXT = "Check that your drive is available and try again."

CARD_TITLE = "Wild creatures"
NO_PLAN = "Tamed ones stay"           # nothing planned: only what Respawn now leaves alone
WARNED = "Players get a warning in the game 15, 5 and 1 minutes before. Tamed creatures stay."
NEXT_START = "Next respawn after the next start"
REASONS = {
    "message": "Moved by 15 minutes: a warning didn’t reach the game.",
    "save": "Moved by 15 minutes: the save before it couldn’t be confirmed.",
    "copy": "Moved by 15 minutes: there was no backup copy of the save. Check free space.",
    "answer": "Moved by 15 minutes: the server didn’t take the command.",
    "disk": "Moved by 15 minutes: this PC’s drive couldn’t be written. Check free space.",
    "later": "Moved by 1 hour.",
    "skipped": "Skipped. The full time counts again from there.",
    "unsure": "The server didn’t confirm the last respawn. It counts as done.",
}
SKIP, LATER = "Skip this one", "1 hour later"
TICK_MS, SLOW_MS = 1000, 15_000
ANSWER_S = 60


def left_text(seconds):
    """"2 h 10 min", "9 min" or "less than a minute" until the respawn, rounded up."""
    minutes = math.ceil(max(0, seconds) / 60)
    if seconds < 60:
        return "less than a minute"
    hours, rest = divmod(minutes, 60)
    return " ".join(part for part in (f"{hours} h" if hours else "", f"{rest} min" if rest else "") if part)


def headline(view, now):
    """The card's one big line for a wild_wipe.View at ``now`` (monotonic)."""
    if view.phase == "off":
        return NEXT_START
    if view.phase == "saving":
        return "Saving the world, then the respawn"
    left = view.due_at - now
    if view.phase == "countdown":
        seconds = max(0, math.ceil(left))
        return f"Respawn in {seconds // 60}:{seconds % 60:02d}"
    return f"Next respawn in {left_text(left)}" if left > 0 else "Next respawn any moment now"


def detail(view):
    """The one line under it: why it moved, else what players get to know."""
    if view.phase == "off":
        return ONCE_TEXT
    parts = [REASONS.get(view.reason, "")]
    if not parts[0] and view.wiped_at is not None and view.phase == "counting":
        parts[0] = f"Last respawn: {ago(view.wiped_at).lower()}."
    if view.once_next:
        parts.append("One more after the next start.")
    return " ".join(part for part in parts if part) or WARNED


class Choice(Select):
    def wheelEvent(self, event):   # noqa: N802 - the wheel scrolls the page, never the choice
        event.ignore()


def share_gone(view, now):
    """How much of the wait for the next respawn is over (0 to 1), or None when there is none to show."""
    if view is None or view.phase == "off" or not view.hours:
        return None
    if view.phase == "saving":
        return 1.0
    return 1 - max(0.0, min(1.0, (view.due_at - now) / (view.hours * 3600)))


class RespawnCard(QWidget):
    """Live: when the wild creatures respawn next, with Respawn now, 1 hour later and Skip this one. Hidden while
    nothing is planned and nobody may do it now (``offer``). Its clock runs only while it is on screen: each second in
    a countdown, else every 15 seconds."""

    def __init__(self, ctx, clock=time.monotonic):
        super().__init__()
        from .parts import Dial
        from .mods_doctor import FlowLayout
        self.ctx, self.clock = ctx, clock
        self.view = None
        self.offered = False           # the world's creator gets Respawn now (server_commands)
        self.pressed = None            # the view a button was pressed for: both wait until the engine has answered
        self.pressed_at = 0.0
        frame, body = card(spacing=14, margins=(20, 18, 20, 18))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(14)
        self.dial = Dial("Paw")
        top.addWidget(self.dial, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(hinted(CARD_TITLE, WARNED, "row-heading"))
        self.line = OneLine("", "small")
        # Takes the room there is and asks for none: a second less never lays the page out again.
        self.line.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        words.addWidget(self.line)
        top.addLayout(words, 1)
        body.addLayout(top)
        self.note = label("", "small", wrap=True)   # why it moved, or when the last one was
        body.addWidget(self.note)
        body.addStretch(1)
        self.actions = FlowLayout(8)
        self.skip = button(SKIP, lambda checked=False: self.press("skip"), "ghost")
        self.later = button(LATER, lambda checked=False: self.press("later"), "ghost")
        self.actions.addWidget(self.later)
        self.actions.addWidget(self.skip)
        body.addLayout(self.actions)
        self.below = body              # what came of Respawn now is said under the buttons
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.hide()

    def take(self, now, said):
        """Respawn now and the words about it (server_commands): first in the row, and under it."""
        self.actions.addWidget(now)
        self.actions.items.insert(0, self.actions.items.pop())
        self.actions.invalidate()
        self.below.addWidget(said)

    def offer(self, on):
        """Whether Respawn now is there for the player here."""
        self.offered = on

    def refresh(self, evidence):
        view = getattr(evidence, "respawn", None)
        if view is not None and not isinstance(getattr(view, "phase", None), str):
            view = None
        if self.pressed is not None and (view != self.pressed or self.clock() - self.pressed_at > ANSWER_S):
            self.pressed = None        # pressing again for the same one is harmless: the engine takes it once
        self.view = view
        if view is not None or self.offered:
            self.tick()
            set_shown(self.skip, view is not None)
            set_shown(self.later, view is not None and view.phase != "off")
            for control in (self.skip, self.later):
                control.setEnabled(self.pressed is None)
        reveal(self, view is not None or self.offered)
        self.sync()

    def tick(self):
        view = self.view
        line, note = (NO_PLAN, "") if view is None else (headline(view, self.clock()), detail(view))
        note = "" if note == WARNED else note   # that is behind the "?"
        self.dial.set_share(share_gone(view, self.clock()))
        if line != self.line.text():
            self.line.setText(line)
        if note != self.note.text():
            self.note.setText(note)
        set_shown(self.note, bool(note))

    def sync(self):
        if self.view is None or self.view.phase == "off" or not self.isVisible():
            self.timer.stop()
            return
        every = TICK_MS if self.view.phase == "countdown" else SLOW_MS
        if not self.timer.isActive() or self.timer.interval() != every:
            self.timer.start(every)

    def showEvent(self, event):
        super().showEvent(event)
        self.tick()
        self.sync()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def press(self, what):
        view, hosting = self.view, self.ctx.hosting
        if view is None or self.pressed is not None or hosting is None:
            return
        if view.phase == "off":        # it only waits for the next start: skipping is switching it off
            world = hosting.world_named(hosting.evidence.world)
            if world is None:
                return
            read_later(self, "respawn once", lambda: hosting.choose_respawn(world, once=False), lambda plan: None,
                       lambda error: self.failed())
        else:
            hosting.ask_respawn(what, view)
        self.pressed, self.pressed_at = view, self.clock()
        self.skip.setEnabled(False)
        self.later.setEnabled(False)

    def failed(self):
        self.pressed = None
        self.skip.setEnabled(True)
        self.later.setEnabled(True)
        self.ctx.toast(NOT_KEPT, NOT_KEPT_TEXT, "warning")


class RespawnSettings(QWidget):
    """The two rows on a world's Settings tab, for its creator. Each change is kept at once."""

    def __init__(self, hosting, world, toast, margins=(20, 12, 20, 12)):
        super().__init__()
        self.hosting, self.world, self.toast = hosting, world, toast
        self.world_key = world.key
        self.setting = True            # the controls are being set from what is kept, not by the player
        self.keeping = set()           # changes being written: until then a read may still find the older choice
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.hours = Choice()
        for _hours, words in CHOICES:
            self.hours.addItem(words)
        self.hours.setAccessibleName(HOURS_TITLE)
        self.hours.setMinimumWidth(168)
        friends = "\n" + FRIENDS_PCS if getattr(world, "studio", False) else ""
        self.hours_row = PictureRow(IconTile("Paw", PICTURE), HOURS_TITLE, "", self.hours, why=HOURS_TEXT + friends,
                                    margins=margins)
        self.once = Toggle(ONCE_TITLE)
        self.once_row = PictureRow(IconTile("Refresh", PICTURE), ONCE_TITLE, "", self.once, why=ONCE_TEXT + friends,
                                   margins=margins)
        body.addWidget(self.hours_row)
        body.addWidget(divider())
        body.addWidget(self.once_row)
        self.hours.currentIndexChanged.connect(self.choose_hours)
        self.once.toggled.connect(self.choose_once)
        self.setEnabled(False)         # until what is kept is known
        self.load()

    def load(self):
        read_later(self, "respawn plan", lambda: self.hosting.respawn_plan(self.world), self.show_plan)

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        self.load()                    # a respawn may have happened, or been skipped on Live

    def show_plan(self, plan):
        if self.keeping:
            return                     # its own read follows
        self.setting = True
        try:
            hours = [value for value, _words in CHOICES]
            self.hours.setCurrentIndex(hours.index(plan.hours) if plan.hours in hours else 0)
            self.once.setChecked(plan.once == "waiting")
            self.once_row.say(*(ONCE_SENT, *ONCE_SENT_SHORT) if plan.once == "sent" else ("",))
            self.setEnabled(True)
        finally:
            self.setting = False

    def choose_hours(self, index):
        if not self.setting and index >= 0:
            self.keep("respawn hours", hours=CHOICES[index][0])

    def choose_once(self, on):
        if not self.setting:
            self.keep("respawn once", once=bool(on))

    def keep(self, name, **choice):
        # One name per setting and world: two quick changes of the same one are written in order, and never
        # swallow the other's. The app is the owner, not these rows: a last "Off" is kept even when they are gone.
        # The name can reach the log, so it holds no world name.
        def when_here(then):
            def run(value):
                if shiboken6.isValid(self):
                    self.keeping.discard(name)
                    then(value)
            return run

        self.keeping.add(name)
        read_later(QCoreApplication.instance(), f"{name} {hash(self.world_key):x}",
                   lambda: self.hosting.choose_respawn(self.world, **choice),
                   when_here(lambda plan: self.load()), when_here(self.failed))

    def failed(self, _error):
        self.toast(NOT_KEPT, NOT_KEPT_TEXT, "warning")
        self.load()                    # back to what is really kept


class RespawnPlace(QWidget):
    """Where a world's Settings tab keeps the two rows, under what else belongs to the server. ``own()`` gives (hosting,
    world) when its creator can plan respawns on this PC, else (None, None): the rows come and go with it."""

    def __init__(self, own, toast):
        super().__init__()
        self.own, self.toast, self.rows = own, toast, None
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(0)
        self.column.addWidget(divider())
        self.renew()

    def renew(self):
        """The page was filled again: the same world's rows stay and read their plan again. Never raises."""
        try:
            self.fill(*self.own())
        except Exception:   # noqa: BLE001 - the tab's own settings show all the same
            log.exception("The respawn rows couldn’t be shown")

    def fill(self, hosting, world):
        rows = self.rows
        if rows is not None and world is not None and (rows.hosting, rows.world_key) == (hosting, world.key):
            return rows.load()
        self.rows = None
        if rows is not None:
            self.column.removeWidget(rows)
            rows.hide()
            rows.deleteLater()
        if world is not None:
            self.rows = RespawnSettings(hosting, world, self.toast)
            self.column.addWidget(self.rows)
        set_shown(self, self.rows is not None)
        return None


def place_for(page):
    """The rows' place on the Settings tab of a world's page."""
    return RespawnPlace(lambda: _own_world(page), page.world_menu.toast)


def _own_world(page):
    """(hosting, the page's world) when the owner can plan its respawns on this PC, else (None, None)."""
    hosting, world, worlds = getattr(page.ctx, "hosting", None), page.local_world(), page.worlds_view()
    owner = world is not None and worlds is not None and worlds.owns(world) and \
        not getattr(page.card, "deleted_on_web", False)
    return (hosting, world) if owner and hasattr(hosting, "choose_respawn") else (None, None)


def once_at_next_start(page):
    """For the world's Creatures: ``respawn(on)`` marks the one-time respawn after the next start, and says so when
    it can't be kept. A repeating respawn stays as it is. None when this isn't the owner's world on this PC."""
    hosting, world = _own_world(page)
    return _once(hosting, world, page.world_menu.toast) if hosting is not None else None


def once_for(ctx, world_id, toast):
    """The same for a world of yours picked on another page (Use in a world), while this PC is its host: the choice
    is kept on this PC. Else None."""
    from .common import WORLDS
    hosting, views = getattr(ctx, "hosting", None), getattr(getattr(ctx, "window", None), "views", None)
    worlds = views[WORLDS] if views and len(views) > WORLDS else None
    if not hasattr(hosting, "choose_respawn") or not hasattr(worlds, "web_world"):
        return None
    summary = worlds.web.by_id().get(str(world_id or "").lower())
    if not summary or summary.get("role") != "owner" or summary.get("hostIsThisDevice") is not True:
        return None
    world = worlds.web_world(summary)
    return _once(hosting, world, toast) if world is not None else None


def _once(hosting, world, toast):
    def respawn(on):
        read_later(QCoreApplication.instance(), f"respawn once {hash(world.key):x}",
                   lambda: hosting.choose_respawn(world, once=on), lambda _plan: None,
                   lambda _error: toast(NOT_KEPT, NOT_KEPT_TEXT, "warning"))

    return respawn
