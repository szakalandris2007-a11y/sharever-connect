"""Worlds: every world kept on this PC, with one clear action each."""

import logging
import time
import uuid
from html import escape
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QGridLayout, QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
    QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from ..ark_worlds import World
from ..save_mods import ModSet
from ..theme import TabStrip, styled_menu
from ..popover import PopMenu
from ..components import plain_tip, tip_words
from ..components import (OneLine, Collapsible, Dialog, Emblem, FoldCard, HoverFill, IconTile, Pill, SettingRow, button, card,
                          confirm, divider, hinted, icon, label, link_line, repolish, reveal, row, Skeleton)
from ..pages import header, page
from .common import HOSTING, map_badge
from .mods import ModsLine, ServerLine
from .network import CrewWorldsCard
from .state import JOIN_TIP, ago, map_name, size_text
from ..crew_hosting import NO_CREW_COPY, NO_CREW_COPY_TIP, saved_text
from ..words import pc_words
from .start_steps import (KIND_STEPS, STOP_STARTING, StartBlocked, StartSteps, StepHistory, can_stop_start,
                          current_step, named_reason)
from .ready_host import STEPS as READY_STEPS, TOTAL_TEXT as READY_TOTAL, ReadyToHost
from .web_worlds import (FOCUS_GAP, STARTING, STATUS_TONES, WebWorlds, host_blocked_reason, joinable,
                         last_start_failure_text, pill_text, role_text, start_lock, starts_here, step_line,
                         status_text)
from ..world_state import STARTING_HERE
from ..world_access import DEFAULT_LOCAL_PLAYERS, MAX_PLAYERS, PASSWORD_RULE, Access, valid_password

# Why a backup was kept, as a short word on its row (Go back to an earlier save).
REASONS = {
    "manual": "Manual save",
    "automatic": "Timed save",
    "autosave": "ARK autosave",
    "pre-stop": "Before stop",
    "pre-restore": "Before restore",
    "pre-delete": "Before delete",
    "handoff": "From another PC",
    "pre-import": "Before import",
    "fork": "After a takeover (this PC only)",
    "go-back": "Restored save",
}

DELETE_TEXT = "A backup is kept first: bring it back from Recently deleted."   # 21 Dec: one line, two rows
DELETE_WEB_TEXT = ("This world was created on sharever.app. Deleting it here removes only this PC’s copy. The "
                   "world stays on sharever.app. If it’s started on this PC again, it starts without these saves "
                   "unless "
                   "you bring them back first. To delete it for everyone, delete it on sharever.app as well.")


def backup_time(snapshot):
    """Epoch seconds from a snapshot's UTC "created_at", or None."""
    try:
        return datetime.fromisoformat(snapshot.created_at.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None




# The Worlds filter (0.4.8 feedback): which worlds a row belongs to, from sharever.app's own fields.
GROUPS = (("all", "All"), ("yours", "Mine"), ("crew", "Shared with me"), ("friends", "Friends’ worlds"))
# What an empty tab says (one sentence, Mossort's page rules); Friends' worlds shows its own card instead.
GROUP_EMPTY = {"yours": "No worlds of yours yet. Make one with New world.",
               "crew": "Nothing shared with you yet. When someone shares a world with you, it shows up here.",
               "friends": "No friends’ worlds yet. When a friend shares a world with you, it shows up here."}


def world_group(summary):
    """"yours" (you own it, or it lives only on this PC), "crew" (a crew world of someone else) or "friends"
    (a friend invited you or shares it)."""
    if not isinstance(summary, dict) or summary.get("role") == "owner":
        return "yours"
    if summary.get("privacy") == "crew" or summary.get("crewId") or summary.get("crewName"):
        return "crew"
    return "friends"

def failure_resolved(failure, worlds):
    """True when a failed start's card has nothing left to say: the world is gone from sharever.app, or it
    runs now (on any PC). The card goes by itself then (0.4.8: it stayed after the world had moved on)."""
    wanted = str((failure.get("world") or {}).get("worldId") or failure.get("worldId") or "").lower()
    if not wanted:
        return False
    for world in worlds or ():
        if str(world.get("worldId") or "").lower() == wanted:
            return world.get("status") in ("running", "starting") and world is not failure.get("world")
    return bool(worlds)

LOADING_BACKUPS = "Loading backups…"


class BackupsDialog(Dialog):
    """Verified copies of one world's saves, newest first, each with Go back to this save. The copies are read off
    the UI thread ("Loading backups…" until they are there)."""

    def __init__(self, parent, ctx, world):
        super().__init__(parent, f"Backups of {world.title}",
                         "Copies of this world’s saves that Connect has checked and kept on this "
                         "PC.", confirm="Close", cancel=None)
        self.ctx = ctx
        self.world = world
        self.setMinimumWidth(520)
        self.restores = []
        self.items = None   # None until read
        tools = QHBoxLayout()
        tools.setSpacing(10)
        self.total = label("", "small")
        tools.addWidget(self.total, 1)
        self.tidy = button("Clean up old backups", self.clean_up, "ghost")
        self.tidy.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tidy.setToolTip("Keeps the newest backup, the newest of each kind and the newest automatic ones; "
                             "removes the rest from this PC.")
        self.tidy.setVisible(False)
        tools.addWidget(self.tidy, 0)
        self.body.addLayout(tools)
        listing = QFrame()
        listing.setObjectName("card")
        self.rows = QVBoxLayout(listing)
        self.rows.setContentsMargins(14, 6, 14, 6)
        self.rows.setSpacing(0)
        self.loading = label(LOADING_BACKUPS, "small")
        self.loading.setContentsMargins(0, 9, 0, 9)
        self.rows.addWidget(self.loading)
        self.body.addWidget(listing)
        self.reason = label("", "small", wrap=True)
        self.reason.setVisible(False)
        self.body.addWidget(self.reason)
        self.load()

    def load(self):
        """Read the copies on a thread; show them when they are there."""
        hosting = self.ctx.hosting
        if hosting is None:
            self.show_items([])
            return
        from ..background import read_later
        key = self.world.key
        read_later(self, "backups", lambda: list(hosting.snapshots(key) or []), self.show_items,
                   lambda error: self.show_items([]))

    def show_items(self, items):
        self.items = list(items or [])
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.loading = None
        hosting = self.ctx.hosting
        reason = self.blocked_reason()
        share = self.share if world_owner(self.ctx, self.world) else None
        self.restores = backup_rows(self.rows, self.items[:30], reason, self.restore, share,
                                    running=backups_running(self.ctx, self.world),
                                    can_go_back=world_owner(self.ctx, self.world))
        if not self.items:
            self.rows.addWidget(label("No backups yet. Connect keeps one each time the world is saved.", "small",
                                      wrap=True))
        # 0.4.9: how much room they take, and a way to make it less.
        total = sum(item.size_bytes for item in self.items)
        self.total.setText(f"{len(self.items)} backup{'' if len(self.items) == 1 else 's'} · "
                           f"{size_text(total) or '0 MB'} on this PC" if self.items else "")
        self.tidy.setVisible(len(self.items) > 1)
        self.tidy.setEnabled(hosting is not None and not hosting.busy)
        shown = reason and self.items and not backups_running(self.ctx, self.world)
        self.reason.setText(reason if shown else "")
        self.reason.setVisible(bool(shown))
        if self.isVisible():
            self.fit()

    def clean_up(self):
        hosting = self.ctx.hosting
        if hosting is None or not confirm(
                self, "Clean up old backups?",
                f"Connect keeps the newest backup of {self.world.title}, the newest one of each kind and the newest "
                "automatic ones, and removes the other backups from this PC. The world itself doesn’t change.",
                "Clean up"):
            return
        if hosting.tidy_backups(self.world.key):
            self.accept()

    def restore(self, seq):
        restore_backup(self, self.ctx, self.world, seq, then=self.accept)

    def share(self, seq):
        share_held(self.ctx, self.world, seq, then=self.accept)

    def blocked_reason(self):
        return backup_blocked_reason(self.ctx)


HELD_TAG = "Looks damaged"
SHARE_HELD = "It’s fine, share it"
GO_BACK = "Go back to this save"
GO_BACK_TIP = "Put this save back. The current save is kept as a backup first."
STOP_TO_GO_BACK = "Stop the world to go back."
GO_BACK_LINE = "The current save is kept as a backup first."


def backup_title(item):
    """A backup row's first line: the local time and why it was kept ("14:05 · Timed save")."""
    from .damaged_save import copy_clock
    clock, _ = copy_clock(getattr(item, "created_at", None))
    return f"{clock or f'Backup #{item.seq}'} · {REASONS.get(item.reason, 'Backup')}"


def players_text(names):
    """"3 playing · Anna, Bjorn, Cid" for the players online when a copy was made, "Nobody playing" for none,
    "" when not noted."""
    if not isinstance(names, tuple):
        return ""
    if not names:
        return "Nobody playing"
    return f"{len(names)} playing · " + ", ".join(names)


def backups_running(ctx, world):
    """True when ``world`` runs: here (a world runs on this PC) or, for a web world, on another PC."""
    hosting = getattr(ctx, "hosting", None)
    if hosting is not None and hosting.active() is True:
        return True
    if getattr(world, "studio", False):
        from .common import WORLDS
        from .damaged_save import web_summary
        views = getattr(getattr(ctx, "window", None), "views", None)
        try:
            view = views[WORLDS] if views else None
        except (KeyError, IndexError, TypeError):
            view = None
        summary = web_summary(view, world.key) if view is not None else None
        return isinstance(summary, dict) and summary.get("status") in ("running", "starting", "live")
    return False


def backup_rows(rows, items, reason, restore, share=None, *, running=False, can_go_back=True):
    """One line per backup added to ``rows``: its local time and why it was kept, how long ago and its size, who
    was playing then, with Go back to this save; returns those buttons. ``restore(seq)`` asks first and keeps the
    current save as a backup before putting the copy back. ``running``: the world runs, so each row says
    STOP_TO_GO_BACK instead. ``can_go_back``: False for someone who doesn't own the web world (the list, no
    button). A held copy (it looks damaged, so it isn't shared) wears a "Looks damaged" tag instead of the button,
    and with ``share(seq)`` (the world's owner) an "It's fine, share it" button that clears the hold."""
    buttons = []
    for index, item in enumerate(items):
        if index:
            rows.addWidget(divider())
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(0, 9, 0, 9)
        layout.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(2)
        title = OneLine(backup_title(item), "row-title")
        title.setProperty("elides", True)
        words.addWidget(title)
        when = backup_time(item)
        words.addWidget(OneLine(f"{ago(when)} · {size_text(item.size_bytes)}" if when else size_text(item.size_bytes),
                                "small"))
        playing = players_text(getattr(item, "players", None))
        if playing:
            who = OneLine(playing, "small")   # the count first; elided, the whole list is its tooltip
            who.setObjectName("backupPlayers")
            who.setProperty("elides", True)
            who.setAccessibleName(playing)
            words.addWidget(who)
        layout.addLayout(words, 1)
        listing = None
        modset = getattr(item, "mods", None)
        if isinstance(modset, ModSet):   # 22 Dec: which mods the save was made with (older copies didn't note them)
            chip, listing = mods_chip(modset)
            layout.addWidget(chip, 0, Qt.AlignmentFlag.AlignVCenter)
        if getattr(item, "held", False) is True:
            tag = Pill(HELD_TAG, "warning")
            tag.setProperty("held", True)
            tag.setToolTip("This copy looks damaged next to the one before it, so it isn’t shared.")
            layout.addWidget(tag, 0, Qt.AlignmentFlag.AlignVCenter)
            if share is not None:
                fine = button(SHARE_HELD, lambda checked=False, seq=item.seq: share(seq), "ghost")
                fine.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                fine.setAccessibleName(f"Share backup {item.seq}")
                fine.setToolTip("Clear the warning. This copy is then shared like any other save.")
                layout.addWidget(fine)
        elif can_go_back and running:
            stop = label(STOP_TO_GO_BACK, "small")
            stop.setObjectName("stopToGoBack")
            layout.addWidget(stop, 0, Qt.AlignmentFlag.AlignVCenter)
        elif can_go_back:
            button_ = button(GO_BACK, lambda checked=False, seq=item.seq: restore(seq), "secondary")
            button_.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button_.setAccessibleName(f"Go back to backup {item.seq}")
            button_.setEnabled(not reason)
            button_.setToolTip(plain_tip(reason) if reason else GO_BACK_TIP)
            buttons.append(button_)
            layout.addWidget(button_, 0, Qt.AlignmentFlag.AlignVCenter)
        rows.addWidget(line)
        if listing is not None:
            rows.addWidget(listing)
    return buttons


def mods_chip(modset):
    """A save's "12 mods" chip and the list it opens (hidden until clicked): the mods in load order. With no
    mods the chip is only a word, and there's no list (None)."""
    from .. import save_mods
    text = save_mods.chip_text(modset)
    if not modset.mods:
        return chip_label(text), None
    chip = button(text, None, "chip")
    chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    chip.setCheckable(True)
    chip.setAccessibleName(f"{text} this save was made with")
    chip.setToolTip("Show the mods this save was made with")
    listing = QWidget()
    listing.setObjectName("saveMods")
    lines = QVBoxLayout(listing)
    lines.setContentsMargins(0, 0, 0, 10)
    lines.setSpacing(2)
    for index, mod in enumerate(modset.mods, 1):
        entry = QHBoxLayout()
        entry.setSpacing(8)
        entry.addWidget(label(f"{index}.", "small"))
        entry.addWidget(OneLine(save_mods.name_of(mod), "body"), 1)
        if not mod.enabled:
            entry.addWidget(label("Off", "small"))
        lines.addLayout(entry)
    listing.setVisible(False)
    chip.toggled.connect(listing.setVisible)
    return chip, listing


def chip_label(text):
    widget = label(text, "chip")
    widget.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return widget


def mods_difference(ctx, world, seq):
    """Lines on how the world's mods now differ from those backup ``seq`` was made with ([] when the same or
    unknown). Restoring never changes mods; these only inform."""
    from .. import save_mods
    try:
        chosen = next((item for item in ctx.hosting.snapshots(world.key) or () if item.seq == seq), None)
        saved = getattr(chosen, "mods", None)
        if not isinstance(saved, ModSet):
            return []
        return save_mods.difference_lines(saved, save_mods.installed(world, titles=False))
    except Exception:   # noqa: BLE001 - a note that can't be read is no note, never a blocked restore
        log.exception("A backup's mods couldn’t be compared")
        return []


def world_owner(ctx, world):
    """True when the player here owns ``world``: a world that lives only on this PC, or a web world whose
    sharever.app role is "owner"."""
    if not getattr(world, "studio", False):
        return True
    from .common import WORLDS
    from .damaged_save import web_summary
    views = getattr(getattr(ctx, "window", None), "views", None)
    try:
        view = views[WORLDS] if views else None
    except (KeyError, IndexError, TypeError):
        view = None
    summary = web_summary(view, world.key) if view is not None else None
    return isinstance(summary, dict) and summary.get("role") == "owner"


def share_held(ctx, world, seq, then=None):
    """"It's fine, share it": clear copy ``seq``'s hold (a step: its manifest is rewritten off the UI thread), so
    it is shared like any other save. True when the step began."""
    hosting = getattr(ctx, "hosting", None)
    if hosting is None or not hasattr(hosting, "set_held") or not hosting.set_held(world.key, seq, False):
        return False
    ctx.toast("Copy shared", "It’s shared like any other save now.", "info")
    if then is not None:
        then()
    return True


def backup_blocked_reason(ctx):
    """Why a backup can't be restored right now, or "" when it can."""
    hosting = ctx.hosting
    if hosting is None:
        return "Backups aren’t available in this build."
    if hosting.busy:
        return "Connect is still busy with another task. Try again in a moment."
    active = hosting.active()
    if active is None:
        return "Connect is still checking whether a world is running. Try again in a few seconds."
    if active:
        return "Stop the world first. Backups can’t be restored while a world runs."
    return ""


_asking = None   # the read_later owner of a restore asked for without a parent widget


def go_back_question(created_at):
    """(title, line) of Go back to this save's question: "Go back to 14:05?"."""
    from .damaged_save import copy_clock
    clock, _ = copy_clock(created_at)
    return (f"Go back to {clock}?" if clock else "Go back to this save?"), GO_BACK_LINE


def backup_created(ctx, world, seq):
    """Backup ``seq``'s "created_at", or None (read off the UI thread with its mods)."""
    try:
        chosen = next((item for item in ctx.hosting.snapshots(world.key) or () if item.seq == seq), None)
    except Exception:   # noqa: BLE001 - no time is the plain title, never a blocked go back
        return None
    return getattr(chosen, "created_at", None)


def restore_backup(parent, ctx, world, seq, then=None):
    """Go back to this save: asks "Go back to 14:05?", then puts backup ``seq`` back as a hosting step (off the UI
    thread; the current save is kept as a backup first). How the backup's mods differ from the world's is read off
    the UI thread first (backups and mod files on disk); the question comes when that answer is there, and
    ``then()`` once the step started. True when the read began."""
    global _asking
    if backup_blocked_reason(ctx):
        return False
    from ..background import read_later
    owner = parent
    if not isinstance(owner, QObject):
        if _asking is None:
            _asking = QObject()
        owner = _asking

    def ask(answer):
        differences, created_at = answer
        if backup_blocked_reason(ctx):   # something started meanwhile
            return
        title, detail = go_back_question(created_at)
        if differences:
            detail += "\n\n" + "\n".join(differences) + "\n\nGoing back doesn’t change the world’s mods."
        if not confirm(parent, title, detail, "Go back"):
            return
        if ctx.hosting.go_back(world.key, seq):
            ctx.toast("Going back to an earlier save", "The current save is kept as a backup first. This usually "
                                                       "takes under a minute.", "info")
            if then is not None:
                then()

    read_later(owner, f"restore {world.key} {seq}",
               lambda: (mods_difference(ctx, world, seq), backup_created(ctx, world, seq)), ask)
    return True



def delete_blocked_reason(ctx, world, is_current):
    hosting = ctx.hosting
    if hosting is None:
        return "Hosting isn’t available in this build."
    if is_current:
        return "Stop this world first. A running world can’t be deleted."
    if hosting.busy:
        return "Connect is still busy with another task. Try again in a moment."
    active = hosting.active()
    if active is None:
        return "Connect is still checking whether a world is running. Try again in a few seconds."
    if active:
        return "Stop the running world first."
    return ""


class WhereRow(QFrame):
    """An icon, what it is, and a pill on the right: "This PC's copy · Deleted" (21 Dec, less text)."""

    def __init__(self, glyph, words, pill, tone, tip=""):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        row.addWidget(IconTile(glyph, 32), 0, Qt.AlignmentFlag.AlignVCenter)
        self.words = label(words, "row-title")
        row.addWidget(self.words, 1, Qt.AlignmentFlag.AlignVCenter)
        self.pill = Pill(pill, tone)
        row.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setToolTip(tip)
        self.setAccessibleName(f"{words}: {pill}")

    def text(self):
        return f"{self.words.text()} · {self.pill.text.text()} · {self.toolTip()}"


ONLY_HERE_TITLE = "The newest save is only on this PC"
ONLY_HERE_TEXT = "Send it to a crew PC first, so the world never loses it."


class DeleteWorldDialog(Dialog):
    """Confirm deleting one world from this PC: one line and two rows, what goes and what stays. When this PC
    holds the world's only newest save (``only_here``), Delete isn't offered: Send the save first is."""

    def __init__(self, parent, world, deleted_on_web=False, only_here=False):
        self.only_here = bool(only_here)
        if self.only_here:
            super().__init__(parent, ONLY_HERE_TITLE, ONLY_HERE_TEXT, confirm="Send the save first",
                             header_icon="save")
        else:
            super().__init__(parent, f"Delete {world.title} from this PC?", DELETE_TEXT.format(title=world.title),
                             confirm="Delete", destructive=True, header_icon="trash")
        rows = QVBoxLayout()
        rows.setSpacing(6)
        self.web = None
        if self.only_here:
            self.here = WhereRow("pc", "This PC’s copy", "Newest save", "warning")
            self.others = WhereRow("laptop", "Other PCs", "Older or none", "neutral")
            rows.addWidget(self.here)
            rows.addWidget(self.others)
        else:
            self.here = WhereRow("pc", "This PC’s copy", "Deleted", "error",
                                 "A backup of its saves is kept first, under Recently deleted on this page.")
            rows.addWidget(self.here)
            if world.studio and not deleted_on_web:
                self.web = WhereRow("globe", "The world in your account", "Stays", "success", DELETE_WEB_TEXT)
                rows.addWidget(self.web)
        self.body.addLayout(rows)


def web_requests(ctx):
    """True when Connect can start web worlds itself through sharever.app (contract 2.6)."""
    social = getattr(ctx, "social", None)
    return bool(social is not None and getattr(social, "available", False) and getattr(social, "requests", False))


def web_world_id(world):
    """The sharever.app world id of a world from the website, or None for a world made on this PC."""
    if not world.studio:
        return None
    try:
        return str(uuid.UUID(hex=world.key))
    except (TypeError, ValueError):
        return None


def uuid_key(world_id):
    """A sharever.app world id as the key this PC files the world under (32 hex digits), or ""."""
    try:
        return uuid.UUID(str(world_id)).hex
    except (TypeError, ValueError):
        return ""


def deleted_on_web(ctx, world):
    """True when sharever.app deleted this web world; Connect keeps it as a local copy of the saves."""
    hosting = getattr(ctx, "hosting", None)
    if not world.studio or hosting is None or not hasattr(hosting, "web_deleted"):
        return False
    try:
        return hosting.web_deleted(world) is True
    except Exception:
        return False


ACCESS_TEXT = ("Only people you invite can reach this world. The password is an extra lock: ARK asks for it when "
               "your friends join. It’s stored only on this PC and never sent to sharever.app.")
ACCESS_RUNNING = "Your world is running: the change applies the next time it starts."
ACCESS_CREW_TEXT = ("Only people you invite can reach this world. The password is an extra lock: ARK asks for it "
                    "when your friends join. The owner sets it, and it goes to your crew’s PCs with the world’s "
                    "saves, encrypted on the way. It’s never sent to sharever.app.")
CRASH_PROTECTION = "Crash protection"
CRASH_PROTECTION_TEXT = "Saves every 5 minutes while people play."
OWNER_SETS_PASSWORD = ("Only the world’s owner can change the server password. It comes to this PC with the world’s "
                       "saves.")
PLAY_SWITCHES = (
    ("pve", "PvE: play together", "On for new worlds. When on, players can’t hurt each other, or each other’s dinos "
                                  "and bases. When off, it’s PvP."),
    ("gamma", "Allow gamma", "On for new worlds. When on, players can make dark nights and caves brighter with "
                             "ARK’s gamma command."),
    ("damage", "Show damage numbers", "On for new worlds. When on, the damage you deal floats up as numbers."),
)


def play_text(style):
    """"PvE · Gamma on" for a world's (pve, gamma, damage); "" when unknown."""
    if not style:
        return ""
    return f"{'PvE' if style[0] else 'PvP'} · Gamma {'on' if style[1] else 'off'}"


class AccessDialog(Dialog):
    """Server password and player limit for one world, kept on this PC (world_access)."""

    def __init__(self, parent, world, access, running=False, style=None, web_limit=None, owner=True):
        super().__init__(parent, f"Server password and players · {world.title}",
                         ACCESS_TEXT if not world.studio else ACCESS_CREW_TEXT, confirm="Save")
        self.world = world
        self.kept = access
        # A crew world's password is its owner's to set. Someone else only fills in one that didn't arrive.
        self.password_editable = owner or (access.needs_password and not access.password)
        self.password = QLineEdit(access.password)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("No password")
        self.password.setMaxLength(32)
        self.password.setAccessibleName("Server password")
        self.show_password = QCheckBox("Show password")
        self.show_password.toggled.connect(lambda shown: self.password.setEchoMode(
            QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password))
        self.body.addWidget(label("Server password", "row-title"))
        self.body.addWidget(self.password)
        self.body.addWidget(self.show_password)
        if self.password_editable:
            self.body.addWidget(label(PASSWORD_RULE + " Leave it empty for no password.", "small", wrap=True))
        else:
            self.password.setReadOnly(True)
            self.password.setEnabled(False)
            self.password.setToolTip(OWNER_SETS_PASSWORD)
            self.body.addWidget(label("Set by the owner. " + OWNER_SETS_PASSWORD, "small", wrap=True))
        self.players = QSpinBox()
        self.players.setRange(*MAX_PLAYERS)
        self.players.setAccessibleName("Most players at once")
        self.body.addWidget(label("Most players at once", "row-title"))
        if world.studio:
            # The world's settings on sharever.app own it, so the website and the server always agree.
            if web_limit:
                value = label(f"{web_limit} players", "body")
                value.setAccessibleName(f"Most players at once: {web_limit}")
                self.body.addWidget(value)
            self.body.addWidget(label("Change it on the world’s Settings tab." if web_limit else
                                      "Set on the world’s Settings tab. It shows here after the world’s first "
                                      "start.", "small", wrap=True))
        else:
            self.body.addWidget(self.players)
            self.players.setValue(access.max_players or DEFAULT_LOCAL_PLAYERS)
        # How a world made on this PC plays. Web worlds take these from Game Studio on sharever.app.
        self.switches = {}
        if not world.studio and style is not None:   # unknown: left as it is
            self.body.addWidget(label("How it plays", "row-title"))
            for field, title, hint in PLAY_SWITCHES:
                box = QCheckBox(title)
                box.setToolTip(hint)
                box.setAccessibleDescription(hint)
                box.setChecked(bool(style[[f for f, *_ in PLAY_SWITCHES].index(field)]))
                self.switches[field] = box
                self.body.addWidget(box)
            self.body.addWidget(label("New worlds start with all three on: Sharever worlds are for playing "
                                      "together.",
                                      "small", wrap=True))
        # Crash protection (ark_hosting.PROTECTED_SAVE_SECONDS): the owner's choice, it moves with the world.
        from ..components import Toggle
        self.protection = Toggle(CRASH_PROTECTION)
        self.protection.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.protection.setChecked(access.crash_protection is not False)
        self.protection.setEnabled(owner)
        protection_row = SettingRow(CRASH_PROTECTION, CRASH_PROTECTION_TEXT if owner else
                                    CRASH_PROTECTION_TEXT + " Set by the owner.", self.protection)
        protection_row.layout().setContentsMargins(0, 8, 0, 8)
        self.body.addWidget(protection_row)
        if running:
            self.body.addWidget(label(ACCESS_RUNNING, "small", wrap=True))
        self.problem = label("", "small", wrap=True)
        self.problem.hide()
        self.body.addWidget(self.problem)
        if access.needs_password and not access.password:
            self.problem.setText("This world had a password on its previous host, and it didn’t come along (that "
                                 "PC runs an older Connect). Enter it here so the world can start: ask the owner "
                                 "for it.")
            self.problem.show()

    def access(self):
        password = self.password.text().strip() if self.password_editable else self.kept.password
        set_at = self.kept.password_set_at
        if password != self.kept.password:
            set_at = time.time()      # the newest password wins wherever the world goes next
        if self.world.studio:
            players = None
        else:
            players = self.players.value()
            if not self.world.studio and players == DEFAULT_LOCAL_PLAYERS:
                players = None
        protection = self.protection.isChecked() if self.protection.isEnabled() else self.kept.crash_protection
        if not self.switches:
            return Access(password, players, self.kept.pve, self.kept.gamma, self.kept.damage,
                          password_set_at=set_at, crash_protection=protection)
        return Access(password, players, *(self.switches[field].isChecked() for field, *_ in PLAY_SWITCHES),
                      password_set_at=set_at, crash_protection=protection)

    def accept(self):
        password = self.password.text().strip()
        if password and not valid_password(password):
            self.problem.setText(PASSWORD_RULE)
            self.problem.show()
            return
        super().accept()


WORKSHOP = "https://steamcommunity.com/sharedfiles/filedetails/?id="


def _date(timestamp):
    if timestamp is None:
        return "Unknown"
    return f"{datetime.fromtimestamp(timestamp).strftime('%d %b %Y')} ({ago(timestamp).lower()})"


def pull_text(pulling):
    """Start here's button while the latest save comes from a crew PC: short, so the row never overflows.
    The save line under the world's name says where it comes from."""
    progress = pulling[1] if pulling else None
    return f"Getting save… {int(progress * 100)}%" if progress is not None else "Getting save…"


def pull_tip(host):
    where = f"{host}’s PC" if host else "a crew PC"
    return (f"Connect is copying the newest save of this world from {where}. It checks the save, then starts the "
            "world here.")


def details_lines(world, facts, access, style, mods, crew="", web_limit=None):
    """[(title, value)] for the Details dialog. Plain text; mods are listed separately. ``crew`` is the
    crew copy line (CrewHosting.status), "" when there is none. ``web_limit``: a sharever.app world's player limit."""
    if access is None:
        players, password = "Unknown", "Unknown"
    else:
        players = str(web_limit or "On its Settings tab") if world.studio else str(access.max_players or DEFAULT_LOCAL_PLAYERS)
        password = "On" if access.protected else "Off"
    lines = [
        ("Map", map_name(world.map)),
        ("Made", "On sharever.app" if world.studio else "On this PC"),
        ("Hosted on", "This PC"),
        ("Created", _date(facts.get("created"))),
        ("Last saved", _date(facts.get("saved"))),
        ("Size on disk", size_text(facts.get("size"))),
        ("Backups", str(facts.get("backups", 0))),
        ("Most players", players),
        ("Password", password),
    ]
    if style:
        lines += [("Play", "PvE (together)" if style[0] else "PvP (against each other)"),
                  ("Gamma", "Allowed" if style[1] else "Not allowed"),
                  ("Damage numbers", "Shown" if style[2] else "Hidden")]
    lines.append(("Mods", str(len(mods)) if mods else "None"))
    if getattr(world, "allow_steam_family_sharing", False):
        lines.append(("Steam Family Sharing", "On"))
    if crew:
        lines.append(("Crew copy", crew))
    return lines


def web_limit(hosting, world):
    """The player limit of a sharever.app world as its settings on this PC have it, or None: not known here."""
    try:
        limit = hosting.web_max_players(world) if world.studio else None
    except (AttributeError, OSError, ValueError):
        return None   # a world that never ran here has no settings file yet
    return limit if type(limit) is int else None


class DetailsDialog(Dialog):
    """What there is to know about one world: where it lives, its saves, how it plays and its mods."""

    def __init__(self, parent, ctx, world, mods, style):
        super().__init__(parent, world.title, "About this world on this PC.", confirm="Close", cancel=None)
        self.setMinimumWidth(460)
        hosting = ctx.hosting
        facts = hosting.world_facts(world) if hosting is not None and hasattr(hosting, "world_facts") else {}
        try:
            access = hosting.world_access(world) if hosting is not None else None
        except ValueError:
            access = None
        listing = QFrame()
        listing.setObjectName("card")
        rows = QVBoxLayout(listing)
        rows.setContentsMargins(14, 8, 14, 8)
        rows.setSpacing(6)
        crew = getattr(ctx, "crew", None)
        try:
            crew_line = crew.status(str(uuid.UUID(hex=world.key))) if crew is not None and world.studio else ""
        except Exception:
            crew_line = ""
        for title, value in details_lines(world, facts, access, style, mods, crew_line,
                                          web_limit(hosting, world)):
            line = label(value, "small", wrap=len(value) > 36)   # short facts stay on one line
            line.setAccessibleName(f"{title}: {value}")
            rows.addLayout(row(label(title, "row-title"), None, line))
        self.body.addWidget(listing)
        if mods:
            self.body.addWidget(label("Mods, in load order", "row-title"))
            mod_links(self.body, mods)
        elif not world.studio:
            self.body.addWidget(label("Worlds made on this PC run without mods. For mods, make a world with "
                                      "New world.", "small", wrap=True))


def mod_links(layout, mods):
    """One line per mod, in load order, each linking to its Steam Workshop page."""
    for number, name in mods[:50]:
        from ..mods_api import workshop_id
        if workshop_id(str(number)) is None:   # "²" is a digit to isdigit, never a Workshop id
            continue
        # Mod names come from Steam Workshop files: escaped, never markup.
        link = label(f'{escape(name or "Workshop item")} · <a href="{WORKSHOP}{number}">{number}</a>', "small")
        link.setTextFormat(Qt.TextFormat.RichText)
        link.setOpenExternalLinks(True)
        link.setToolTip("Open its Steam Workshop page")
        layout.addWidget(link)


class ModsDialog(Dialog):
    """The mods a world runs with, in load order."""

    def __init__(self, parent, world, mods):
        count = sum(1 for number, _ in mods if str(number).isdigit())
        super().__init__(parent, f"Mods · {world.title}",
                         f"This world runs with {count} mod{'s' if count != 1 else ''}, loaded in this order. Change "
                         "them on sharever.app.", confirm="Close", cancel=None)
        self.setMinimumWidth(420)
        mod_links(self.body, mods)


PASSWORD_TIP = ("ARK asks for the server password when someone joins. It’s kept encrypted on this PC and never "
                "sent to sharever.app. For a crew world only the owner can change it, and it goes to the crew’s "
                "PCs with the world’s saves. Friends who join through Connect still have to enter it in ARK.")


CREW_TIP = ("After every save, the PC hosting a crew world automatically sends a copy to the other crew PCs. "
            "That way any of you can press Start here and continue where it left off, even when the host PC is "
            "off. If this PC has no copy, Connect first fetches the newest save from a crew PC that’s online, "
            "which usually takes a minute or two.")


ROW_GAP = 24        # between a row's words and its controls
CARD_BAND = 176     # a world card's picture band at a 316 px card: the map's whole picture (map art v2)
GRID_GAP = 28       # between cards
ACTION_WIDTH = 120  # Start, Start here and Open are as wide, so the rows' controls line up

SAVE_COPIES_TIP = "Open Save copies: where this world’s newest save is, and every step of getting it to your crew."


def elsewhere_save_text(text, host):
    """While another PC runs the world, this PC's "Saved 14 h ago · crew has a copy ✓" is about the last Save
    and stop here, not the live world (0.4.9): say so."""
    if not text.startswith("Saved"):
        return text
    when = text.split(" · ", 1)[0][len("Saved"):].strip()
    where = pc_words(host) if host else "another PC"
    return f"Last Save and stop here {when}".rstrip() + f" · now running on {where}"


def crew_line(ctx, world_id, running_on=None):
    """A row's line about where the world's latest save is, or None when crew hosting is off.

    Plain words, not a link (the owner, build12): a click on it is a click on the card, and the saves themselves
    are on the world page (Saves). ``running_on`` names the PC the world runs on when it isn't this one."""
    crew = getattr(ctx, "crew", None)
    if crew is None or not getattr(crew, "available", False) or not world_id:
        return None

    def words_now():
        short = getattr(crew, "card_status", None)
        text = short(str(world_id).lower(), running_on=running_on) if callable(short) else None
        if not isinstance(text, str):   # a crew without the card's words (an older one, a stand-in)
            text = crew.status(str(world_id).lower())
            if running_on is not None and isinstance(text, str):
                text = elsewhere_save_text(text, running_on)
        return text if isinstance(text, str) else ""

    try:
        text = words_now()
    except Exception:   # a copy being written right now: the next refresh shows it
        return None
    if not text:
        return None
    line = QHBoxLayout()
    line.setSpacing(6)
    words = label(text, "small", wrap=True)   # wraps in a narrow window instead of pushing Start off the row
    words.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
    words.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # the card takes the click
    line.addWidget(words, 1)

    def update():
        """Put the newest words in place (0.4.9: progress rebuilt every row twice a second)."""
        try:
            now = words_now()
        except Exception:   # noqa: BLE001 - a copy being written right now: next tick
            return
        if now and words.text() != now:
            words.setText(now)

    line.update_words = update
    return line


def model_pill(holder, word=""):
    """A card's state pill in the state model's words and tone, the same as its page's header (Worlds step 1)."""
    from .. import world_state
    from .world_tabs import facts_for
    tag = getattr(holder, "tag", None)
    if tag is None or not isinstance(getattr(holder, "source", None), tuple):
        return
    try:
        heading = world_state.header(facts_for(holder.source, word))
    except Exception:   # noqa: BLE001 - the card keeps the words it had
        log.exception("A card's state couldn’t be worked out")
        return
    tag.set(heading.label, heading.tone)
    tag.dot.setVisible(heading.tone != "neutral")
    repolish(tag)
    repolish(tag.text)


def right_now_words(world):
    """(value, line) for a sharever.app world's "Right now" tile, from the one state model."""
    from .. import world_state
    return world_state.right_now(world_state.facts_from_web(world))


# Facts about how a world is doing now; the rest describe the world itself (Mossort review: two cards).
RIGHT_NOW = {"Status", "Right now", "Host", "Hosted on", "Latest save", "Last saved", "Crew copy", "You are", "Players"}
UNKNOWN = {"", "Unknown", "—", "-", None}
FACT_ROW = 46
FACT_LABEL = 150


def known(lines):
    """The facts Connect has: never an "Unknown" row (Mossort review)."""
    return [(title, value) for title, value in lines if value not in UNKNOWN]


def fact_card(title, lines):
    frame, layout = card(spacing=0, margins=(24, 18, 24, 12))
    layout.addWidget(label(title, "card-title"))
    layout.addSpacing(6)
    for index, (name, value) in enumerate(lines):
        if index:
            layout.addWidget(divider())
        row = QWidget()
        row.setFixedHeight(FACT_ROW)
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        name_label = OneLine(name, "fact-label")
        name_label.setFixedWidth(FACT_LABEL)
        line.addWidget(name_label)
        value_label = OneLine(value, "fact-value")
        value_label.setAccessibleName(f"{name}: {value}")
        line.addWidget(value_label, 1)
        layout.addWidget(row)
    layout.addStretch(1)
    return frame


def running_since(started):
    """ "Running since 21:14" (today) or "Running since Dec 3, 21:14"; "Running" without a time."""
    if not started:
        return "Running"
    moment = datetime.fromtimestamp(started)
    clock = moment.strftime("%H:%M")
    if moment.date() == datetime.now().date():
        return f"Running since {clock}"
    return f"Running since {moment.strftime('%b')} {moment.day}, {clock}"


def when_text(timestamp):
    """ "today 21:14", or "Dec 3, 21:14"."""
    moment = datetime.fromtimestamp(timestamp)
    clock = moment.strftime("%H:%M")
    if moment.date() == datetime.now().date():
        return f"today {clock}"
    return f"{moment.strftime('%b')} {moment.day}, {clock}"


def settings_card(title, rows):
    """A card of rows: title and one line on the left, the row's button on the right."""
    frame, layout = card(spacing=0, margins=(24, 18, 24, 12))
    layout.addWidget(label(title, "card-title"))
    layout.addSpacing(6)
    for index, (name, detail, control) in enumerate(rows):
        if index:
            layout.addWidget(divider())
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 12, 0, 12)
        line.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(OneLine(name, "row-heading"))
        words.addWidget(label(detail, "muted", wrap=True))
        line.addLayout(words, 1)
        line.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(row)
    return frame


def facts_grid(lines):
    """A world's facts as two cards side by side: "Right now" and "About this world" (Mossort review)."""
    lines = known(lines)
    now = [line for line in lines if line[0] in RIGHT_NOW]
    about = [line for line in lines if line[0] not in RIGHT_NOW]
    cards = QHBoxLayout()
    cards.setSpacing(GRID_GAP)
    for title, part in (("Right now", now), ("About this world", about)):
        if part:
            cards.addWidget(fact_card(title, part), 1)
    return cards


class FactTile(QFrame):
    """One of Overview's quick facts. With ``run`` it is a button (build12, the owner: "these up here could be
    working buttons"): the whole tile takes a click, Enter or Space, its fill fades on hover like a world card's,
    and ``run(tile)`` does what it says (open the world's Mods, its People, the save actions...)."""

    def __init__(self, run=None, hint=""):
        super().__init__()
        self.setObjectName("card" if run is None else "factTile")   # a button paints its own fill, below
        self.run = run
        if run is not None:
            HoverFill(self)   # its fill fades on hover; the border and size never change
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip(hint)
            self.setAccessibleDescription(hint)

    def click(self):
        if self.run is not None:
            self.run(self)

    def mouseReleaseEvent(self, event):
        if (self.run is not None and event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.click()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if self.run is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.click()
            return
        super().keyPressEvent(event)


def fact_tile(glyph, name, value, line="", run=None, hint=""):
    """One of Overview's four quick facts: a 44 px icon tile, a label, the value in bold and a muted line. The
    icon sits at the top, level with the label, in every tile however many lines its words take (build12: the
    icons of the four tiles stood at different heights)."""
    frame = FactTile(run, hint)
    layout = QVBoxLayout(frame)
    edge = 0 if run is None else 1   # the style sheet's 1 px border sits inside a plain card; a button paints its own
    layout.setContentsMargins(18 + edge, 16 + edge, 18 + edge, 16 + edge)
    layout.setSpacing(0)
    top = QHBoxLayout()
    top.setSpacing(14)
    glyph_tile = IconTile(glyph, 44)
    top.addWidget(glyph_tile, 0, Qt.AlignmentFlag.AlignTop)
    words = QVBoxLayout()
    words.setSpacing(2)
    words.addWidget(OneLine(name, "small"))
    shown = label(value, "row-heading", wrap=True)
    shown.setAccessibleName(f"{name}: {value}")
    shown.setProperty("quickFact", name)
    words.addWidget(shown)
    muted = label(line, "small", wrap=True)
    muted.setVisible(bool(line))
    words.addWidget(muted)
    top.addLayout(words, 1)
    layout.addLayout(top)
    layout.addStretch(1)
    frame.value, frame.line, frame.glyph = shown, muted, glyph_tile
    if run is not None:
        frame.setAccessibleName(f"{name}: {value}")
        for child in frame.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # the tile takes the click
    return frame


def quick_facts(tiles):
    """Four equal tiles in a row (round 2: Status, Latest save, People, Mods). A tile is (glyph, name, value,
    line) or (glyph, name, value, line, run, hint) for one that is a button."""
    row = QHBoxLayout()
    row.setSpacing(16)
    for tile in tiles:
        row.addWidget(fact_tile(*tile), 1)
    return row


def world_page_of(layout):
    """The world's page a layout of its Overview sits on, or None (built away from the page in tests)."""
    widget = layout.parentWidget() if layout is not None else None
    while widget is not None:
        if type(widget).__name__ == "WorldPage":
            return widget
        widget = widget.parentWidget()
    return None


def tab_tile(page, tab, hint):
    """(run, hint) for a quick fact that opens a tab of the world's page, or (None, "") with no such tab."""
    try:
        if page is None or tab not in page.tabs_shown():
            return None, ""
    except Exception:   # noqa: BLE001 - a page without its world: the tile is only words
        return None, ""
    return (lambda _tile, p=page, t=tab: p.show_tab(t)), hint


def save_tile(view, page, world_id, name):
    """(run, hint) for the Latest save quick fact: the save actions that fit, on a menu at the tile (build12,
    the owner: get the save, download it if it didn't come by itself, or check what's going on), and all of the
    world's saves on its Saves tab."""
    crew = getattr(view.ctx, "crew", None)
    if crew is None or not world_id:
        return tab_tile(page, "saves", "See this world’s saves")

    def run(tile):
        from .save_menu import add_save_actions
        menu = PopMenu(tile, name="saveActions")
        menu.align = "left"
        if page is not None and "saves" in page.tabs_shown():
            menu.addAction("All saves").triggered.connect(lambda checked=False: page.show_tab("saves"))
        add_save_actions(menu, view, {"worldId": world_id, "name": name}, name)
        actions = [action for action in menu.actions() if not action.isSeparator()]
        if not actions:
            return
        while menu.actions() and menu.actions()[0].isSeparator():
            menu.removeAction(menu.actions()[0])
        tile.save_menu = menu
        menu.open()
    return run, "Get the newest save, check it or send it"


def facts_pairs(lines):
    """A world's facts as a two-column grid of label and value (round 2's About this world): only the facts
    Connect has. Values carry "Name: value" for screen readers (and the page header reads Play and Created)."""
    holder = QWidget()
    grid = QGridLayout(holder)
    grid.setContentsMargins(16, 8, 16, 8)
    grid.setHorizontalSpacing(24)
    grid.setVerticalSpacing(14)
    for index, (name, value) in enumerate(known(lines)):
        place, column = divmod(index, 2)
        cell = QVBoxLayout()
        cell.setSpacing(2)
        cell.addWidget(label(name, "fact-label"))
        shown = label(value, "fact-value", wrap=True)
        shown.setAccessibleName(f"{name}: {value}")
        cell.addWidget(shown)
        grid.addLayout(cell, place, column)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(1, 1)
    return holder


def about_summary(parts):
    """ "The Island · PvE · password on · 34 MB": the facts there are, in that order."""
    return " · ".join(part for part in parts if part and part not in UNKNOWN)


def backups_word(count):
    return f"{count} backup{'' if count == 1 else 's'}"


BACKUPS_SHOWN = 5   # the newest backups listed on Overview; the rest are one click away


SYNC_GAP = 2 * 60        # seconds between checks for a newer crew save (and whether the crew got ours)
SYNC_FIRST = 30          # the first check, this long after Connect starts
SYNC_NOTE_AFTER_MS = 1000   # a load shorter than this shows nothing at all


def steady(worlds):
    """The listed worlds without the times the site stamps on every answer: rows are rebuilt only when
    something they show changed, not on every sync."""
    return repr([{key: value for key, value in world.items() if not key.endswith("At")} for world in worlds])
# Parts of Worlds' page signature (refresh) that every row depends on; the rest is per world (rebuild_rows).
# How the rows' Start / Join look: "quiet" (secondary, so the page has one crimson action at most; the owner's
# choice, redesign phase 3) or "primary" (crimson on every row, as up to 0.4.9).
ROW_ACTIONS = "quiet"
TIMES_EVERY_MS = 60_000   # "3 min ago" on the rows is updated in place this often
from ..pages import WIDE_PAGE   # noqa: E402 - with the other page constants
PAGE_WIDE = (1, 2, 3, 4, 5, 6, 8, 9, 10)   # current, phase, reason, requests, requested, web, starting, pulling, host
SYNC_AFTER_STOP = 20     # a check this long after a crew world stopped on another PC: its last save is ready
# 0.4.9 hotspot test: the first look came before the host's offer reached this PC (its link had just dropped
# and come back), and the next was the 2-minute round: the save sat there 2 m 40 s. Now Connect looks again
# at these seconds after the stop, through the host's whole send window (replication.PUSH_WINDOW).
SYNC_FOLLOW_UP = (20, 35, 50, 70, 95, 125, 165, 215, 280, 360, 450, 560)
START_PATIENCE_S = 120   # how long Worlds keeps showing a start that sharever.app hasn't sent here yet


log = logging.getLogger(__name__)


def clear_layout(layout):
    """Take everything out of ``layout`` and its inner layouts; widgets go at once (hidden), then are deleted."""
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


class RowClicks(QObject):
    """A click on a card's own area (not on its buttons) opens the world's page. The pointer coming onto a card
    fills that page ahead (a short pause, then whenever nothing moves), so the click only shows it."""

    PREPARE_AFTER_MS = 120

    def __init__(self, select, prepare=None):
        super().__init__()
        self.select = select
        self.prepare = prepare
        self.hovered = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._prepare_when_idle)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            key = watched.property("rowKey")
            if key is not None:
                self.select(key)
        elif kind == QEvent.Type.Enter and self.prepare is not None:
            self.hovered = watched.property("rowKey")
            self.timer.start(self.PREPARE_AFTER_MS)
        elif kind == QEvent.Type.Leave and watched.property("rowKey") == self.hovered:
            self.hovered = None
            self.timer.stop()
        return False

    def _prepare_when_idle(self):
        from ..frame_clock import when_idle
        key = self.hovered
        if key is not None:
            when_idle(("prepare world page", id(self)), lambda: self.hovered == key and self.prepare(key))


class PillPlacer(QObject):
    """Keeps a row's words readable in a narrow window: when the status pill would leave the words less than
    WORDS_ROOM, it moves under the world's name; back to the right when there's room again."""

    WORDS_ROOM = 220
    SLACK = 45   # spacing and frames the size hints leave out (measured: real words width = estimate - 45)

    def __init__(self, line, controls):
        super().__init__(line)
        self.line, self.controls = line, controls
        self.pill = next((controls.itemAt(i).widget() for i in range(controls.count())
                          if isinstance(controls.itemAt(i).widget(), Pill)), None)
        row = line.layout()
        self.words = next((row.itemAt(i).layout() for i in range(row.count())
                           if row.itemAt(i).layout() is not None and row.itemAt(i).layout() is not controls), None)
        self.under = False
        if self.pill is not None and self.words is not None:
            line.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.place(watched.width())
        return False

    def place(self, width):
        row = self.line.layout()
        margins = row.contentsMargins()
        others = sum(self.controls.itemAt(i).widget().sizeHint().width() + self.controls.spacing()
                     for i in range(self.controls.count())
                     if self.controls.itemAt(i).widget() not in (None, self.pill))
        badge = row.itemAt(0).widget().sizeHint().width() + row.spacing() if row.itemAt(0).widget() else 0
        room = (width - margins.left() - margins.right() - badge - self.controls.contentsMargins().left() - others
                - self.pill.sizeHint().width() - self.controls.spacing() - self.SLACK)
        under = room < self.WORDS_ROOM
        if under == self.under:
            return
        self.under = under
        if under:
            self.controls.removeWidget(self.pill)
            self.words.insertWidget(1, self.pill, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self.words.removeWidget(self.pill)
            self.controls.insertWidget(0, self.pill, 0, Qt.AlignmentFlag.AlignVCenter)


class TagFit(QObject):
    """A card's state tag sits beside the name while both fit, and under it when they don't, so the name always
    keeps its room (a long "Running on Anna’s PC" in a narrow card)."""

    ROOM = 220   # what the name keeps before the tag gives way

    def __init__(self, card, name, tag, top, words):
        super().__init__(card)
        self.card, self.name, self.tag, self.top, self.words = card, name, tag, top, words
        self.under = False
        card.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            self.fit()
        return False

    def fit(self):
        inner = self.card.width() - 40
        wanted = min(self.name.sizeHint().width(), self.ROOM) + 10 + self.tag.sizeHint().width()
        under = inner < wanted
        if under == self.under:
            return
        self.under = under
        if under:
            self.top.removeWidget(self.tag)
            self.words.insertWidget(1, self.tag, 0, Qt.AlignmentFlag.AlignLeft)
        else:
            self.words.removeWidget(self.tag)
            self.top.addWidget(self.tag, 0, Qt.AlignmentFlag.AlignTop)


class CardSizer(QObject):
    """Every Worlds card is as tall as the tallest one at the column's width (build13 feedback: equal cards).
    The grid sizes a row from each card's plain size hint, which measures wrapped words at their narrowest
    and left 150 px of empty card under two short lines."""

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.pending = False

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.later()
        return False

    def later(self):
        if not self.pending:
            self.pending = True
            QTimer.singleShot(0, self, self.fit)

    def settle(self):
        """Fit the cards now, before the page change takes its picture: fitting a frame later showed the
        cards low in a too-tall row for the first frames of a visit (step 8, 4K pass). Each pass lays out
        one more level of the cards, so the words get their real width; it stops once nothing changes."""
        for _ in range(6):
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            before = [row.line.height() for row in self.view.rows_by_key().values()
                      if getattr(row, "line", None) is not None]
            self.fit()
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            after = [row.line.height() for row in self.view.rows_by_key().values()
                     if getattr(row, "line", None) is not None]
            if before == after:
                break

    def fit(self):
        """Cards of one line of the grid share the tallest one's height; each line of cards is as tall as its
        own cards need, as in Browse's grid (build22: a world with a long mods line made every card on the page
        as tall as itself, an empty band of 150 px under the short ones)."""
        self.pending = False
        grid = self.view.list_layout
        by_line = {}
        for index in range(grid.count()):
            row = grid.itemAt(index).widget()
            line = getattr(row, "line", None)
            if row is None or row.isHidden() or line is None or line.layout() is None:
                continue
            by_line.setdefault(grid.getItemPosition(index)[0], []).append(line)
        if not by_line:
            self.hold_rows([])   # no card left: the height kept for the cards before doesn't stay as an empty page
            return
        width = max(line.width() for lines in by_line.values() for line in lines)
        if width < 80:
            return
        heights = []
        for _, lines in sorted(by_line.items()):
            height = max(line.layout().totalHeightForWidth(width) if line.layout().hasHeightForWidth()
                         else line.sizeHint().height() for line in lines)
            for line in lines:
                if line.minimumHeight() != height or line.maximumHeight() != height:
                    line.setFixedHeight(height)
            heights.append(height)
        self.hold_rows(heights)

    def hold_rows(self, heights):
        """The grid as tall as its lines of cards (``heights``, one per line). A line with an empty column (two
        worlds, three columns) was measured as if its cards had the empty column's width too: fewer wrapped
        lines, a row 30 px short, and the bottom of each card cut off ("Latest save is on this PC", 22 Dec)."""
        grid = self.view.list_layout
        need = sum(heights) + max(0, len(heights) - 1) * grid.verticalSpacing()
        if self.view.list_card.minimumHeight() != need:
            self.view.list_card.setMinimumHeight(need)


CARD_BUTTONS = False   # build13 feedback: no Start and no "…" on the Worlds cards (both are on the world's page)


class _EmptyClick(QObject):
    """A click on the empty list's row opens Create (its parent, the Worlds page). A class of its own: one defined
    per page lives as long as Connect and kept the page alive after its window closed."""

    def eventFilter(self, watched, event):   # noqa: N802 - Qt's name
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton \
                and watched.rect().contains(event.position().toPoint()):
            self.parent().open_create()
            return True
        return False


class WorldsView(QWidget):
    """One list: the worlds this PC keeps and every world on sharever.app, each with one clear action.

    Connect is the channel: start, stop, host and join here. Making and changing worlds happens on
    sharever.app, one click away."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        widget, layout = page(roomy=True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        heading, _, actions = header(layout, "Worlds", eyebrow="Your worlds", subtitle="Start a world, jump in, or make a new one.")
        self.eyebrow = heading.eyebrow   # "5 WORLDS" once the list is known (design review 16)
        self.web = WebWorlds(ctx, self)
        self.web.changed.connect(self.web_changed)
        social = getattr(ctx, "social", None)
        if social is not None and hasattr(social, "changed"):
            # Read the world list as soon as sharever.app can answer, also before Worlds is opened: its first
            # visit then lays out from a list already in memory (build9 feedback: the first visit hitched).
            social.changed.connect(self.preload)
        self.mod_lines = {}   # Sharever world id -> ModsLine under its row
        if getattr(ctx, "client_mods", None) is not None:
            ctx.client_mods.changed.connect(self.refresh_mods)
        # A load that takes more than a second says so in the header, calmly, instead of anything flashing.
        self.sync_note = label("Getting your worlds…", "small")
        self.sync_note.hide()
        actions.addWidget(self.sync_note)
        self.sync_delay = QTimer(self)
        self.sync_delay.setSingleShot(True)
        self.sync_delay.setInterval(SYNC_NOTE_AFTER_MS)
        self.sync_delay.timeout.connect(lambda: self.sync_note.setVisible(self.web.loading))
        self.reload = button("Refresh", lambda: self.refreshing.start(lambda: self.reread_mods() or self.web.load()
                                                                       or self.web.loading), "ghost", "Refresh")
        self.reload.setToolTip("Check for new worlds")
        from .refresh_feedback import RefreshFeedback
        self.refreshing = RefreshFeedback(self.reload, code="L01")
        actions.addWidget(self.reload)
        # Worlds step 2: New world opens the in-app create flow (plan rev35, boards 01-11).
        # Quiet, like the rows' Start and Join: Worlds shows one crimson button at most (the owner, phase 3).
        self.new_world = button("New world", self.open_create, "primary", "Plus")   # build13: the red one
        self.new_world.setAccessibleName("New world")
        actions.addWidget(self.new_world)

        self.problem = label("", "error", wrap=True)
        self.problem.hide()
        layout.addWidget(self.problem)

        self.files, files_layout = card(spacing=0, margins=(18, 14, 18, 14))
        files_row = QHBoxLayout()
        files_row.setSpacing(12)
        storage_icon = label("", "body")
        storage_icon.setPixmap(icon("Storage", "secondary", 18).pixmap(18, 18))
        files_row.addWidget(storage_icon)
        self.files_text = label("", "muted", wrap=True)
        files_row.addWidget(self.files_text, 1)
        self.files_action = button("Get this PC ready", lambda: ctx.open_view(HOSTING), "secondary")
        files_row.addWidget(self.files_action)
        files_layout.addLayout(files_row)
        layout.addWidget(self.files)

        startup = getattr(getattr(getattr(ctx, "hosting", None), "engine", None), "startup", None)
        folder = getattr(getattr(startup, "path", None), "parent", None)
        self.steps = StartSteps(StepHistory(folder / "start-steps.json" if isinstance(folder, Path) else None))
        layout.addWidget(self.steps.widget)
        # Why the last Start couldn't go ahead (someone else starts it, a start that never finished holds it).
        self.blocked = StartBlocked(on_close=lambda: self.web.unblock())
        layout.addWidget(self.blocked.widget)
        self.steps_timer = QTimer(self)
        self.steps_timer.setInterval(1000)
        self.steps_timer.timeout.connect(self.steps_tick)
        # Get ready to host (0.4.8): the takeover steps ahead of Start, on a checklist card of their own.
        self.ready_host = ReadyToHost(ctx, folder / "ready-to-host.json" if isinstance(folder, Path) else None,
                                      blocked=lambda: host_blocked_reason(ctx), needs_password=self.needs_password,
                                      parent=self)
        self.ready_host.changed.connect(self.ready_changed)
        self.ready_steps = StartSteps(steps=READY_STEPS, total=READY_TOTAL, name="Get ready to host progress")
        layout.addWidget(self.ready_steps.widget)
        # The sharever.app list stays current while Worlds is on screen and Connect's window is in front.
        self.live_timer = QTimer(self)
        self.live_timer.setInterval(1000)
        self.live_timer.timeout.connect(self.live_tick)
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self.app_state_changed)
        # Crew copies: every SYNC_GAP this PC gets the newest save of its crew's worlds (first one soon after start).
        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(SYNC_GAP * 1000)
        self.sync_timer.timeout.connect(self.sync_copies)
        self.sync_timer.start()
        QTimer.singleShot(SYNC_FIRST * 1000, self, self.sync_copies)
        self.group = "all"
        # Mossort's tabs: the selected background slides to the chosen group (300 ms).
        self.group_tabs = TabStrip()
        self.group_buttons = {}
        for key, text in GROUPS:
            chip = self.group_tabs.add(key, text, lambda k=key: self.show_group(k))
            chip.setAccessibleName(f"Show {text.lower()}" if key != "all" else "Show all worlds")
            self.group_buttons[key] = chip
        self.group_row = QHBoxLayout()
        self.group_row.addWidget(self.group_tabs)
        self.group_row.addStretch()
        self.group_bar = QWidget()
        self.group_bar.setLayout(self.group_row)
        self.group_row.setContentsMargins(0, 0, 0, 0)
        self.group_bar.hide()
        layout.addWidget(self.group_bar)
        self.group_empty = label("", "muted", wrap=True)
        self.group_empty.hide()
        layout.addWidget(self.group_empty)
        # Mossort step 4: a grid of world cards (two or three a line), no list.
        self.list_card = QWidget()
        self.list_layout = QGridLayout(self.list_card)
        self.card_sizer = CardSizer(self)
        self.list_card.installEventFilter(self.card_sizer)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setHorizontalSpacing(GRID_GAP)
        self.list_layout.setVerticalSpacing(GRID_GAP)
        # In a wide window the selected world's details sit beside the list (redesign phase 3), instead of
        # opening under its row.
        self.split = QWidget()
        split = QHBoxLayout(self.split)
        split.setContentsMargins(0, 0, 0, 0)
        split.setSpacing(16)
        split.addWidget(self.list_card, 3, Qt.AlignmentFlag.AlignTop)
        self.inspector, self.inspector_layout = card(spacing=12, margins=(22, 20, 22, 20))
        self.inspector.setProperty("inspector", True)
        split.addWidget(self.inspector, 2, Qt.AlignmentFlag.AlignTop)
        self.inspector.hide()
        self.wide = False
        self.row_clicks = RowClicks(lambda key: self.select(key), lambda key: self.prepare_page(key))
        self.selected = None      # the expandable key of the world the inspector shows
        self.inspected = None     # (key, row widget) the inspector was last built for
        layout.addWidget(self.split)
        self.web_note = label("", "small", wrap=True)
        self.web_note.setContentsMargins(4, 0, 4, 0)
        self.web_note.hide()
        layout.addWidget(self.web_note)
        self.requested = set()   # world keys with a start request on its way to sharever.app
        self.expanded = set()    # rows whose details are open: kept open when the list redraws

        # Crew worlds this PC keeps a copy of (contract 2.7). With the sharever.app list (2.8) they are
        # rows of the one list; on an older site they keep their own card.
        self.crew_card, crew_layout = card(spacing=0, margins=(18, 12, 18, 12))
        crew_layout.addWidget(label("Crew worlds", "row-title"))
        crew_layout.addWidget(label("Every crew PC keeps the newest save. Whoever starts it carries on where you "
                                    "left off. One PC hosts at a time.", "small", wrap=True))
        self.crew_rows = QVBoxLayout()
        self.crew_rows.setSpacing(0)
        crew_layout.addLayout(self.crew_rows)
        self.crew_card.hide()
        self.crew_signature = None
        self.crew_timer = QTimer(self)
        self.crew_timer.setInterval(500)
        self.crew_timer.timeout.connect(self.crew_tick)
        # Words that tell time ("Saved 3 min ago") change in place once a minute: no row is rebuilt for it.
        self.times_timer = QTimer(self)
        self.times_timer.setInterval(TIMES_EVERY_MS)
        self.times_timer.timeout.connect(self.update_words)
        layout.addWidget(self.crew_card)

        # Until sharever.app's list first arrives: placeholder rows of the real height, never "No worlds yet".
        self.skeleton, skeleton_layout = card(spacing=0, margins=(0, 0, 0, 0))
        skeleton_layout.addWidget(Skeleton(3, "Loading your worlds"))
        self.skeleton.hide()
        layout.addWidget(self.skeleton)

        # build13 feedback: with no worlds, one big card that makes the first one (the whole card is the button).
        self.empty, empty_layout = card(spacing=10, margins=(32, 40, 32, 40))
        self.empty.setObjectName("createFirstWorld")
        self.empty.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty.setAccessibleName("Create your first world")
        self.empty.installEventFilter(self.row_clicks_for_empty())
        HoverFill(self.empty)
        from ..components import IconTile
        empty_layout.addWidget(IconTile("Plus", 44), 0, Qt.AlignmentFlag.AlignHCenter)
        heading = label("Create your first world", "section")
        heading.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        empty_layout.addWidget(heading)
        self.empty_text = label("", "muted", wrap=True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        empty_layout.addWidget(self.empty_text)
        self.create_first = button("New world", self.open_create, "primary", "Plus")
        empty_layout.addWidget(self.create_first, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.empty)

        self.friends = None
        if ctx.hosting is not None:
            self.friends = CrewWorldsCard(ctx, "Friends’ worlds")
            layout.addWidget(self.friends)

        self.deleted = []
        deleted_body = QWidget()
        deleted_layout = QVBoxLayout(deleted_body)
        deleted_layout.setSpacing(0)
        deleted_layout.addWidget(label("Deleted worlds keep a backup on this PC until you uninstall Connect.",
                                       "small", wrap=True))
        self.deleted_rows = QVBoxLayout()
        self.deleted_rows.setSpacing(0)
        deleted_layout.addLayout(self.deleted_rows)
        self.deleted_card = Collapsible("Recently deleted", deleted_body)
        self.deleted_card.hide()
        layout.addWidget(self.deleted_card)
        layout.addStretch()

        self.signature = None
        self.deleted_signature = None
        if ctx.hosting is not None:
            from .damaged_save import DamagedSavePrompt
            self.damaged = DamagedSavePrompt(self, ctx)   # a start refused for a damaged-looking save asks here
            ctx.hosting.changed.connect(self.refresh)
            ctx.hosting.completed.connect(self.completed)
            tidied = getattr(ctx.hosting, "tidied", None)
            if tidied is not None:
                tidied.connect(lambda key, freed: ctx.toast(
                    "Old backups cleaned up", f"{size_text(freed) or '0 MB'} freed on this PC.", "info"))
        if ctx.preparation is not None:
            ctx.preparation.changed.connect(self.refresh)
        self.refresh()

    def row_clicks_for_empty(self):
        self._empty_click = _EmptyClick(self)
        return self._empty_click

    def completed(self, worlds, error, action):
        self.problem.setText(error)
        self.problem.setVisible(bool(error))
        # Every hosting poll (2.5 s) ends here. One that found the same worlds and no problem changes nothing:
        # refreshing anyway walked the deleted worlds' folder and had the server mods look at the disk again,
        # 5-6 % of a core for an idle window (22 Dec, build22). Hosting's ``changed`` still refreshes the rows.
        seen, self._completed_seen = getattr(self, "_completed_seen", None), (worlds, error)
        if not action and seen == (worlds, error):
            return
        self.deleted_signature = None
        # The rows wait for any motion on screen to end (20 Dec).
        import shiboken6
        from ..frame_clock import when_idle
        when_idle(("worlds completed", id(self)), lambda: shiboken6.isValid(self) and self.refresh())

    def blocked_reason(self):
        ctx = self.ctx
        if ctx.hosting is None or ctx.preparation is None:
            return "Hosting isn’t available in this build."
        if ctx.preparation.busy:
            return "Wait for the server files to finish downloading (usually 10–15 minutes)."
        if not ctx.preparation.ready:
            return "Download the server files first."
        if ctx.hosting.busy:
            return "Connect is still busy with another task. Try again in a moment."
        active = ctx.hosting.active()
        if active is None:
            return "Connect is still checking whether a world is running. Try again in a few seconds."
        if active:
            return "Stop the running world first. One world can run at a time."
        return ""

    def host(self, world):
        ctx = self.ctx
        if self.blocked_reason():
            return
        self.problem.hide()
        if ctx.hosting.start(world.key, None, allow_steam_family_sharing=world.allow_steam_family_sharing):
            ctx.open_view(HOSTING)

    def preload(self):
        web = self.web
        if not self.isVisible() and web.available and not web.loading and web.loaded_at == 0.0:
            web.load()

    def showEvent(self, event):
        super().showEvent(event)
        self.web.refresh(load=True, gap=FOCUS_GAP)
        self.refresh()
        # The page's real width, its cards per line and their heights, all before the page change takes its
        # picture: done a frame later, the first frames showed two tall cards low on the page (step 8, 4K).
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        self.recheck_columns()
        self.card_sizer.settle()
        self.live_timer.start()
        self.times_timer.start()
        QTimer.singleShot(0, self, self.recheck_columns)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.live_timer.stop()
        self.times_timer.stop()
        left = getattr(self.web, "left_page", None)
        if callable(left) and not event.spontaneous():   # another page (not minimised): a final-save wait ends
            left()

    def sync_copies(self):
        """Load the world list when it's old, then fetch any newer crew save (WebWorlds.sync_copies)."""
        if not self.web.available:
            return
        def then():
            # This PC's own stopped worlds: has a crew PC got their last save yet? Then fetch newer crew saves.
            if not self.web.check_seeds(done=lambda: self.web.sync_copies(done=self.crew_tick)):
                self.web.sync_copies(done=self.crew_tick)

        if time.monotonic() - self.web.loaded_at > SYNC_GAP / 2 and not self.web.loading:
            self.web.load()
            QTimer.singleShot(15000, self, then)
        else:
            then()
        self.crew_timer.start()

    def live_tick(self):
        # Also while another app is in front: a world another PC starts must show here within seconds.
        if self.isVisible():
            self.web.refresh(load=True)

    def app_state_changed(self, state):
        if state == Qt.ApplicationState.ApplicationActive and self.isVisible():
            self.web.refresh(load=True, gap=FOCUS_GAP)

    def web_changed(self):
        self._web_changed()

    def refresh_after_fade(self):
        """A list that arrives during the page's fade is laid out right after it: rows never move under the
        fade. True when the refresh waits."""
        enter = getattr(self.window(), "page_enter", None)
        if enter is None or not getattr(enter, "running", False) or not self.isVisible():
            return False
        if not getattr(self, "_web_waiting", False):
            self._web_waiting = True
            enter.ended.connect(self._web_after_fade)
        return True

    def _web_after_fade(self):
        enter = getattr(self.window(), "page_enter", None)
        if enter is not None:
            try:
                enter.ended.disconnect(self._web_after_fade)
            except (RuntimeError, TypeError):
                pass
        self._web_waiting = False
        self.refresh()

    def _web_changed(self):
        refreshing = getattr(self, "refreshing", None)
        if refreshing is not None and refreshing.running and not self.web.loading:
            refreshing.finish(self.web.error or None)
        self.signature = None
        self.keep_rows = True   # a sync: rows whose world is the same stay (rebuild_rows)
        statuses = {world.get("worldId"): world.get("status") for world in self.web.worlds if world.get("crewName")}
        before, self.crew_statuses = getattr(self, "crew_statuses", None), statuses
        if before and any(before.get(world_id) in ("running", "stopping") and status not in ("running", "stopping")
                          for world_id, status in statuses.items()):
            # A crew world just stopped on another PC: its last save is ready there. Get it now, not later.
            for seconds in SYNC_FOLLOW_UP:
                QTimer.singleShot(seconds * 1000, self, self.sync_copies)
        if not self.refresh_after_fade():
            self.refresh()
        if not self.isVisible() and not getattr(self, "_warmed_with_list", False):
            # The first list arrived while Worlds is closed: lay out and paint its rows now, at idle.
            self._warmed_with_list = True
            window = self.window()
            if hasattr(window, "warm_pages") and hasattr(window, "stack"):
                index = next((i for i in range(window.stack.count())
                              if window.stack.widget(i).isAncestorOf(self) or window.stack.widget(i) is self), None)
                if index is not None:
                    QTimer.singleShot(200, window, lambda: window.warm_pages([index]))

    def start_over(self):
        """True when the start sharever.app accepted last has ended: the world is up, or it ran into a problem (one
        left over from an earlier run doesn't count), or one of its steps failed or was cancelled."""
        hosting, started = self.ctx.hosting, self.web.started_here
        phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
        if phase in ("READY", "PLAYING") or started is None:
            return True
        if phase in ("ATTENTION", "CRASHED") and phase != started[2]:
            return True
        failure = getattr(hosting, "start_failure", None)
        if not isinstance(failure, dict) or time.time() - (failure.get("at") or 0) > time.monotonic() - started[1]:
            return False
        failed, asked = uuid_key(failure.get("worldId")), uuid_key(started[3]) if len(started) > 3 else ""
        return not failed or not asked or failed == asked

    def start_step(self):
        """The step of the start under way on this PC (start_steps.current_step), or None."""
        recent = not self.start_over() and time.monotonic() - self.web.started_here[1] < START_PATIENCE_S
        return current_step(self.ctx, requested=recent)

    def starting_key(self):
        """The key (32 hex digits, or a local world's own) of the world starting on this PC, or None: from the press
        of Start until the start ends. The start card's own answer, so the card, the world's row and its page
        never disagree."""
        hosting = self.ctx.hosting
        if hosting is None:
            return None
        if self.start_step() is not None:
            evidence = getattr(hosting, "evidence", None)
            phase = getattr(getattr(evidence, "phase", None), "name", "")
            here = getattr(evidence, "world", None)
            if getattr(hosting, "web_kind", None) in KIND_STEPS:
                key = uuid_key(getattr(hosting, "web_world", None))
                if key:
                    return key
            if phase in ("STARTING", "RUNNING") and here:
                return here
            started = self.web.started_here
            return (uuid_key(started[3]) if started is not None and len(started) > 3 else "") or here or None
        # Pressed, and sharever.app hasn't answered yet: the start card waits for the answer, the world doesn't.
        asked = [uuid_key(world_id) for world_id in self.web.asked_here()] + sorted(self.requested)
        return next((key for key in asked if key), None)

    def ended_here(self, key):
        """True when a start of this world on this PC failed or was cancelled just now: sharever.app's list can
        still say it is starting here until it has heard."""
        for failure in (self.web.start_failure, getattr(self.ctx.hosting, "start_failure", None)):
            if isinstance(failure, dict) and time.time() - (failure.get("at") or 0) < START_PATIENCE_S and key == \
                    uuid_key(failure.get("worldId") or (failure.get("world") or {}).get("worldId")):
                return True
        return False

    def as_now(self, world):
        """A sharever.app world with what this PC knows sooner than the site's list: its start here began or ended."""
        key, status = uuid_key(world.get("worldId")), world.get("status")
        if not key:
            return world
        if key == self.starting_key():
            if status in ("running", "stopping") and not world.get("hostIsThisDevice"):
                return world   # it runs on another PC: the site's word
            return {**world, "siteStatus": status, "status": "starting", "startingHere": True, "startingName": None}
        if status in STARTING and starts_here(world) and self.ended_here(key):
            return {**world, "siteStatus": status, "status": "stopped", "startingHere": False}
        return world

    def stopped_here(self, world, summary):
        """The sharever.app world of one kept on this PC, once it has stopped here: the site's list says it still
        runs or stops here until it is read again, and its row would have no Start."""
        evidence = getattr(self.ctx.hosting, "evidence", None)
        if (summary and summary.get("hostIsThisDevice") and summary.get("status") in ("running", "stopping")
                and getattr(evidence, "process_running", None) is False):
            return {**summary, "siteStatus": summary["status"], "status": "stopped"}
        return summary

    def starts_now(self, world, summary=None):
        """True while a world kept on this PC starts here (``summary``: its sharever.app world, as_now)."""
        if world.key == self.starting_key():
            return True
        evidence = getattr(self.ctx.hosting, "evidence", None)
        if getattr(evidence, "process_running", None) and getattr(evidence, "world", None) == world.key:
            return False   # it runs here already: sharever.app hears in a moment
        return bool(summary and summary.get("status") in STARTING and starts_here(summary))

    def steps_tick(self):
        """The start card's clock; and a start sharever.app never sent here is given up on time, everywhere."""
        self.steps.tick()
        if not self.steps.failed and self.steps.step is not None and self.start_step() is None:
            self.refresh()

    def refresh_steps(self):
        """The start card: from the click on Start until friends can join (views.start_steps)."""
        hosting = self.ctx.hosting
        started = self.web.started_here
        phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
        if self.start_over():
            self.web.started_here = None
        if phase in ("READY", "PLAYING"):
            self.web.start_failure = None
            if hosting is not None:
                hosting.start_failure = None
        self.blocked.set(self.web.blocked)
        # "Getting ready" only once sharever.app accepted the start (started_here), never at the click.
        state = self.start_step()
        if self.web.start_failure is not None and failure_resolved(self.web.start_failure, self.web.worlds):
            self.web.start_failure = None
        failure = self.web.start_failure or (getattr(hosting, "start_failure", None) if state is None else None)
        if isinstance(failure, dict) and not self.web.starting:
            if state is None or failure is self.web.start_failure:
                self.show_start_failure(failure)
                self.steps_timer.stop()
                return
        name = started[0] if started is not None else ""
        if not name and hosting is not None and getattr(hosting, "evidence", None) is not None:
            world = hosting.engine.worlds.get(hosting.evidence.world) if hasattr(hosting, "engine") else None
            name = getattr(world, "title", "") if world is not None else ""
        self.steps.set(f"Starting {name}" if name else "Starting your world", state)
        self.steps.set_stop(self.stop_starting if state is not None and can_stop_start(hosting) else None)
        quiet = state is not None and can_stop_start(hosting) and getattr(hosting, "quiet_start", lambda: False)()
        self.steps.set_shown_retry(self.start_shown if quiet else None)
        if state is None:
            self.steps_timer.stop()
        elif not self.steps_timer.isActive():
            self.steps_timer.start()

    def stop_starting(self):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "stop_starting"):
            return
        if confirm(self.window(), "Cancel this start?", STOP_STARTING, "Cancel start", destructive=True):
            if getattr(self.ctx, "notifier", None) is not None:
                self.ctx.notifier.expect_stop()
            hosting.stop_starting()
            self.refresh_steps()

    def start_shown(self):
        """The quiet hidden start's offer: stop it, and start ARK with its window shown on this PC from now on."""
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "stop_starting"):
            return
        if confirm(self.window(), "Start again with the server window shown?",
                   "Connect stops this start. Press Start again: ARK then starts with its window shown on this "
                   "PC. You can change this in Settings → Hosting.", "Stop and show the window"):
            self.ctx.ui.set(server_window=True)
            if getattr(self.ctx, "notifier", None) is not None:
                self.ctx.notifier.expect_stop()
            hosting.stop_starting()
            self.ctx.toast("Press Start again", "ARK now starts with its window shown on this PC.")
            self.refresh_steps()

    def needs_password(self, world_id):
        """True when the world needs a server password this PC doesn't have (it didn't come with the save)."""
        engine = getattr(getattr(self.ctx, "hosting", None), "engine", None)
        access = getattr(engine, "access", None)
        try:
            return bool(access is not None and access.get(uuid.UUID(str(world_id)).hex).needs_password)
        except (ValueError, TypeError, AttributeError, OSError):
            return False

    def ready_changed(self):
        self.signature = None
        self.refresh()

    def get_ready(self, world):
        if not self.ready_host.begin(world):
            self.ctx.toast("Try again in a moment", "Connect is already getting another world ready.", "info")

    def refresh_ready(self):
        """The Get ready to host card: the steps while it runs, where it stopped when it didn't finish."""
        ready = self.ready_host
        world_id = ready.working()
        shown = world_id or next((key for key, state in ready.states.items() if state.get("state") == "failed"), None)
        state = ready.state(shown) if shown else None
        if state is None:
            if not self.ready_steps.failed:
                self.ready_steps.set("", None)
            else:
                self.ready_steps.widget.hide()
            return
        name = state.get("name") or "the world"
        if state["state"] == "working":
            self.ready_steps.set(f"Getting {name} ready to host", (state["step"], "", None, None))
            return
        if state["state"] == "failed":
            world = next((item for item in self.web.worlds if str(item.get("worldId") or "").lower() == shown), None)

            def retry():
                ready.dismiss(shown)
                if world is not None:
                    self.get_ready(world)

            self.ready_steps.fail(f"{name} isn’t ready to host yet", state["step"], state.get("reason") or "",
                                  retry if world is not None else None, None, close=lambda: ready.dismiss(shown))
            self.ready_steps.retry.setVisible(world is not None)
            return
        self.ready_steps.set("", None)

    def show_start_failure(self, failure):
        """The start card in its failed state: the step it stopped at, why, Try again and Details."""
        name = failure.get("name") or "your world"

        def retry():
            world = failure.get("world") or next((item for item in self.web.worlds if str(item.get("worldId") or "")
                                                  .lower() == str(failure.get("worldId") or "").lower()), None)
            self.web.start_failure = None
            hosting = self.ctx.hosting
            if hosting is not None:
                hosting.start_failure = None
            if world is not None:
                self.web.start(world)
            self.refresh_steps()

        def details():
            from .start_steps import STEPS
            step = STEPS[max(0, min(len(STEPS) - 1, int(failure.get("step") or 0)))][0]
            when = time.strftime("%H:%M", time.localtime(failure.get("at") or time.time()))
            Dialog(self.window(), f"Starting {name} didn’t finish",
                   f"It stopped at “{step}” at {when}." + "\n\n" + (failure.get("reason") or "") + "\n\nThe save on this PC "
                   "stays as it was: Connect keeps the one it replaces as a backup. Try again starts from the "
                   "beginning; steps already done go quickly.", confirm="Close", cancel=None).exec()

        def close():
            self.web.start_failure = None
            hosting = self.ctx.hosting
            if hosting is not None:
                hosting.start_failure = None
            self.steps.set("", None)
            self.refresh_steps()

        # The card names mods by name; the Workshop number stays in Details. A start never changes the save.
        # Every result card closes (0.4.8: this one stayed with no way to close it).
        self.steps.fail(f"Starting {name} didn’t finish", int(failure.get("step") or 0),
                        named_reason(self.ctx, failure.get("reason") or ""), retry, details, close=close, safe=True)

    def web_rows(self, local_keys):
        """sharever.app worlds this PC doesn't keep, in the site's order."""
        if not self.web.available:
            return ()
        return tuple(world for world in self.web.worlds
                     if uuid_key(world.get("worldId")) not in local_keys)

    def refresh(self, *_):
        ctx = self.ctx
        hosting = ctx.hosting
        self.refresh_steps()
        self.refresh_ready()
        worlds = tuple(hosting.worlds) if hosting is not None else ()
        worlds += tuple(getattr(hosting, "web_worlds", ()) or ()) if hosting is not None else ()
        web_rows = tuple(self.as_now(world) for world in self.web_rows({world.key for world in worlds}))
        evidence = hosting.evidence if hosting is not None else None
        current = evidence.world if evidence is not None and evidence.process_running else None
        reason = self.blocked_reason()
        crew = getattr(ctx, "crew", None)
        pulling = getattr(crew, "pulling", None) if crew is not None else None
        web = self.web.available
        signature = (tuple((w.key, w.title, w.map, w.has_verified_save, w.allow_steam_family_sharing, w.studio,
                            w.managed_epoch, deleted_on_web(ctx, w)) for w in worlds),
                     current, evidence.phase if evidence else None, reason,
                     web_requests(ctx), tuple(sorted(self.requested)), web, steady(self.web.worlds),
                     tuple(sorted(self.web.starting)), pulling[0] if pulling else None,
                     host_blocked_reason(ctx) if web else "",
                     self.starting_key(), steady(self.as_now(world) for world in self.web.worlds),
                     self.joinable_signature(web), self.mod_counts(web))
        prep = ctx.preparation
        self.reload.setVisible(web)
        # Refresh stays as it is while a load runs (a second press waits for it): no greying on every sync.
        if self.web.loading:
            if not self.sync_delay.isActive() and not self.sync_note.isVisible():
                self.sync_delay.start()
        else:
            self.sync_delay.stop()
            self.sync_note.hide()
        self.web_note.setText(self.web.error)
        self.web_note.setVisible(web and bool(self.web.error))
        if prep is not None:
            if prep.busy:
                self.files_text.setText("Downloading ARK server files…")
                self.files_action.setText("View progress")
            else:
                self.files_text.setText("To host, this PC needs the ARK server files once. About 36 GB, usually 10–15 minutes.")
                self.files_action.setText("Get this PC ready")
            self.files.setVisible(not prep.ready or prep.busy)
        else:
            self.files.hide()
        self.empty_text.setText(
            "Pick a map, give it a name, and play with your friends. It takes about a minute."
            if prep is None or prep.ready else
            "Download the ARK server files first (about 36 GB). Then start a world and invite your friends.")
        first_load = (web and (self.web.loading or not self.web.loaded_at) and not self.web.worlds
                      and not self.web.error)
        # Linked, and the site takes the full list, but the heartbeat that turns it on is still on its way:
        # placeholder rows, not the older friends' list for a second (0.4.8).
        session = getattr(getattr(ctx, "device", None), "session", None)
        waiting = callable(getattr(session, "parity_pending", None)) and session.parity_pending() is True
        first_load = first_load or (waiting and not web)
        if self.friends is not None:
            # The Friends' worlds card is that tab's empty state now (Mossort review): apply_group_state.
            self.friends.refresh()
            if self.isVisible():
                self.friends.ask()   # the rows' Join buttons (and that tab) need the joinable list too
        shown = bool(worlds or web_rows)
        self.list_card.setVisible(shown)
        self.skeleton.setVisible(bool(first_load))   # also under this PC's own worlds: the web rows come next
        self.empty.setVisible(not shown and not first_load and not self.web.loading and self.group == "all")
        self.apply_group_state()
        self.refresh_deleted(tuple(w.key for w in worlds), reason)
        self.prune_pictures(worlds, web)
        self.refresh_crew()
        mods = getattr(ctx, "client_mods", None)
        if mods is not None and web:
            # Worlds this PC keeps or hosts: their server mods can be fetched before the first Start.
            hosted = {web_world_id(w) for w in worlds if w.studio and web_world_id(w)}
            hosted |= {w.get("worldId") for w in self.web.worlds if w.get("hostIsThisDevice")}
            from ..client_mods_qt import world_stamp
            mods.track([(w.get("worldId"), w.get("name") or "This world", world_stamp(w)) for w in self.web.worlds
                        if (w.get("modsCount") or 0) > 0 or w.get("worldId") in getattr(mods, "lists", {})], hosted)
            # Mods part E hook: the server mods of the worlds this PC hosts update between sessions (board 18)
            from ..host_updates_qt import HostUpdates
            HostUpdates.attach(ctx).track(self.web.worlds)
        for update in [u for u in getattr(self, "live_updates", ()) if getattr(u, "sentence", False)]:
            try:
                update()   # players and the last save change without a new row
            except RuntimeError:
                pass
        if signature == self.signature:
            return
        if self.signature is None and not getattr(self, "keep_rows", False):
            # Something no signature holds changed (a ready-to-host copy, a filter, access settings): every row
            # is built again. Otherwise only the rows whose world changed are (rebuild_rows).
            self.row_cache, self.row_order = {}, None
        self.keep_rows = False
        self.signature = signature
        self.rebuild_rows(ctx, worlds, web_rows, web, current, reason)

    def change_picture(self, key, anchor):
        """The world picture picker under the world's picture (round 2, step 9)."""
        from .picture_picker import open_picker
        return open_picker(self.window(), key, anchor)

    def prune_pictures(self, worlds, web):
        """Forget the pictures of worlds that are gone, once the site's list has loaded without an error."""
        pictures = getattr(self.window(), "pictures", None)
        if pictures is None or not web or self.web.loading or not self.web.loaded_at or self.web.error:
            return
        pictures.prune([w.key for w in worlds] + [w.get("worldId") for w in self.web.worlds])

    def join_running(self):
        hosting = self.ctx.hosting
        from .mods import join_own
        if hosting is not None and not join_own(self.ctx):
            return
        self.ctx.open_view(HOSTING)

    def show_group(self, key):
        """Show only one kind of world (All · Your worlds · Crew worlds · Friends’ worlds)."""
        self.group = key
        self.signature = None
        self.refresh()

    def _groups(self, worlds, web_rows, summaries):
        """The rows' groups, and the filter bar: only when the list has more than one kind of world."""
        kinds = [world_group(summaries.get(web_world_id(world) or "")) for world in worlds]
        kinds += [world_group(world) for world in web_rows]
        # Mossort review: the four tabs stay, an empty one says so (Friends' worlds shows its card).
        self.kinds = kinds
        self.group_bar.setVisible(bool(kinds) or getattr(self, "friends", None) is not None)
        for key, chip in self.group_buttons.items():
            count = len(kinds) if key == "all" else kinds.count(key)
            chip.setText(dict(GROUPS)[key] + (f" · {count}" if count else ""))
        if self.eyebrow is not None:
            self.eyebrow.setText(f"{len(kinds)} WORLD{'' if len(kinds) == 1 else 'S'}" if kinds else "YOUR WORLDS")
        self.group_tabs.select(self.group)
        self.apply_group_state()
        return kinds

    def apply_group_state(self):
        """What the chosen tab shows when it has no worlds: one sentence, or the Friends' worlds card."""
        kinds = getattr(self, "kinds", [])
        empty = self.group != "all" and kinds.count(self.group) == 0
        friends = getattr(self, "friends", None)
        friends_card = empty and self.group == "friends" and friends is not None
        self.group_empty.setText(GROUP_EMPTY.get(self.group, ""))
        self.group_empty.setVisible(empty and not friends_card)
        if friends is not None:
            friends.setVisible(friends_card)
        if empty:
            self.list_card.hide()

    def rebuild_rows(self, ctx, worlds, web_rows, web, current, reason):
        """Lay the rows out again, building only those whose world changed (redesign phase 2: a sync or one
        world's start rebuilt all of them before, 80 ms for ten worlds). A row is kept by its world's key while
        what it shows is the same: its world, its sharever.app summary, its mod count and whether it can be
        joined, under the same page-wide state (what runs here, the phase, why hosting is blocked …)."""
        word = ctx.view.status()[:2] if ctx.view is not None else ("Stopped", "neutral")
        summaries = {key: self.as_now(world) for key, world in self.web.by_id().items()} if web else {}
        kinds = self._groups(worlds, web_rows, summaries)
        wanted = [self.group in ("all", kind) for kind in kinds]
        shared = (word, current, reason, web, tuple(self.signature[i] for i in PAGE_WIDE) if self.signature else None,
                  bool(getattr(ctx.hosting, "joining", False)) if web else False)
        counts = getattr(getattr(ctx, "client_mods", None), "count", None)
        count = (lambda world_id: counts(world_id) if world_id and web and callable(counts) else None)
        plans = []
        for world, keep in zip(worlds, wanted):
            if keep:
                world_id = web_world_id(world)
                summary = self.stopped_here(world, summaries.get(world_id or ""))
                own = ((world.key, world.title, world.map, world.has_verified_save, world.allow_steam_family_sharing,
                        world.studio, world.managed_epoch, deleted_on_web(ctx, world)),
                       steady([summary]) if summary else None, count(world_id), self.can_join(world_id, web),
                       self.starts_now(world, summary))
                plans.append((("here", world.key), own, lambda w=world, s=summary: self.world_row(
                    w, w.key == current, word, reason, s)))
        for world, keep in zip(web_rows, wanted[len(worlds):]):
            if keep:
                world_id = world.get("worldId")
                own = (steady([world]), count(world_id), self.can_join(world_id, web))
                plans.append((("web", world_id), own, lambda w=world: self.web_row(w)))

        cache = getattr(self, "row_cache", {})
        self.mod_lines, self.live_updates = {}, []
        self.rows_built = 0
        built = {}
        for key, own, build in plans:
            signature = (shared, own)
            entry = cache.get(key)
            if entry is None or entry[0] != signature:
                mods_before, updates_before = dict(self.mod_lines), len(self.live_updates)
                widget = build()
                entry = (signature, widget,
                         {k: v for k, v in self.mod_lines.items() if k not in mods_before},
                         self.live_updates[updates_before:])
                self.rows_built += 1
            else:
                self.mod_lines.update(entry[2])
                self.live_updates.extend(entry[3])
            built[key] = entry
        order = [key for key, _, _ in plans]
        same = order == getattr(self, "row_order", None) and self.list_layout.count() == len(order)
        if same and not self.rows_built:
            self.row_cache, self.row_order = built, order
            self.update_inspector()
            return   # nothing on the list changed: not even a repaint
        # Rows change with painting paused, so a Refresh never shows a half-built or empty list.
        self.setUpdatesEnabled(False)
        try:
            self.place_rows(cache, built, order, same)
            self.row_cache, self.row_order = built, order
            self.update_inspector()
        finally:
            self.setUpdatesEnabled(True)
        self.follow_page()

    def follow_page(self):
        """An open world page whose card was just built again takes the new one now (a sharever.app sync renamed
        the world, or its button turned from Start to Join). It used to wait for hosting's next change, which no
        longer comes on every poll."""
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        try:
            page = views[HOSTING] if views else None
        except (IndexError, KeyError, TypeError):
            return
        follow = getattr(page, "follow_card", None)
        if callable(follow):
            try:
                follow()
            except Exception:   # noqa: BLE001 - the page follows at its next sync instead
                log.exception("The world page couldn’t follow its card")

    def place_rows(self, cache, built, order, same):
        if same:
            # Same worlds in the same order: swap in only the rows that changed, the layout stays as it is.
            for key in order:
                old, new = cache[key][1], built[key][1]
                if old is not new:
                    self.list_layout.replaceWidget(old, new)
                    old.hide()
                    old.deleteLater()
        else:
            kept = {id(entry[1]) for entry in built.values()}
            while self.list_layout.count():   # take everything out; kept cards go back in their new place
                widget = self.list_layout.takeAt(0).widget()
                if widget is not None and id(widget) not in kept:
                    widget.hide()   # a dropped card: gone at once, not after the next paint
                    widget.deleteLater()
            columns = self.columns_shown = self.grid_columns()
            for index in range(4):
                self.list_layout.setColumnStretch(index, 1 if index < columns else 0)
            for index, key in enumerate(order):   # cards of a line share its height (Mossort review)
                self.list_layout.addWidget(built[key][1], index // columns, index % columns)
        for entry in built.values():
            entry[1].show()
        self.card_sizer.later()

    def running_line(self, words):
        """The world running here as a sentence under its name ("Running on this PC · 3 players · saved
        2 min ago"); it changes in place with every refresh, the row stays."""
        view = getattr(self.ctx, "view", None)
        if view is None or not hasattr(view, "sentence"):
            return
        line = label(view.sentence(), "small", wrap=True)
        line.setProperty("running", True)
        words.addWidget(line)

        def update():
            text = view.sentence()
            if text != line.text():
                line.setText(text)
            line.setVisible(bool(text))

        update()
        update.sentence = True   # refresh calls these too (cheap: no disk, no network)
        self.__dict__.setdefault("live_updates", []).append(update)

    @staticmethod
    def say_why(words, action):
        """Never a dead button without its reason: a row whose Start / Join is off says why under its name
        (its tip, or the reason the button carries), unless the row already says exactly that."""
        if action.isEnabled():
            return
        why = action.property("why") or tip_words(action.toolTip())   # its words, never the escaped tip
        if not why:
            return
        shown = [words.itemAt(i).widget() for i in range(words.count())]
        if any(isinstance(item, QLabel) and QLabel.text(item) == why for item in shown):
            return
        line = label(why, "small", wrap=True)
        line.setProperty("why", True)
        words.addWidget(line)

    @staticmethod
    def style_action(action):
        """Rows' Start / Join colour (ROW_ACTIONS): crimson on every row, or quiet until hovered."""
        if action.text().startswith("Join"):
            return   # a running world's Join stays the accent button (Mossort review)
        if ROW_ACTIONS == "quiet" and action.property("kind") == "primary":
            action.setProperty("kind", "secondary")
            repolish(action)

    # Inspector (wide window) -------------------------------------------------------------------
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.recheck_columns()
        QTimer.singleShot(0, self, self.recheck_columns)   # the list's own width settles after the page's

    def recheck_columns(self):
        columns = self.grid_columns()
        if columns != getattr(self, "columns_shown", None) and getattr(self, "row_order", None):
            self.place_rows(self.row_cache, self.row_cache, self.row_order, False)

    def grid_columns(self):
        """Cards per line: three from the default 1360 up, four once a big screen's roomy column passes 1500
        (build13), two in a small window, one when narrow."""
        width = self.list_card.width() if self.list_card.width() > 100 else self.width() - 96
        return 4 if width >= 1500 else 3 if width >= 900 else 2 if width >= 600 else 1

    def rows_by_key(self):
        rows = {}
        for index in range(self.list_layout.count()):
            widget = self.list_layout.itemAt(index).widget()
            if getattr(widget, "key", None) is not None:
                rows[widget.key] = widget
        return rows

    def open_create(self):
        """New world, unless the account already has the most worlds it can have (50)."""
        from .create_world import FULL_TEXT, WORLDS_LIMIT
        from .common import NEW_WORLD
        owned = [w for w in getattr(self.web, "worlds", ()) or () if w.get("role") in ("owner", None)]
        if len(owned) >= WORLDS_LIMIT:
            self.ctx.toast("No room for another world", FULL_TEXT, "warning")
            return
        window = getattr(self.ctx, "window", None)
        views = getattr(window, "views", None)
        if views and len(views) > NEW_WORLD and hasattr(views[NEW_WORLD], "start"):
            views[NEW_WORLD].start()
        self.ctx.open_view(NEW_WORLD)

    def select(self, key):
        """Open a world's page (Mossort step 4): its Overview, Saves and, for the world running here, Live."""
        rows = self.rows_by_key()
        if isinstance(key, str):   # from a card's property: its repr
            key = next((k for k in rows if repr(k) == key), None)
        if key is None or key not in rows:
            return
        window = getattr(self.ctx, "window", None)
        views = getattr(window, "views", None)
        if not views or not hasattr(views[HOSTING], "show_world"):
            return
        views[HOSTING].show_world(key, rows[key])
        self.ctx.open_view(HOSTING)

    def prepare_page(self, key):
        """Fill the world page for the card under the pointer ahead (RowClicks)."""
        rows = self.rows_by_key()
        key = next((k for k in rows if repr(k) == key), None) if isinstance(key, str) else key
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        if key is None or key not in rows or not views or not hasattr(views[HOSTING], "prepare_world"):
            return
        try:
            views[HOSTING].prepare_world(key, rows[key])
        except Exception:   # noqa: BLE001 - filling ahead never breaks the page; the click fills it as before
            log.exception("A world page couldn’t be prepared ahead")

    def update_inspector(self):
        """The world page (world_page.WorldPage) shows a world's details now: nothing beside the grid."""
        self.inspector.hide()
        return
        rows = self.rows_by_key() if self.wide else {}
        self.inspector.setVisible(bool(rows))
        if not rows:
            self.inspected = None
            return
        if self.selected not in rows:
            self.selected = next(iter(rows))
        row = rows[self.selected]
        for key, widget in rows.items():
            selected = key == self.selected
            if widget.line.property("selected") != selected:
                widget.line.setProperty("selected", selected)
                repolish(widget.line)
        if self.inspected == (self.selected, id(row)):
            return
        self.inspected = (self.selected, id(row))
        clear_layout(self.inspector_layout)
        title, map_id, status = getattr(row, "inspect", ("", "", ""))
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addWidget(map_badge(map_id, 52, world=getattr(row, "key", None)))
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(label(title, "section", wrap=True))
        place = map_name(map_id)
        if place and place != title:
            words.addWidget(OneLine(place, "muted"))
        top.addLayout(words, 1)
        self.inspector_layout.addLayout(top)
        if status:
            self.inspector_layout.addWidget(label(status, "small", wrap=True))
        self.inspector_layout.addWidget(divider())
        try:
            row.build_details(self.inspector_layout)
        except Exception:   # noqa: BLE001 - the details of one world never break the page
            log.exception("World details couldn’t be shown")
            self.inspector_layout.addWidget(label("Couldn’t show this world’s details. Refresh to try again.",
                                                  "small", wrap=True))

    def can_join(self, world_id, web):
        if not web or not world_id:
            return None
        try:
            return bool(joinable(self.ctx, world_id))
        except Exception:   # noqa: BLE001 - a probe never breaks the list
            return None

    def refresh_mods(self):
        for line in self.mod_lines.values():
            line.refresh()
        if self.signature is not None and self.signature[-1] != self.mod_counts(True):
            self.refresh()   # a world's mod count changed: its row says so now

    def mod_counts(self, web):
        """How many mods each listed world has, as worlds/get last read them (rows show it)."""
        read = getattr(getattr(self.ctx, "client_mods", None), "count", None)
        if not web or not callable(read):
            return ()
        return tuple(read(w.get("worldId")) for w in self.web.worlds)

    def mods_line(self, world_id, name, hosted=False):
        """The mods lines under a world's row (hidden until its mods are known): playing here, and with
        ``hosted``, the server's mods too."""
        if not world_id or getattr(self.ctx, "client_mods", None) is None:
            return None
        holder = QWidget()
        lines = QVBoxLayout(holder)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(2)
        if getattr(self.ctx.client_mods, "sync", None) is not None:
            # Mods part D hook: Smart Mod Sync's card states (board 17), against what the world's host runs.
            from .mods_ready import ReadyLine
            key = str(world_id).lower()
            line = ReadyLine(self.ctx, world_id, name, lambda: next(
                (item for item in self.web.worlds if str(item.get("worldId") or "").lower() == key), None))
            line.fit = getattr(getattr(self, "card_sizer", None), "later", None)   # equal cards follow it
        else:
            line = ModsLine(self.ctx, world_id, name)
        lines.addWidget(line)
        self.mod_lines[world_id] = line
        if hosted:
            server = ServerLine(self.ctx, world_id, name)
            lines.addWidget(server)
            self.mod_lines[("server", world_id)] = server
        return holder

    def reread_mods(self):
        """Refresh reads every world's mods again too (0.4.9: a new mod showed only up to 5 minutes later)."""
        forget = getattr(getattr(self.ctx, "client_mods", None), "forget", None)
        if callable(forget):
            forget()
        return None

    def joinable_signature(self, web):
        """Which listed worlds can be joined right now, and whether a join is already on its way."""
        if not web:
            return ()
        running = [w.get("worldId") for w in self.web.worlds
                   if w.get("status") == "running" and not w.get("hostIsThisDevice")]
        return (tuple(bool(joinable(self.ctx, world_id)) for world_id in running),
                bool(getattr(self.ctx.hosting, "joining", False)))

    def refresh_crew(self):
        crew = getattr(self.ctx, "crew", None)
        try:
            copies = crew.copies() if crew is not None and crew.available and not self.web.available else []
        except Exception:   # a copy being written right now: next refresh
            copies = []
        starting = crew.starting if crew is not None else None
        pulling = getattr(crew, "pulling", None) if crew is not None else None
        signature = (tuple(copies), starting, pulling, self.ctx.hosting is not None and self.ctx.hosting.busy)
        if signature == self.crew_signature:
            return
        self.crew_signature = signature
        while self.crew_rows.count():
            item = self.crew_rows.takeAt(0)
            if item.widget():
                item.widget().hide()   # gone at once, not after the next paint
                item.widget().deleteLater()
        for copy in copies[:10]:
            line = QWidget()
            layout = QHBoxLayout(line)
            layout.setContentsMargins(0, 10, 0, 4)
            layout.setSpacing(14)
            layout.addWidget(map_badge(copy.map, 36))
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(OneLine(copy.title, "row-title"))
            when = saved_text(copy.saved_at)
            words.addWidget(label(" · ".join(part for part in (map_name(copy.map) if copy.map else "",
                                                                f"Your copy is {when}" if when else "Copy kept here")
                                             if part), "small"))
            layout.addLayout(words, 1)
            waiting = starting == copy.world_id
            action = button(pull_text(pulling) if waiting and pulling and pulling[0] == copy.world_id
                            else "Starting…" if waiting else "Start here",
                            lambda checked=False, c=copy: self.start_here(c), "primary", "Play")
            action.setEnabled(starting is None)
            action.setAccessibleName(f"Start {copy.title} here")
            action.setToolTip(plain_tip(f"Continue {copy.title} on this PC from your copy. Your crew can join as "
                                        "soon as it’s running."))
            layout.addWidget(action)
            self.crew_rows.addWidget(line)
        self.crew_card.setVisible(bool(copies))

    def start_here(self, copy, continue_from_last=False):
        crew = getattr(self.ctx, "crew", None)
        if crew is None:
            return
        if not continue_from_last and not confirm(
                self.window(), f"Start {copy.title} here?",
                "This PC will host it from your copy of the latest save, and your crew can join as soon as "
                "it’s running. If someone in your crew is already hosting it, sharever.app tells you and nothing "
                "changes.",
                "Start here"):
            return

        def done(epoch, error, code):
            self.crew_signature = None
            if error is None:
                self.ctx.toast(f"Starting {copy.title} here", "sharever.app is getting this PC ready. You’ll "
                               "see it on Hosting once it’s running.", "success")
            elif code == "needs_latest_save" and not continue_from_last:
                when = saved_text(copy.saved_at).removeprefix("from ") or "your copy"
                if confirm(self.window(), "Your copy isn’t the newest save",
                           f"{error} If the host’s PC has been off for a while, you can continue from your copy "
                           f"instead. Progress after {when} may be lost if the old host comes back online.",
                           "Continue from my copy"):
                    self.start_here(copy, continue_from_last=True)
            elif code == "stuck_unconfirmed" and not continue_from_last:
                # 2.13: the last host's final save never came. Continue from the last save sharever.app knows,
                # or wait for that PC (Not now).
                if confirm(self.window(), "The last save hasn’t arrived",
                           f"{error} Continue from the last save sharever.app knows, or wait for that PC to come "
                           "online. Anything played after that save is lost if you continue now.",
                           "Continue from last save"):
                    self.start_here(copy, continue_from_last=True)
            else:
                self.ctx.toast(f"Couldn’t start {copy.title} here", error, "error")
            self.refresh()

        crew.start_here(copy.world_id, done, continue_from_last=continue_from_last)
        self.crew_signature = None
        self.refresh_crew()
        if getattr(crew, "starting", None) is not None:
            self.crew_timer.start()

    def crew_tick(self):
        """While Start here runs (the latest save may be on its way from a crew PC), show its progress: the
        words change in place; the rows are rebuilt only when something else changed (0.4.9: a full rebuild
        twice a second made the app flicker and swallow clicks for the whole download)."""
        crew = getattr(self.ctx, "crew", None)
        self.refresh()
        self.update_words()
        if crew is None or (crew.starting is None and not self.web.fetching):
            self.crew_timer.stop()

    def update_words(self):
        """Put the rows' newest progress and time words in place, without building any row again."""
        for update in tuple(getattr(self, "live_updates", ())):
            try:
                update()
            except RuntimeError:   # its row was just replaced
                pass

    def get_latest(self, world):
        if self.web.get_latest(world, done=self.crew_tick):
            self.crew_timer.start()

    def web_button(self, summary):
        """Start / Stop for a world on sharever.app, with the crew pull's progress on it."""
        if summary.get("worldId") in self.web.starting:   # on its way to sharever.app: its button says so itself
            summary = self.web.by_id().get(str(summary["worldId"]).lower(), summary)
        action = self.web.play_button(summary)
        if action is None:
            return None
        crew = getattr(self.ctx, "crew", None)
        pulling = getattr(crew, "pulling", None) if crew is not None else None
        world_id = str(summary.get("worldId") or "").lower()
        if pulling and str(pulling[0]).lower() == world_id and world_id in self.web.starting:
            action.setText(pull_text(pulling))
            action.setToolTip(plain_tip(pull_tip(summary.get("hostName"))))

            def update(action=action, world_id=world_id):
                now = getattr(crew, "pulling", None)
                if now and str(now[0]).lower() == world_id and action.text() != pull_text(now):
                    action.setText(pull_text(now))

            self.__dict__.setdefault("live_updates", []).append(update)
        if world_id in self.web.starting and crew is not None and getattr(crew, "starting", None):
            self.crew_timer.start()
        return action

    def expandable(self, key, line, layout, build):
        """Make a world's row a card of the grid (Mossort step 4): a picture band, its name with a state tag,
        two short lines, one main button and "…". A click on the card opens the world's page, where
        ``build(layout)`` fills Overview: nothing folds out under a card any more."""
        holder = QWidget()
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(line)
        outer.addStretch(1)   # a taller cell leaves room under the card, never a band above it (build22 shot 19)
        box = line.layout()
        box.setDirection(QBoxLayout.Direction.TopToBottom)
        box.setContentsMargins(0, 0, 0, 18)
        box.setSpacing(12)
        band = box.itemAt(0).widget() if box.count() else None
        if isinstance(band, Emblem):
            band.band = True
            band.radius = 16
            band.art_size = 84   # the chosen emblem big and centred in the band (round 2, step 9)
            band.band_follows_width = True   # its height follows its width (the picture's own shape)
            band.setMinimumSize(0, 0)
            band.setMaximumSize(16777215, 16777215)
            policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            policy.setHeightForWidth(True)
            band.setSizePolicy(policy)
        words = box.itemAt(1).layout() if box.count() > 1 else None
        if words is not None:
            words.setContentsMargins(20, 0, 20, 0)
        layout.setContentsMargins(20, 0, 20, 0)
        tag = next((layout.itemAt(i).widget() for i in range(layout.count())
                    if isinstance(layout.itemAt(i).widget(), Pill)), None)
        if tag is not None and tag.text.text() == "Hosting":
            tag.text.setText("Running")   # the plan's state names: Running, Stopped, Starting …
        if tag is not None:
            tag.setProperty("card", True)   # the board's bordered pill (design review 15)
            tag.dot.setVisible(tag.property("tone") != "neutral")
            repolish(tag)
            repolish(tag.text)
        if tag is not None and words is not None:
            layout.removeWidget(tag)
            top = QHBoxLayout()
            top.setSpacing(10)
            name = words.itemAt(0).widget() if words.count() else None
            if name is not None:
                words.removeWidget(name)
                top.addWidget(name, 1, Qt.AlignmentFlag.AlignVCenter)   # centred on the tag
            top.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
            words.insertLayout(0, top)
        if words is not None:
            # build12 (the owner): a card with fewer lines (no save line) spread its name and map down the spare
            # height, so names stood lower than their tag and than the next card's. The words keep to the top.
            words.addStretch(1)
            if name is not None:
                line.tag_fit = TagFit(line, name, tag, top, words)
        more = getattr(line.menu, "trigger", None) if getattr(line, "menu", None) is not None else None
        action = None
        if more is not None:
            layout.removeWidget(more)
            more.setText("")
            more.setIcon(icon("More", "secondary", 16))
            more.setToolTip("More")
            more.setProperty("kind", "ghost")
            more.setStyleSheet("QPushButton::menu-indicator { width: 0; image: none; } "
                               "QPushButton { padding: 0; min-width: 30px; max-width: 30px; min-height: 30px; "
                               "max-height: 30px; }")   # 32 with its border
            more.setFixedSize(32, 32)   # a square: its dots sit at the card's right edge, under the tag
        for index in range(layout.count()):
            widget = layout.itemAt(index).widget()
            if isinstance(widget, QPushButton):
                action = widget
        if action is not None:   # a compact main button on the left, "…" on the right (Mossort review)
            action.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            layout.setStretchFactor(action, 0)
        layout.addStretch(1)
        if more is not None:
            layout.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
            # The square reaches 10 px into the card's margin, so its dots end where the tag above ends.
            layout.setContentsMargins(20, 0, 10, 0)
        if CARD_BUTTONS:
            for index in range(box.count()):   # the button line sits at the card's foot, however tall the card is
                if box.itemAt(index).layout() is layout:
                    box.insertStretch(index, 1)
                    break
        else:
            # build13 feedback: a card is its picture, name, state and a line; the whole card opens the world's
            # page, where Start and the world's menu are. The buttons stay as the page's source, unseen.
            for control in (action, more):
                if control is not None:
                    control.setVisible(False)
                    control.setProperty("cardHidden", True)
        line.installEventFilter(self.row_clicks)
        line.setObjectName("worldCard")
        HoverFill(line)   # its fill fades on hover; the border and size never change
        line.setCursor(Qt.CursorShape.PointingHandCursor)
        line.setProperty("rowKey", repr(key))
        line.setToolTip("Open this world’s page")
        holder.menu = getattr(line, "menu", None)
        holder.key, holder.build_details, holder.line = key, build, line
        holder.tag, holder.action = tag, action
        holder.saves = []
        return holder

    def web_details(self, world, panel):
        """Overview of a sharever.app world (round 2): four quick facts, then folding cards with a summary."""
        status = status_text(world)
        word = status.split(" · ")[0].split(" on ")[0] or "Unknown"
        host = world.get("hostName") or "" if world.get("status") in ("running", "stopping") else ""
        count = world.get("modsCount") or 0
        limit = world.get("maxPlayers")
        role = role_text(world, getattr(getattr(getattr(self.ctx, "social", None), "session", None),
                                        "host_opt_out", None))
        crew = getattr(self.ctx, "crew", None)
        try:
            save = crew.status(str(world.get("worldId") or "").lower()) if crew is not None and world.get("crewName") \
                else ""
        except Exception:   # noqa: BLE001 - a copy being written right now
            save = ""
        save_parts = save.split(" · ", 1) if save else []
        page = world_page_of(panel)
        world_id = str(world.get("worldId") or "").lower()
        panel.addLayout(quick_facts((
            # Worlds step 1: "Right now" in the state model's words, as the page's header says it.
            ("power", "Right now", *right_now_words(world), *tab_tile(page, "live", "See it live")),
            ("save", "Latest save", save_parts[0] if save_parts else "With the host",
             save_parts[1] if len(save_parts) > 1 else "Saves travel with the world",
             *(save_tile(self, page, world_id, world.get("name") or "this world") if world.get("crewName")
               else tab_tile(page, "saves", "See this world’s saves"))),
            ("users", "People", role, f"Up to {limit} players" if limit else "Game’s player limit",
             *tab_tile(page, "people", "See who can play")),
            ("puzzle", "Mods", str(count) if count else "None", "From sharever.app" if count else "Runs without mods",
             *tab_tile(page, "mods", "See this world’s mods")),
        )))
        place = map_name(world.get("mapId") or "")
        password = "On" if world.get("passwordProtected") else "Off"
        about = FoldCard("info", "About this world", about_summary(
            (place, f"password {password.lower()}", f"{count} mod{'' if count == 1 else 's'}" if count else "")),
            rows=[facts_pairs([("Map", place), ("Crew", world.get("crewName") or ""), ("Password", password),
                               ("Most players", str(limit) if limit else "Game default"), ("You are", role),
                               ("Host", host)])], expanded=True)
        panel.addWidget(about)
        if world.get("worldId") and getattr(self.ctx, "client_mods", None) is not None:
            panel.addWidget(self.mods_fold(world.get("worldId"), world.get("name") or "this world"))
        pass   # no "On sharever.app: Settings · Mods · Members · Backups" links (build12)

    def mods_fold(self, world_id, name, local_mods=None):
        """The Mods card: closed, its header saying how many are ready and when they were checked, with
        Check mods now before the chevron (a click on it never folds the card)."""
        if local_mods is not None:   # a world of this PC: its mods in load order, nothing to check
            body = QWidget()
            lines = QVBoxLayout(body)
            lines.setContentsMargins(16, 8, 16, 8)
            lines.setSpacing(6)
            if local_mods:
                mod_links(lines, local_mods)
            else:
                lines.addWidget(label("This world runs without mods.", "small", wrap=True))
            count = len(local_mods)
            return FoldCard("puzzle", "Mods", f"{count} mod{'' if count == 1 else 's'} · in load order"
                            if count else "No mods", rows=[body])
        from .mods import ModsPanel
        mods = ModsPanel(self.ctx, world_id, name, embedded=True)
        check = button("Check mods now", mods.check_now, "secondary", "Refresh")
        check.setToolTip(mods.check.toolTip())
        fold = FoldCard("puzzle", "Mods", mods.summary, rows=[mods], extra=check)
        mods.summary_changed.connect(fold.set_summary)
        fold.panel, fold.check = mods, check
        return fold

    def local_details(self, world, panel):
        """Overview of a world kept on this PC (round 2): four quick facts, About this world (open), This world
        on this PC and Mods (closed), then the sharever.app links."""
        hosting = self.ctx.hosting
        facts = hosting.world_facts(world) if hosting is not None and hasattr(hosting, "world_facts") else {}
        try:
            access = hosting.world_access(world) if hosting is not None and hasattr(hosting, "world_access") else None
        except ValueError:
            access = None
        mods = self.world_mods(world)
        style = self.play_style(world)
        lines = dict(details_lines(world, facts, access, style, mods, web_limit=web_limit(hosting, world)))
        view = getattr(self.ctx, "view", None)
        evidence = getattr(view, "evidence", None)
        running = bool(evidence is not None and getattr(evidence, "process_running", False)
                       and getattr(evidence, "world", None) == world.key)
        summary = self.web.by_id().get(web_world_id(world) or "")
        starting = self.starts_now(world, self.as_now(summary) if summary else None)
        saved = facts.get("saved")
        backups = facts.get("backups", 0) or 0
        limit = lines.get("Most players", "Unknown")
        playing = getattr(evidence, "players", None) if running else None
        page = world_page_of(panel)
        panel.addLayout(quick_facts((
            ("power", "Right now", "Starting" if starting else "Running on this PC" if running else "Not running",
             STARTING_HERE if starting else "On this PC" + running_since(getattr(evidence, "started_at", None))[len("Running"):] if running
             else "Start it when you want to play.", *(tab_tile(page, "live", "See it live") if running
                                                      else (None, ""))),
            ("save", "Latest save", when_text(saved).capitalize() if saved else "No save yet",
             f"On this PC · {backups_word(backups)}", *tab_tile(page, "saves", "See this world’s backups")),
            ("users", "People", ("Nobody playing" if playing == 0 else f"{playing} playing") if playing is not None
             else ("Running" if running else "Nobody playing"),
             f"Up to {limit} at once" if limit.isdigit() else limit if limit not in UNKNOWN else "",
             *tab_tile(page, "people", "See who can play")),
            ("puzzle", "Mods", str(len(mods)) if mods else "None", "In load order" if mods else "Runs without mods",
             *tab_tile(page, "mods", "See this world’s mods")),
        )))
        play = lines.get("Play", "")
        mode = "PvE" if play.startswith("PvE") else "PvP" if play.startswith("PvP") else ""
        password = lines.get("Password", "Unknown")
        about = FoldCard("info", "About this world", about_summary(
            (lines.get("Map"), mode, f"password {password.lower()}" if password not in UNKNOWN else "",
             lines.get("Size on disk"))),
            rows=[facts_pairs([("Map", lines.get("Map", "")), ("Play style", play), ("Password", password),
                               ("Created", lines.get("Created", "")), ("Most players", limit),
                               ("Size on disk", lines.get("Size on disk", ""))])], expanded=True)
        panel.addWidget(about)
        panel.addWidget(self.this_pc_fold(world, backups))
        if world.studio and web_world_id(world) and getattr(self.ctx, "client_mods", None) is not None:
            panel.addWidget(self.mods_fold(web_world_id(world), world.title))   # are its mods ready on this PC
        # A world of this PC only: its mods are on the Mods tab (build13: Overview with relevant data only).
        if world.studio and not deleted_on_web(self.ctx, world):
            pass   # no links out to sharever.app (build12)

    def this_pc_fold(self, world, backups):
        """The world's own settings on this PC: its server password and player limit."""
        rows = []
        if not deleted_on_web(self.ctx, world):
            password = button("Change…", lambda checked=False, w=world: self.edit_access(w), "secondary", "Lock")   # the small key read as a spinner
            password.setAccessibleName("Server password and players")
            password.setToolTip(PASSWORD_TIP)
            password.setAccessibleDescription(PASSWORD_TIP)
            rows.append(SettingRow("Server password and players", "A password and the player limit, kept on this PC.",
                                   password))
        # Its backups, with Restore, are on the Saves tab (build13: Overview with relevant data only).
        return FoldCard("pc", "This world on this PC", "Server password and player limit", rows=rows)

    def right_now(self, world, facts):
        """Status, the host while it runs, and the latest save: always there, never "Unknown"."""
        view = getattr(self.ctx, "view", None)
        evidence = getattr(view, "evidence", None)
        running = bool(evidence is not None and getattr(evidence, "process_running", False)
                       and getattr(evidence, "world", None) == world.key)
        lines = [("Status", running_since(getattr(evidence, "started_at", None)) if running else "Stopped")]
        if running:
            lines.append(("Host", "This PC"))
        saved = facts.get("saved")
        lines.append(("Latest save", f"On this PC · {when_text(saved)}" if saved else "No save yet"))
        return lines

    @staticmethod
    def row_columns(layout, words):
        """A row's two sides: ``words`` take the room there is, and the status, Details, More and Start sit
        together on the right, centred on the row, always ROW_GAP away from the words."""
        layout.addLayout(words, 1)
        controls = QHBoxLayout()
        controls.setContentsMargins(ROW_GAP - layout.spacing(), 0, 0, 0)
        controls.setSpacing(8)
        layout.addLayout(controls, 0)
        return controls

    def web_row(self, world):
        """A sharever.app world this PC doesn't keep: the site's status and its Start."""
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(14)
        badge = map_badge(world.get("mapId") or "", 44, world=world.get("worldId"))
        layout.addWidget(badge)
        words = QVBoxLayout()
        words.setSpacing(3)
        name = world.get("name") or "World"
        words.addWidget(label(name, "row-title", wrap=True))
        # Two short lines under the name (0.4.8 feedback): map · mods, then one save line. The rest is in
        # the row's details.
        count = world.get("modsCount") or 0
        read = getattr(getattr(self.ctx, "client_mods", None), "count", None)
        fresh = read(world.get("worldId")) if callable(read) else None
        count = fresh if isinstance(fresh, int) else count   # worlds/get's own list, read within a minute
        place = map_name(world.get("mapId") or "")
        details = [place if place != name else "", f"{count} mod" + ("" if count == 1 else "s") if count else ""]
        info = label(" · ".join(part for part in details if part), "small", wrap=True)
        if world.get("crewName"):
            info.setToolTip(plain_tip(f"Crew: {world['crewName']}"))
        info.setVisible(bool(info.text()))
        words.addWidget(info)
        step = step_line(world) or (STARTING_HERE if world.get("status") in STARTING and starts_here(world) else "")
        if step:
            words.addWidget(label(step, "small", wrap=True))
        lock = start_lock(world)
        if lock is not None and lock.get("reason") != "starting" and world.get("status") not in ("running",):
            words.addWidget(label("Stuck on an unfinished start. That PC isn’t running it: you can clear it."
                                  if lock.get("clearable") is True else
                                  "Stuck on an unfinished start. Start it again once it’s cleared.", "warning-small",
                                  wrap=True))
        failure = world.get("statusNote") or last_start_failure_text(world)
        if failure:
            words.addWidget(label(failure, "small", wrap=True))
        ready_text = self.ready_host.row_text(world) if world.get("crewName") else ""
        if ready_text:
            words.addWidget(label(ready_text, "success-small", wrap=True))
        elsewhere = (world.get("hostName") or "") if (world.get("status") == "running"
                                                     and not world.get("hostIsThisDevice")) else None
        copies = crew_line(self.ctx, world.get("worldId"), running_on=elsewhere) if world.get("crewName") else None
        if copies is not None:
            self.__dict__.setdefault("live_updates", []).append(copies.update_words)
        if copies is not None and ready_text:
            # "Ready to host ✓ · save from …" already says it: one save line. Save copies stays in More.
            while copies.count():
                item = copies.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
        elif copies is not None:
            words.addLayout(copies)
        if copies is None and not ready_text and not step and not failure:
            where = ""
            if world.get("status") == "running" and not world.get("hostIsThisDevice"):
                where = f"Hosted on {pc_words(world.get('hostName') or '')}"
            elif world.get("hostIsThisDevice") and world.get("status") != "running":
                where = "Latest save is on this PC"
            if where:
                words.addWidget(label(where, "small", wrap=True))
        mods = self.mods_line(world.get("worldId"), name, bool(world.get("hostIsThisDevice")))
        if mods is not None:
            words.addWidget(mods)
        controls = self.row_columns(layout, words)
        status = world.get("status") or ""
        pill = Pill(pill_text(world), STATUS_TONES.get(status, "neutral"))
        pill.setToolTip(plain_tip(world.get("statusNote") or status_text(world)))
        controls.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {name}")
        menu = PopMenu(more)
        menu.addAction("Change picture…").triggered.connect(
            lambda checked=False, k=world.get("worldId"), b=badge: self.change_picture(k, b))
        if copies is not None:
            menu.addAction("Save copies…").triggered.connect(lambda checked=False, w=world: self.show_handover(
                w.get("worldId"), w.get("name") or "World", w.get("hostName")))
        if self.web.can_stop(world) and not world.get("hostIsThisDevice"):
            menu.addAction(f"Stop {name}…").triggered.connect(lambda checked=False, w=world: self.web.stop(w))
        if self.web.can_get_latest(world) and not ready_text:
            # Start here does all of it by itself; this does every step but the start ahead of time (0.4.8).
            fetch = menu.addAction("Get ready to host")
            fetch.setToolTip("Gets the newest save from your crew, checks it, puts it in place and checks the "
                             "server files and mods, so Start only has to start the server.")
            fetch.setEnabled(str(world.get("worldId") or "").lower() not in self.web.starting
                             and getattr(getattr(self.ctx, "crew", None), "starting", None) is None
                             and self.ready_host.working() is None)
            fetch.triggered.connect(lambda checked=False, w=world: self.get_ready(w))
        if world.get("crewName"):
            from .save_menu import add_save_actions
            add_save_actions(menu, self, world, name)   # Send save to…, Get newest save, Check save, Reset status
        local = self.web_world(world)
        if local is not None:
            # Also before the first start: the password is kept on this PC and used whenever it hosts the world.
            locked = menu.addAction("Server password and players…")
            locked.setToolTip("Set a server password and the player limit. Both are stored on this PC and used "
                              "whenever this PC hosts the world, also its first start.")
            locked.triggered.connect(lambda checked=False, w=local: self.edit_access(w))
        more.clicked.connect(menu.open)
        more.popup_menu = menu
        line.menu = menu
        controls.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        action = self.web_button(world)
        if action is not None:
            self.style_action(action)
            action.setMinimumWidth(ACTION_WIDTH)
            controls.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
            self.say_why(words, action)
        line.setAccessibleName(f"{name}, {status_text(world)}")
        if world.get("hostIsThisDevice") and world.get("status") == "running":
            self.running_line(words)
        holder = self.expandable(("web", world.get("worldId")), line, controls,
                                 lambda panel, w=world: self.web_details(w, panel))
        holder.inspect = (name, world.get("mapId") or "", status_text(world))
        holder.source = ("web", world)   # the world page's tabs read it (Worlds step 1)
        model_pill(holder)
        if copies is not None:
            holder.saves.append((("Save copies", "Save copies…", "The newest save of this crew world, kept on "
                                  "the PCs that host it."), lambda checked=False, w=world: self.show_handover(
                w.get("worldId"), w.get("name") or "World", w.get("hostName"))))
        return holder

    def world_row(self, world, is_current, word, reason, summary=None):
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(14)
        badge = map_badge(world.map, 44, world=world.key)
        layout.addWidget(badge)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(world.title, "row-title", wrap=True))
        # the board's meta line: "The Island · PvE · 3 mods" (review 14); a map the name already says is left out
        details = [map_name(world.map)] if map_name(world.map) != world.title else []
        style = self.play_style(world)
        if style:
            details.append("PvE" if style[0] else "PvP")
        fresh = world.studio and world.managed_epoch is None and not world.has_verified_save
        deleted = deleted_on_web(self.ctx, world)
        starting = not deleted and self.starts_now(world, summary)
        state_word = "Starting" if starting else word[0] if is_current else ""
        # Two short lines under the name (0.4.8 feedback): map · mods, then one save line. Where it was made,
        # PvE and gamma, Family Sharing: in the row's details.
        if deleted:
            details.append("Deleted on sharever.app")
        elif fresh and not starting:
            details.append("Not started yet")
        mods = self.world_mods(world)
        if mods:
            details.append(f"{len(mods)} mod" + ("" if len(mods) == 1 else "s"))
        info = label(" · ".join(part for part in details if part), "small", wrap=True)   # wraps when narrow
        info.setVisible(bool(details))
        if mods:
            info.setToolTip(plain_tip("Mods on this PC, in load order:\n" + "\n".join(
                f"{name} ({number})" if name else f"Workshop item {number}" for number, name in mods)))
            info.setAccessibleDescription("Mods: " + ", ".join(name or number for number, name in mods))
        words.addWidget(info)
        if is_current:
            self.running_line(words)
        elif starting:
            words.addWidget(label(STARTING_HERE, "small", wrap=True))
        copies = crew_line(self.ctx, web_world_id(world)) if world.studio else None
        if not is_current and not starting and copies is None and not deleted and world.has_verified_save:
            words.addWidget(label("Latest save is on this PC", "small", wrap=True))
        if copies is not None:
            words.addLayout(copies)
            self.__dict__.setdefault("live_updates", []).append(copies.update_words)
        mods_line = self.mods_line(web_world_id(world), world.title, True) if world.studio else None
        if mods_line is not None:
            words.addWidget(mods_line)
        controls = self.row_columns(layout, words)
        if is_current:
            controls.addWidget(Pill(*word), 0, Qt.AlignmentFlag.AlignVCenter)
            # A world running here: Join, the accent button (Mossort review); its details are on its page and in
            # "…" (Server details).
            if self.ctx.view is not None and self.ctx.view.evidence.join_target is not None:
                action = button("Join", self.join_running, "primary", "Play")
                action.setToolTip(JOIN_TIP)
                action.setEnabled(not getattr(self.ctx.hosting, "joining", False))
            else:
                action = button("Open world", lambda: self.ctx.open_view(HOSTING), "secondary")
                action.setToolTip("See the start’s progress, who’s playing, saves and server details")
        elif deleted:
            controls.addWidget(Pill("Local copy", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Backups", lambda checked=False, w=world: self.show_backups(w), "secondary")
            action.setToolTip("This world was deleted on sharever.app. Its saves stay on this PC until you "
                              "delete it here.")
        elif world.studio and summary is not None:
            status = summary.get("status") or ""
            controls.addWidget(Pill(pill_text(summary), STATUS_TONES.get(status, "neutral")), 0,
                             Qt.AlignmentFlag.AlignVCenter)
            action = self.web_button(summary)
        elif world.studio:
            controls.addWidget(Pill("Not started yet" if fresh else "Stopped", "neutral"), 0,
                             Qt.AlignmentFlag.AlignVCenter)
            if web_requests(self.ctx):
                waiting = world.key in self.requested
                action = button("Starting…" if waiting else "Start",
                                lambda checked=False, w=world: self.request_start(w), "primary", "Play")
                action.setEnabled(not waiting)
                action.setProperty("web", True)
                action.setToolTip(plain_tip(f"Start {world.title}. sharever.app starts it on its host PC, which "
                                            "may be this one."))
            else:
                action = button("Start", lambda checked=False: None, "primary", "Play")
                action.setEnabled(False)
                action.setToolTip("Connect is still connecting to sharever.app. Start works as soon as it’s "
                                  "connected, usually within a few seconds.")
        else:
            controls.addWidget(Pill("Stopped", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Start", lambda checked=False, w=world: self.host(w), "primary", "Play")
            action.setEnabled(not reason)
            action.setToolTip(plain_tip(reason or f"Start {world.title} on this PC"))
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {world.title}")
        more.setToolTip("Backups, the server password, and removing the world from this PC")
        menu = PopMenu(more)
        menu.addAction("Change picture…").triggered.connect(
            lambda checked=False, k=world.key, b=badge: self.change_picture(k, b))
        if is_current:
            details = menu.addAction("Server details")
            details.setToolTip("The start’s progress, who’s playing, saves and server details")
            details.triggered.connect(lambda checked=False: self.ctx.open_view(HOSTING))
        backups = menu.addAction("Backups…")
        backups.triggered.connect(lambda checked=False, w=world: self.show_backups(w))
        if not deleted:
            locked = menu.addAction("Server password and players…")
            locked.setToolTip("Set a server password and the player limit. Both are stored on this PC.")
            locked.triggered.connect(lambda checked=False, w=world: self.edit_access(w))
        if copies is not None:
            menu.addAction("Save copies…").triggered.connect(
                lambda checked=False, w=world: self.show_handover(web_world_id(w), w.title))
            from .save_menu import add_save_actions
            add_save_actions(menu, self, {"worldId": web_world_id(world), "name": world.title}, world.title)
        menu.addSeparator()
        delete = menu.addAction("Remove from this PC…")
        blocked = delete_blocked_reason(self.ctx, world, is_current)
        delete.setEnabled(not blocked)
        delete.setToolTip(blocked)
        menu.setToolTipsVisible(True)
        delete.triggered.connect(lambda checked=False, w=world: self.delete_world(w))
        more.clicked.connect(menu.open)
        more.popup_menu = menu
        line.menu = menu
        controls.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        if action is not None:
            action.setAccessibleName(f"{action.text()} {world.title}")
            self.style_action(action)
            self.say_why(words, action)
            action.setMinimumWidth(ACTION_WIDTH)
            controls.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
        holder = self.expandable(("local", world.key), line, controls,
                                 lambda panel, w=world: self.local_details(w, panel))
        holder.inspect = (world.title, world.map, state_word)
        holder.source = ("local", world)
        # Also a sharever.app world: its page's Settings, Mods and People are the site's, as before its first start.
        holder.web_summary = summary if world.studio and not deleted else None
        holder.deleted_on_web = bool(deleted)
        if not deleted:
            model_pill(holder, state_word)
        holder.saves.append((("Backups", "Backups…", "Copies of this world’s save that Connect keeps on this PC. Restore "
                              "one to go back in time."), lambda checked=False, w=world: self.show_backups(w)))
        if copies is not None:
            holder.saves.append((("Save copies", "Save copies…", "The newest save of this crew world, kept on the "
                                  "PCs that host it."), lambda checked=False, w=world: self.show_handover(
                web_world_id(w), w.title)))
        return holder

    def play_style(self, world):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "play_style"):
            return None
        try:
            return hosting.play_style(world)
        except Exception:
            return None

    def show_details(self, world):
        DetailsDialog(self.window(), self.ctx, world, self.world_mods(world), self.play_style(world)).exec()

    def world_mods(self, world):
        hosting = self.ctx.hosting
        if not world.studio or hosting is None or not hasattr(hosting, "world_mods"):
            return []
        try:
            return hosting.world_mods(world)
        except Exception:
            return []

    def delete_world(self, world):
        ctx = self.ctx
        if delete_blocked_reason(ctx, world, False):
            return
        from .save_menu import only_newest_here
        world_id = web_world_id(world)
        only_here = bool(world_id) and only_newest_here(getattr(ctx, "crew", None), world_id)
        dialog = DeleteWorldDialog(self.window(), world, deleted_on_web(ctx, world), only_here)
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        if dialog.only_here:   # never deleted then: the save goes to the crew first
            from .send_save import SendSaveDialog
            SendSaveDialog(self.window(), ctx, world_id, world.title).exec()
            return
        self.problem.hide()
        if ctx.hosting.delete_world(world.key):
            ctx.toast(f"Deleting {world.title}", "A backup of its saves is kept on this PC.", "info")

    def bring_back(self, world):
        ctx = self.ctx
        if ctx.hosting is None or ctx.hosting.busy or ctx.hosting.active() is not False:
            return
        self.problem.hide()
        if ctx.hosting.restore_deleted(world):
            ctx.toast(f"Bringing back {world.title}", "Connect puts back its newest backup. This usually takes "
                                                      "under a minute.", "info")

    def delete_forever(self, world):
        ctx = self.ctx
        if ctx.hosting is None or ctx.hosting.busy or ctx.hosting.active() is not False:
            return
        if not confirm(self.window(), f"Delete {world.title} for good?",
                       f"This deletes the backups of {world.title} from this PC. You can’t bring it back here "
                       "afterwards. Copies on other PCs and on sharever.app stay as they are.",
                       "Delete forever", destructive=True):
            return
        self.problem.hide()
        if ctx.hosting.purge_deleted(world):
            ctx.toast(f"Deleting {world.title}", "Connect removes its backups from this PC.", "info")

    def refresh_deleted(self, keys, reason):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "deleted_worlds"):
            self.deleted_card.hide()
            return
        busy = bool(hosting.busy or hosting.active() is not False)
        signature = (keys, busy)
        if signature == self.deleted_signature:
            return
        self.deleted_signature = signature
        # Reading the list walks a folder and every world in it: on a thread (20 Dec: it ran on the UI thread
        # after every hosting poll, every 2.5 s, and held a moving fold). The rows change only when it did.
        from ..background import read_later
        read_later(self, "deleted", lambda: list(hosting.deleted_worlds()[:10]),
                   lambda found, busy=busy: self.show_deleted(found, busy))

    def show_deleted(self, found, busy):
        shown = [(world.key, at, seq) for world, at, seq in found]
        if shown == getattr(self, "_deleted_shown", None) and busy == getattr(self, "_deleted_busy", None) \
                and self.deleted_card.isVisible() == bool(found):
            return
        self._deleted_shown, self._deleted_busy = shown, busy
        hosting = self.ctx.hosting
        self.deleted = found
        while self.deleted_rows.count():
            item = self.deleted_rows.takeAt(0)
            if item.widget():
                item.widget().hide()   # gone at once, not after the next paint
                item.widget().deleteLater()
        for world, at, seq in self.deleted:
            line = QWidget()
            row_layout = QHBoxLayout(line)
            row_layout.setContentsMargins(0, 8, 0, 0)
            row_layout.setSpacing(12)
            row_layout.addWidget(label(f"{world.title} · {map_name(world.map)}"
                                       + ("" if seq is not None else " · no saves"), "small"), 1)
            back = button("Bring back", lambda checked=False, w=world: self.bring_back(w), "secondary")
            back.setAccessibleName(f"Bring back {world.title}")
            back.setEnabled(not busy)
            back.setToolTip("Stop the running world first." if busy else "Put this world back with its newest backup")
            row_layout.addWidget(back)
            if hasattr(hosting, "purge_deleted"):
                gone = button("Delete forever", lambda checked=False, w=world: self.delete_forever(w), "ghost")
                gone.setAccessibleName(f"Delete {world.title} forever")
                gone.setEnabled(not busy)
                gone.setToolTip("Stop the running world first." if busy else
                                "Delete its backups from this PC. This can’t be undone.")
                row_layout.addWidget(gone)
            self.deleted_rows.addWidget(line)
        self.deleted_card.setVisible(bool(self.deleted))

    def request_start(self, world):
        social = getattr(self.ctx, "social", None)
        if not web_requests(self.ctx) or world.key in self.requested:
            return
        key, title = world.key, world.title

        def done(_, error):
            self.requested.discard(key)
            if error:
                self.ctx.toast(f"Couldn’t start {title}", error, "error")
            else:
                # Accepted: only now the step card shows (0.4.8: before, at the click, so a refusal showed
                # "Starting… · Asking" beside "Couldn’t start" for two minutes).
                phase = getattr(getattr(getattr(self.ctx.hosting, "evidence", None), "phase", None), "name", "")
                self.web.started_here = (title, time.monotonic(), phase, key)
                self.ctx.toast(f"Starting {title}", "sharever.app is getting its host PC ready. If that’s this "
                               "PC, you’ll see it on Hosting once it’s running.", "info")
            self.refresh()

        if social.request_world(web_world_id(world), "start", done):
            self.requested.add(key)
            self.refresh()

    def web_world(self, summary):
        """A sharever.app world this PC doesn't keep yet, as the World it becomes once it starts here (for its
        password and player limit), or None when this PC can't host it."""
        hosting, prep = self.ctx.hosting, getattr(self.ctx, "preparation", None)
        if hosting is None or not hasattr(hosting, "world_access") or summary.get("role") == "viewer":
            return None
        try:
            key = uuid.UUID(str(summary.get("worldId"))).hex
        except (TypeError, ValueError):
            return None
        root = getattr(getattr(prep, "jobs", None), "root", None)
        return World(key, summary.get("mapId") or "", summary.get("name") or "World",
                     str(root) if root is not None else "", studio=True)

    def edit_access(self, world):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "world_access"):
            return
        try:
            access = hosting.world_access(world)
        except ValueError:
            access = Access()     # unreadable: whatever is saved now replaces it
        evidence = hosting.evidence
        running = bool(evidence is not None and evidence.process_running and evidence.world == world.key)
        try:
            style = hosting.play_style(world) if hasattr(hosting, "play_style") else None
        except (OSError, ValueError):
            style = None
        limit = web_limit(hosting, world)
        dialog = AccessDialog(self.window(), world, access, running, style, limit, owner=self.owns(world))
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        chosen = dialog.access()
        try:
            hosting.set_world_access(world, chosen)
        except (OSError, ValueError):
            self.ctx.toast("Couldn’t save the settings", "Check that your drive is available and try again.",
                           "warning")
            return
        self.signature = None      # the row shows PvE and gamma
        self.refresh()
        from dataclasses import replace
        if running and replace(access, crash_protection=chosen.crash_protection) == chosen:
            # Only Crash protection changed: it applies to the running world within a minute.
            self.ctx.toast("Saved", f"Crash protection is {'on' if chosen.crash_protection else 'off'}.", "info")
            return
        self.ctx.toast("Saved", ACCESS_RUNNING if running else "The change applies the next time the world "
                                                               "starts.", "info")

    def owns(self, world):
        """True when this player may set the world's server password: any world made on this PC, and a web
        world whose owner they are on sharever.app. Not while sharever.app's list isn't loaded yet."""
        if not world.studio:
            return True
        listed = self.web.by_id().get(str(web_world_id(world) or "").lower())
        if listed is None:
            return False
        return listed.get("role") == "owner"

    def show_handover(self, world_id, name, host_name=None):
        """The Save copies panel of a crew world."""
        from .handover_panel import HandoverDialog
        if world_id and host_name is None:   # a world kept on this PC: who hosts it, as sharever.app says
            host_name = next((w.get("hostName") for w in getattr(self.web, "worlds", None) or ()
                              if str(w.get("worldId") or "").lower() == str(world_id).lower()), None)
        if world_id:
            HandoverDialog(self.window(), self.ctx, world_id, name, self.web, host_name).exec()

    def show_backups(self, world):
        BackupsDialog(self.window(), self.ctx, world).exec()
