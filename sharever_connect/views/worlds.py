"""Worlds: every world kept on this PC, with one clear action each."""

import logging
import time
import uuid
from html import escape
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QGridLayout, QFrame, QHBoxLayout, QLineEdit, QMenu,
    QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from ..ark_worlds import World
from ..plain_buttons import QCheckBox, QPushButton
from ..save_mods import ModSet
from ..theme import TabStrip, styled_menu
from ..popover import PopMenu, refuse
from ..components import plain_tip, tip_words
from ..components import (MEDIUM, OneLine, Dialog, Emblem, FoldCard, HoverFill, IconTile, Pill, button, card,
                          confirm, divider, hinted, icon, label, repolish, reveal, row, still, Skeleton)
from ..pages import header, page
from .common import HOSTING, map_badge, on_world_page
from .run_pill import RunPill, since
from .setting_rows import Row
from .settings_editor import PVE_TITLE
from .network import CrewWorldsCard
from .repairs import repair
from .moments import BUSY, CHECKING, standing
from .save_first import DeleteGuard, all_safe, decide_first
from .undo import hidden, hidden_refs, later, world_ref
from .state import DRIVE_WORDS, JOIN_TIP, OFFLINE_HOST, ago, appearing_offline, map_name, size_text
from ..crew_hosting import NO_CREW_COPY, NO_CREW_COPY_TIP, saved_text
from ..words import pc_words
from .start_steps import (FILES, JOINABLE, KIND_STEPS, SERVER, STOP_STARTING, UP, StartBlocked, StartSteps,
                          StepHistory, can_stop_start, cancelled_words, current_step, named_reason)
from .ready_host import PLACES as READY_PLACES, STEPS as READY_STEPS, TOTAL_TEXT as READY_TOTAL, ReadyToHost
from . import world_overview
from .start_join import StartAndJoin
from .world_dialog import about_world, world_picture
from . import card_words
from .card_facts import INFO, LEAVING, NOTE, NOW, WHY, BandFacts, CardLine, StatePlace, mods_fact
from .deleted_tiles import DeletedCard, deleted_tile
from .world_card import add_button, open_menu
from .web_worlds import (FOCUS_GAP, RUNNING, STARTING, STATUS_TONES, WebWorlds, after_cancel, host_blocked_reason,
                         joinable, start_plan,
                         last_start_failure_text, offline_header, pill_text, role_text, start_lock, starts_here,
                         status_text)
from ..world_trash import days_left, key_of as trash_key, trash
from ..world_truth import NOT_KNOWN, WorldTruth, named
from ..world_access import DEFAULT_LOCAL_PLAYERS, MAX_PLAYERS, PASSWORD_RULE, Access, valid_password
from ..layouts import layout_at, widget_at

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

DELETE_TEXT = "A backup is kept; bring it back from Recently deleted."   # 21 Dec: one line, two rows
DELETE_WEB_TEXT = ("Only this PC’s copy goes; the world stays on Sharever. If you start it here again, it starts "
                   "without these saves unless you bring them back first.")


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
        super().__init__(parent, f"Backups of {world.title}", confirm="Close", cancel=None,
                         why="Checked copies of its saves on this PC.")
        self.ctx = ctx
        self.world = world
        about_world(self, getattr(world, "map", ""))
        self.setMinimumWidth(MEDIUM)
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
                item.widget().hide()   # gone now: "Loading backups…" stood over the first row until it was deleted
                item.widget().deleteLater()
        self.loading = None
        hosting = self.ctx.hosting
        reason = standing(self.blocked_reason)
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
            for index in range(self.rows.count()):   # shown now, not in a moment: a hidden row isn't measured, and
                row = widget_at(self.rows, index)    # the dialog cut its words in half
                if row.objectName() != "saveMods":   # a save's mods stay closed until its "21 mods" is pressed
                    row.show()
            self.fit()

    def clean_up(self):
        hosting = self.ctx.hosting
        if hosting is None or not confirm(
                self, "Clean up old backups?",
                f"Keeps the newest backup of {self.world.title}, the newest of each kind and the newest automatic "
                "ones, and deletes the rest from this PC. The world doesn’t change.",
                "Clean up"):
            return
        if hosting.tidy_backups(self.world.key):
            self.accept()

    def restore(self, seq):
        restore_backup(self, self.ctx, self.world, seq, then=self.accept)

    def share(self, seq):
        share_held(self.ctx, self.world, seq, then=self.accept)

    def blocked_reason(self, moments=True):
        return backup_blocked_reason(self.ctx, moments)


HELD_TAG = "Looks damaged"
SHARE_HELD = "It’s fine, share it"
GO_BACK = "Go back to this save"
GO_BACK_TIP = "Put this save back. The current save is kept as a backup first."
STOP_TO_GO_BACK = "Stop the world to go back."
GO_BACK_LINE = "The current save is kept as a backup first."
# Another PC hosted the world last: only a start here makes this PC's save the one everybody goes on from (29 Dec).
GO_BACK_START = "Go back and start"
GO_BACK_START_LINE = "The world starts on this PC from this save, for everyone."
NEWER_KEPT = "The newer save is kept as a backup."
GOES_ON = "The world goes on from this save, for everyone."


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
    chip.toggled.connect(lambda on: reveal(listing, on))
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


def backup_blocked_reason(ctx, moments=True):
    """Why a backup can't be restored right now, or "" when it can. ``moments`` False: only what lasts."""
    hosting = ctx.hosting
    if hosting is None:
        return "Backups aren’t available in this build."
    if hosting.busy and moments:
        return BUSY
    active = hosting.active()
    if active is None and moments:
        return CHECKING
    if active:
        return "Stop the world first. Backups can’t be restored while a world runs."
    return ""


_asking = None   # the read_later owner of a restore asked for without a parent widget


def go_back_question(created_at):
    """(title, line) of Go back to this save's question: "Go back to 14:05?"."""
    from .damaged_save import copy_clock
    clock, _ = copy_clock(created_at)
    return (f"Go back to {clock}?" if clock else "Go back to this save?"), GO_BACK_LINE


def back_at(created_at):
    """"Back at 14:05" for the save the world was put back to."""
    from .damaged_save import copy_clock
    clock, _ = copy_clock(created_at)
    return f"Back at {clock}" if clock else "Back at the earlier save"


def back_start(ctx, world):
    """The sharever.app world to go back with by starting it here, or None when going back is a step on this PC only.
    sharever.app names the last host's save as the world's newest: one put back on another PC was undone by the next
    start, without a word."""
    from .common import WORLDS
    from .damaged_save import web_summary
    if not getattr(world, "studio", False):
        return None
    views = getattr(getattr(ctx, "window", None), "views", None)
    try:
        summary = web_summary(views[WORLDS], world.key) if views else None
    except (KeyError, IndexError, TypeError):
        summary = None
    if not isinstance(summary, dict) or summary.get("hostIsThisDevice") is True or never_saved(summary):
        return None
    return summary


def newest_lost(ctx, summary):
    """True when no PC has the newest save of ``summary``'s world any more, as far as sharever.app said."""
    from .common import WORLDS
    world_id = str(summary.get("worldId") or "").lower()
    try:
        return ctx.window.views[WORLDS].web.lost(world_id, (ctx.crew.known.get(world_id) or {}).get("latest")) is True
    except (AttributeError, KeyError, IndexError, TypeError):
        return False


def back_line(ctx, key):
    """What comes next: ``key``'s newest save is the one gone back to, for the crew too when this PC hosted the world last
    (ReplicaSender.went_back)."""
    try:
        shared = ctx.crew.hosts(str(uuid.UUID(key))) is True
    except (AttributeError, TypeError, ValueError):
        shared = False
    return "The next start goes on from this save, whoever starts it." if shared else "The next start goes on from this save."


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
    reason = backup_blocked_reason(ctx)
    if reason:
        ctx.toast("Couldn’t go back yet", reason, "warning")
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
        listed = back_start(ctx, world)
        if listed is not None:
            detail = GO_BACK_START_LINE
            if not newest_lost(ctx, listed):
                detail += f" {NEWER_KEPT}"
        if differences:
            detail += "\n\n" + "\n".join(differences) + "\n\nGoing back doesn’t change the world’s mods."
        if not confirm(parent, title, detail, "Go back" if listed is None else GO_BACK_START):
            return
        if listed is not None:   # another PC hosted it last: one press, the newest save comes in first and is kept
            from .common import WORLDS
            ctx.window.views[WORLDS].web.start({**listed, "backTo": {"seq": seq, "createdAt": created_at}})
        elif not ctx.hosting.go_back(world.key, seq):   # the page shows it, and "Back at 14:05" says when it is done
            return
        if then is not None:
            then()

    read_later(owner, f"restore {world.key} {seq}",
               lambda: (mods_difference(ctx, world, seq), backup_created(ctx, world, seq)), ask)
    return True



STOP_RUNNING = "Stop the running world first."
DELETED_TEXT = "Deleted worlds keep a backup on this PC until you uninstall Connect."
DELETED_ACCOUNT_TEXT = "A world from your account can come back for 7 days. " + DELETED_TEXT


def delete_blocked_reason(ctx, world, is_current):
    hosting = ctx.hosting
    if hosting is None:
        return "Hosting isn’t available in this build."
    if is_current:
        return "Stop this world first. A running world can’t be deleted."
    if hosting.busy:
        return BUSY
    active = hosting.active()
    if active is None:
        return CHECKING
    if active:
        return STOP_RUNNING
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


class DeleteWorldDialog(DeleteGuard):
    """Confirm deleting one world from this PC: one line and two rows, what goes and what stays.

    Deleting is never refused over the newest save (build27). Unless that save is known to be safe elsewhere
    (``only_here``) the dialog says so and offers the safe way beside "Delete anyway": Send the save first when
    a PC that can take it is online, Keep a copy on this PC when nobody is. ``where``: what save_guard.check found.
    ``running``: Delete is off, with "Save and stop the world first."; nothing here stops a world."""

    def __init__(self, parent, world, deleted_on_web=False, only_here=False, *, ctx=None, running=False, where=None):
        self.only_here = bool(only_here)
        super().__init__(parent, f"Delete {world.title} from this PC?", DELETE_TEXT,
                         confirm="Delete anyway" if self.only_here else "Delete", destructive=True,
                         header_icon="trash")
        about_world(self, getattr(world, "map", ""))
        rows = QVBoxLayout()
        rows.setSpacing(6)
        self.web = None
        self.here = WhereRow("pc", "This PC’s copy", "Deleted", "error",
                             "A backup of its saves is kept first, under Recently deleted on this page.")
        rows.addWidget(self.here)
        if world.studio and not deleted_on_web:
            self.web = WhereRow("globe", "The world in your account", "Stays", "success", DELETE_WEB_TEXT)
            rows.addWidget(self.web)
        self.body.addLayout(rows)
        if self.only_here:
            self.add_delete_guard(ctx, [(web_world_id(world) or "", world.title)], "Delete", where)
        if running:
            self.block_running()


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


def key_of(rows, key):
    """The key a Worlds page keeps ``key``'s world under, or None while it has no card: the site's list knows a world
    by its account id, the page also as one kept on this PC."""
    wanted = uuid_key(key[1])
    return key if key in rows else next((k for k in rows if wanted and uuid_key(k[1]) == wanted), None)


def start_key(world_id):
    """The key a start is filed under: uuid_key, or the plain key of a world made on this PC ("" for none)."""
    return uuid_key(world_id) or str(world_id or "")


def failure_key(failure):
    """The key of the world a failed start (web.start_failure, hosting.start_failure) was for, or ""."""
    return start_key(failure.get("worldId") or (failure.get("world") or {}).get("worldId") or failure.get("key"))


def never_saved(summary):
    """True for a sharever.app world that has never run anywhere, so no save of it exists."""
    return summary.get("status") in ("not_started", "draft") and not start_lock(summary)


NEWEST_HERE = "Newest save here"


def no_save_words(world, summary=None):
    """What a world kept here says when this PC has no save of it: "No save yet" only when there is none anywhere, as
    far as sharever.app's ``summary`` tells."""
    return "No save on this PC yet" if world.studio and summary and not never_saved(summary) else "No save yet"


def saved_here(world):
    """When the save this PC keeps of ``world`` was written (epoch seconds), by its file; None while there is none."""
    try:
        return (world.directory / f"{world.map}.ark").stat().st_mtime
    except (OSError, AttributeError, TypeError):
        return None


def saved_here_words(when):
    """"Newest save here · 13 h ago"."""
    return f"{NEWEST_HERE} · {ago(when).lower()}" if isinstance(when, (int, float)) and when > 0 else NEWEST_HERE


def web_save_words(summary):
    """The save of a sharever.app world that isn't kept on this PC, one answer for its card, its Overview and its Saves
    tab: "No save yet", "No save on this PC yet" while sharever.app names this PC as its host, "" when another PC has it."""
    if never_saved(summary):
        return "No save yet"
    return "No save on this PC yet" if summary.get("hostIsThisDevice") and summary.get("status") != "running" else ""


def style_words(style):
    """"PvE" or "PvP" for a world's (pve, gamma, damage); "" while that isn't known."""
    return "" if not style or style[0] is None else "PvE" if style[0] else "PvP"


def where_words(place, world, here=False):
    """The line of a world that starts, runs or stops: "The Island · on Anna’s PC"; () when it doesn't."""
    if here:
        return card_words.line(place, card_words.ON_THIS_PC)
    if (world.get("status") or "") not in RUNNING:
        return ()
    if starts_here(world):
        return card_words.line(place, card_words.ON_THIS_PC)
    return card_words.line(place, *card_words.on_pc(world.get("startingName") if world.get("status") in STARTING and
                                                    world.get("startingName") else world.get("hostName")))


def runs_elsewhere(summary):
    """True when another PC runs, starts or stops a sharever.app world."""
    return bool(summary) and summary.get("status") in RUNNING and not starts_here(summary)


def maybe_elsewhere(summary):
    """``runs_elsewhere``, or nobody knows: sharever.app can't be reached, and another PC may run it."""
    return runs_elsewhere(summary) or bool(summary) and summary.get("status") == "unknown"


def deletes_everywhere(view, world):
    """True for a world of the player's own account that is there too: it can go from both in one window. Someone else's
    can only be left, and one that isn't listed has only this PC's copy to delete."""
    if getattr(view.ctx, "deleting", None) is None or not world.studio or deleted_on_web(view.ctx, world):
        return False
    return (view.web.by_id().get(web_world_id(world) or "") or {}).get("role") == "owner"


def deleted_on_web(ctx, world):
    """True when sharever.app deleted this web world; Connect keeps it as a local copy of the saves."""
    hosting = getattr(ctx, "hosting", None)
    if not world.studio or hosting is None or not hasattr(hosting, "web_deleted"):
        return False
    try:
        return hosting.web_deleted(world) is True
    except Exception:
        return False


ACCESS_TEXT = ("Only people you invite can reach this world. A password is an extra lock: ARK asks for it when they join.\n"
               "It stays on this PC, never sent to Sharever.")
ACCESS_RUNNING = "Your world is running: the change applies the next time it starts."
ACCESS_CREW_TEXT = ("Only people you invite can reach this world. A password is an extra lock: ARK asks for it when "
                    "they join.\nIt goes to your crew’s PCs with the saves, encrypted, and is never sent to Sharever.")
CRASH_PROTECTION = "Crash protection"
CRASH_PROTECTION_TEXT = "Saves every 5 minutes while people play."
OWNER_SETS_PASSWORD = ("Only the world’s owner can change the server password. It comes to this PC with the world’s "
                       "saves.")
PLAY_SWITCHES = (
    ("pve", PVE_TITLE, "On by default. On: players can’t hurt each other or their bases (PvE). Off: they can (PvP)."),
    ("gamma", "Allow gamma", "On by default. On: players can brighten dark nights and caves."),
    ("damage", "Show damage numbers", "On by default. The damage you deal shows as numbers."),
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
                         "", confirm="Save")
        about_world(self, getattr(world, "map", ""))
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
        self.body.addWidget(hinted("Server password", ACCESS_CREW_TEXT if world.studio else ACCESS_TEXT, "row-title"))
        self.body.addWidget(self.password)
        self.body.addWidget(self.show_password)
        if self.password_editable:
            self.body.addWidget(label(PASSWORD_RULE, "small", wrap=True))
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
        # Crash protection (ark_hosting.PROTECTED_SAVE_SECONDS): the owner's choice, it moves with the world.
        from ..components import Toggle
        self.protection = Toggle(CRASH_PROTECTION)
        self.protection.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.protection.setChecked(access.crash_protection is not False)
        self.protection.setEnabled(owner)
        protection_row = Row(CRASH_PROTECTION, self.protection, CRASH_PROTECTION_TEXT if owner else
                             CRASH_PROTECTION_TEXT + " Set by the owner.")
        protection_row.layout().setContentsMargins(0, 8, 0, 8)
        self.body.addWidget(protection_row)
        if running:
            self.body.addWidget(label(ACCESS_RUNNING, "small", wrap=True))
        self.problem = label("", "warning-small", wrap=True)
        self.problem.hide()
        self.keep_in_sight(self.problem)
        if access.needs_password and not access.password:
            self.problem.setText("This world has a password that didn’t come with the save. Ask the owner for it "
                                 "and type it here.")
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
    return (f"Getting the newest save of this world from {where}. Then the world starts here.")


def details_lines(world, facts, truth, crew=""):
    """[(title, value)] for the Details dialog and a world's Overview. Plain text; mods are listed separately.
    ``facts``: what this PC knows of the world's files (HostingJobs.world_facts); ``truth``: the rest (WorldTruth).
    ``crew`` is the crew copy line (CrewHosting.status), "" when there is none."""
    style = truth.style
    lines = [
        ("Map", map_name(truth.map)),
        ("Made", "On Sharever" if world.studio else "On this PC"),
        ("Hosted on", "This PC"),
        ("Created", truth.created_day if truth.of_site else _date(truth.created)),
        ("Last saved", _date(facts.get("saved"))),
        ("Size on disk", size_text(facts.get("size"))),
        ("Backups", str(facts.get("backups", 0))),
        ("Most players", truth.players_text),
        ("Password", "Unknown" if truth.password is None else "On" if truth.password else "Off"),
    ]
    if style:
        words = ("PvE (together)", "PvP (against each other)"), ("Allowed", "Not allowed"), ("Shown", "Hidden")
        lines += [(title, yes if on else no) for title, (yes, no), on in
                  zip(("Play", "Gamma", "Damage numbers"), words, style) if on is not None]
    lines.append(("Mods", NOT_KNOWN if truth.mods is None else str(truth.mods or "None")))
    if getattr(world, "allow_steam_family_sharing", False):
        lines.append(("Steam Family Sharing", "On"))
    if crew:
        lines.append(("Crew copy", crew))
    return [line for line in lines if line != ("Created", "")]   # sharever.app didn't say when: nothing to show


class DetailsDialog(Dialog):
    """What there is to know about one world: where it lives, its saves, how it plays and its mods."""

    def __init__(self, parent, ctx, world, summary=None):
        hosting = ctx.hosting
        facts = hosting.world_facts(world) if hosting is not None and hasattr(hosting, "world_facts") else {}
        truth = WorldTruth(world, summary, hosting, getattr(ctx, "client_mods", None), facts)
        super().__init__(parent, truth.name, confirm="Close", cancel=None,
                         header_icon="Worlds")
        about_world(self, getattr(world, "map", ""))
        mods = truth.mod_list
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
        for title, value in details_lines(world, facts, truth, crew_line):
            line = label(value, "small", wrap=len(value) > 36)   # short facts stay on one line
            line.setAccessibleName(f"{title}: {value}")
            rows.addLayout(row(label(title, "row-title"), None, line))
        self.body.addWidget(listing)
        if mods:
            self.body.addWidget(label("Mods, in load order", "row-title"))
            mod_links(self.body, mods)
        elif not world.studio:
            self.body.addWidget(label("Worlds made on this PC run without mods.", "small", wrap=True))


def mod_links(layout, mods):
    """One line per mod, in load order, each linking to its Steam Workshop page."""
    for number, name in mods[:50]:
        from ..mods_api import workshop_id
        if workshop_id(str(number)) is None:   # "²" is a digit to isdigit, never a Workshop id
            continue
        # Mod names come from Steam Workshop files: escaped, never markup.
        link = label(f'{escape(name or "Workshop item")} · <a href="{WORKSHOP}{number}">{number}</a>', "small")
        link.setWordWrap(True)   # not label's own wrap: its breaks in long words would go into the link's address
        link.setTextFormat(Qt.TextFormat.RichText)
        link.setOpenExternalLinks(True)
        link.setToolTip("Open its Steam Workshop page")
        layout.addWidget(link)


class ModsDialog(Dialog):
    """The mods a world runs with, in load order."""

    def __init__(self, parent, world, mods):
        count = sum(1 for number, _ in mods if str(number).isdigit())
        super().__init__(parent, f"Mods · {world.title}",
                         f"{count} mod{'s' if count != 1 else ''}", confirm="Close", cancel=None,
                         why="They load in this order.")
        mod_links(self.body, mods)


PASSWORD_TIP = ("ARK asks for it when someone joins. It’s encrypted on this PC and never sent to Sharever. In a "
                "crew world, only the owner can change it, and it goes to the crew’s PCs with the saves.")


CREW_TIP = ("After every save, the other crew PCs get a copy, so any of you can go on from it. If this PC has none, "
            "Start gets it first from a crew PC that’s online.")


ROW_GAP = 24        # between a row's words and its controls
CARD_BAND = 176     # a world card's picture band at a 316 px card: the map's whole picture (map art v2)
GRID_GAP = 28       # between cards
ACTION_WIDTH = 120  # Start, Join and Open are as wide, so the rows' controls line up

SAVE_COPIES_TIP = "Where this world’s newest save is, and how it gets to your crew."


def elsewhere_save_text(text, host):
    """While another PC runs the world, this PC's "Saved 14 h ago · crew has a copy ✓" is about the last Save
    and stop here, not the live world (0.4.9): say so."""
    if not text.startswith("Saved"):
        return text
    when = text.split(" · ", 1)[0][len("Saved"):].strip()
    where = pc_words(host) if host else "another PC"
    return f"Last Save and stop here {when}".rstrip() + f" · now running on {where}"


def crew_words(ctx, world_id, running_on=None):
    """Where a crew world's newest save is, for its card's picture; "" when crew hosting is off. ``running_on`` names
    the PC the world runs on when it isn't this one."""
    crew = getattr(ctx, "crew", None)
    if crew is None or not getattr(crew, "available", False) or not world_id:
        return ""
    short = getattr(crew, "card_status", None)
    try:
        text = short(str(world_id).lower(), running_on=running_on) if callable(short) else None
        if not isinstance(text, str):   # a crew without the card's words (an older one, a stand-in)
            text = crew.status(str(world_id).lower())
            if running_on is not None and isinstance(text, str):
                text = elsewhere_save_text(text, running_on)
    except Exception:   # noqa: BLE001 - a copy being written right now: the next refresh shows it
        return ""
    return text if isinstance(text, str) else ""


def model_pill(ctx, holder, word=""):
    """A card's state pill in the state model's words and tone, the same as its page's header (Worlds step 1), and how
    long the world has been running (run_pill)."""
    from .. import world_state
    from .world_tabs import facts_for
    tag = getattr(holder, "tag", None)
    if tag is None or not isinstance(getattr(holder, "source", None), tuple):
        return
    try:
        heading = offline_header(world_state.header(facts_for(holder.source, word)), getattr(holder, "action", None))
        runs = heading.state in (world_state.RUNNING_HERE, world_state.RUNNING_ELSEWHERE)
        started = since(ctx, holder.source) if runs else None
    except Exception:   # noqa: BLE001 - the card keeps the words it had
        log.exception("A card's state couldn’t be worked out")
        return
    # Short here, so the world's name keeps its room: the line under it says on which PC.
    short = {world_state.RUNNING_HERE: "Running", world_state.RUNNING_ELSEWHERE: "Running",
             world_state.STOPPING: "Stopping"}
    tag.run(short.get(heading.state, heading.label), heading.tone, started)
    if tag.started is None:
        tag.setToolTip(plain_tip(heading.label) if heading.state in short else "")
    tag.dot.setVisible(heading.tone != "neutral")
    repolish(tag)
    repolish(tag.text)




def when_text(timestamp):
    """ "today 21:14", or "Dec 3, 21:14"."""
    moment = datetime.fromtimestamp(timestamp)
    clock = moment.strftime("%H:%M")
    if moment.date() == datetime.now().date():
        return f"today {clock}"
    return f"{moment.strftime('%b')} {moment.day}, {clock}"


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


BACKUPS_SHOWN = 5   # the newest backups listed on Overview; the rest are one click away


SYNC_GAP = 2 * 60        # seconds between checks for a newer crew save (and whether the crew got ours)
SYNC_FIRST = 30          # the first check, this long after Connect starts
SYNC_NOTE_AFTER_MS = 1000   # a load shorter than this shows nothing at all


def steady(worlds):
    """The listed worlds without the times the site stamps on every answer: rows are rebuilt only when
    something they show changed, not on every sync."""
    return repr([{key: value for key, value in world.items() if not key.endswith("At") or key == "createdAt"}
                 for world in worlds])
# Parts of Worlds' page signature (refresh) that every row depends on; the rest is per world (rebuild_rows).
# How the rows' Start / Join look: "quiet" (secondary, so the page has one crimson action at most; the owner's
# choice, redesign phase 3) or "primary" (crimson on every row, as up to 0.4.9).
ROW_ACTIONS = "quiet"
TIMES_EVERY_MS = 60_000   # "3 min ago" on the rows is updated in place this often
from ..pages import WIDE_PAGE   # noqa: E402 - with the other page constants
PAGE_WIDE = (3, 4, 6, 10)   # the lasting reason, requests, web, host: what every row depends on (0.5.6: only that)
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

    def __init__(self, select, prepare=None, menu=None):
        super().__init__()
        self.select = select
        self.prepare = prepare
        self.menu = menu
        self.hovered = None
        self.pressed = None   # the card the mouse button went down on
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._prepare_when_idle)

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.pressed = watched.property("rowKey")   # a press on one of its buttons never comes here
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            key, pressed = watched.property("rowKey"), self.pressed
            self.pressed = None
            if key is not None and key == pressed and watched.rect().contains(event.position().toPoint()):
                self.select(key)
        elif kind == QEvent.Type.ContextMenu and self.menu is not None and watched.property("rowKey") is not None:
            self.menu(watched.property("rowKey"), event.globalPos())
            return True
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
        self.pill = next((widget_at(controls, i) for i in range(controls.count())
                          if isinstance(widget_at(controls, i), Pill)), None)
        row = line.layout()
        self.words = next((layout_at(row, i) for i in range(row.count())
                           if layout_at(row, i) is not None and layout_at(row, i) is not controls), None)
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
        others = sum(widget_at(self.controls, i).sizeHint().width() + self.controls.spacing()
                     for i in range(self.controls.count())
                     if widget_at(self.controls, i) not in (None, self.pill))
        badge = widget_at(row, 0).sizeHint().width() + row.spacing() if widget_at(row, 0) else 0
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


class CardSizer(QObject):
    """Every Worlds card is the same size (0.5.6, the owner: "a méret mindig ugyanaz"), at the top of its row. The grid
    sizes a row from each card's plain size hint, which doesn't know the picture's height at the column's width."""

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.pending = False

    def eventFilter(self, watched, event):
        # LayoutRequest comes from a card (watch): something on it needs another height now, a live update's words
        # or the server's download line, and the cards were only fitted when the list was built (23 Dec).
        if event.type() == QEvent.Type.Resize or (event.type() == QEvent.Type.LayoutRequest
                                                  and watched is not self.view.list_card):
            self.later()
        return False

    def watch(self, row):
        line = getattr(row, "line", None)
        if line is not None:
            line.installEventFilter(self)   # once per card: installing it again only moves it to the front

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
        """All cards get the same height at the column's width."""
        self.pending = False
        grid = self.view.list_layout
        by_line = {}
        for index in range(grid.count()):
            row = widget_at(grid, index)
            line = getattr(row, "line", None)
            if row is None or row.isHidden() or line is None or line.layout() is None:
                continue
            by_line.setdefault(grid.getItemPosition(index)[0], []).append(line)
        if not by_line:
            self.hold_rows([])   # no card left: the height kept for the cards before doesn't stay as an empty page
            return
        lines = [line for some in by_line.values() for line in some]
        width = max(line.width() for line in lines)
        if width < 80:
            return
        # A pixel that doesn't divide makes one column narrower, and its picture a pixel lower: still one height.
        tallest = max(line.layout().totalHeightForWidth(line.width() if width - 3 < line.width() else width)
                      if line.layout().hasHeightForWidth() else line.sizeHint().height() for line in lines)
        for line in lines:
            if line.minimumHeight() != tallest or line.maximumHeight() != tallest:
                line.setFixedHeight(tallest)
        self.hold_rows([tallest] * len(by_line))

    def hold_rows(self, heights):
        """The grid as tall as its lines of cards (``heights``, one per line). A line with an empty column (two
        worlds, three columns) was measured as if its cards had the empty column's width too: fewer wrapped
        lines, a row 30 px short, and the bottom of each card cut off (22 Dec)."""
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
        self.start_join = StartAndJoin(self)
        widget, layout = page(roomy=True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        _, _, actions = header(layout, "Worlds")   # how many there are stands on the tabs: "All · 5"
        self.web = WebWorlds(ctx, self)
        self.web.changed.connect(self.web_changed)
        social = getattr(ctx, "social", None)
        if social is not None and hasattr(social, "changed"):
            # Read the world list as soon as sharever.app can answer, also before Worlds is opened: its first
            # visit then lays out from a list already in memory (build9 feedback: the first visit hitched).
            social.changed.connect(self.preload)
        if social is not None and hasattr(social, "update_guard"):
            from .start_guard import StartGuard
            social.update_guard = StartGuard(self).allow   # a change saved during a start ends that start: ask first
        self.mod_lines = {}   # world id -> the facts on its card's picture (card_facts.BandFacts)
        if getattr(ctx, "client_mods", None) is not None:
            ctx.client_mods.changed.connect(self.refresh_mods)
        # A load that takes more than a second says so in the header, calmly, instead of anything flashing.
        self.sync_note = label("Getting your worlds…", "small")
        self.sync_note.hide()
        actions.addWidget(self.sync_note)
        self.after_press = QTimer(self)
        self.after_press.setSingleShot(True)
        self.after_press.setInterval(60)
        self.after_press.timeout.connect(self.refresh)
        self.sync_delay = QTimer(self)
        self.sync_delay.setSingleShot(True)
        self.sync_delay.setInterval(SYNC_NOTE_AFTER_MS)
        self.sync_delay.timeout.connect(lambda: self.sync_note.setVisible(self.web.loading))
        # Worlds step 2: New world opens the in-app create flow (plan rev35, boards 01-11).
        # Quiet since 0.5.6: the crimson buttons are the cards' own Start and join.
        self.new_world = button("New world", self.open_create, "secondary", "Plus")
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
        # The start's steps, and why the last Start couldn't go ahead (someone else starts it, a start that never
        # finished holds it). Worked out here, for the cards and the pages alike, and shown on the world's own page
        # (world_page.show_start): Worlds itself only says "Starting on this PC…" on the card (23 Dec).
        self.start_parts = QWidget(self)
        self.start_parts.hide()   # holds them until the page takes them; never on Worlds
        self.steps = StartSteps(StepHistory(folder / "start-steps.json" if isinstance(folder, Path) else None))
        self.steps.widget.setParent(self.start_parts)
        self.blocked = StartBlocked(on_close=lambda: self.web.unblock())
        self.blocked.widget.setParent(self.start_parts)
        self.steps_for = ""      # the key of the world the steps are about (start_key)
        self.cancelled = set()   # keys of worlds whose last start here the player cancelled
        self.local_start = ""    # the key of the last world of this PC only that was started here
        self.steps_timer = QTimer(self)
        self.steps_timer.setInterval(1000)
        self.steps_timer.timeout.connect(self.steps_tick)
        # Get ready to host (0.4.8): the takeover steps ahead of Start, on a checklist card of their own.
        self.ready_host = ReadyToHost(ctx, folder / "ready-to-host.json" if isinstance(folder, Path) else None,
                                      blocked=lambda: host_blocked_reason(ctx), needs_password=self.needs_password,
                                      parent=self)
        self.ready_host.changed.connect(self.ready_changed)
        self.ready_steps = StartSteps(steps=READY_STEPS, places=READY_PLACES, total=READY_TOTAL,
                                      name="Get ready to host progress")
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
        self.row_clicks = RowClicks(lambda key: self.select(key), lambda key: self.prepare_page(key), self.card_menu_at)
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
        crew_layout.addWidget(hinted("Crew worlds", "Whoever starts it goes on where you left off.", "row-title"))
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
        self.trash = trash(ctx)
        self.deleted_card = DeletedCard()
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
            back = getattr(ctx.hosting, "went_back", None)
            if back is not None:   # it took a few seconds, and nothing said that it was done (29 Dec)
                back.connect(lambda key, saved: ctx.toast(
                    back_at(getattr(saved, "created_at", None)), back_line(ctx, key), "success"))
                ctx.hosting.started_back.connect(self.started_back)
        if ctx.preparation is not None:
            ctx.preparation.changed.connect(self.refresh)
        self.trash.changed.connect(self.refresh)
        later(ctx).changed.connect(self.refresh)   # a world on its way out, or back with Undo
        self.refresh()

    def row_clicks_for_empty(self):
        self._empty_click = _EmptyClick(self)
        return self._empty_click

    def completed(self, worlds, error, action):
        # Another step's error while the world loads (Save, Cancel start, an admin command) isn't the start's.
        if action and self.starting_local() and (not error or getattr(self.ctx.hosting, "ended_start", False)):
            self.local_answered(error)
            self.refresh()   # at once, not after any motion as below: its card and its page say the same
            error = ""   # its own page says why, and its card that it didn't finish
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

    def blocked_reason(self, moments=True):
        ctx = self.ctx
        if ctx.hosting is None or ctx.preparation is None:
            return "Hosting isn’t available in this build."
        if ctx.preparation.busy:
            return ("Wait for the server files to finish downloading (usually 10–15 minutes)."
                    if ctx.preparation.doing() == "Downloading" else
                    f"Connect is {ctx.preparation.doing().lower()} the server files.")
        if not ctx.preparation.ready:
            return DRIVE_WORDS.get(ctx.preparation.drive_state) or "Download the server files first."
        if ctx.hosting.busy and moments:
            return BUSY
        active = ctx.hosting.active()
        if active is None and moments:
            return CHECKING
        if active:
            return "Stop the running world first. One world can run at a time."
        return ""

    def host(self, world):
        """Start a world that lives only on this PC. Its own page shows the start, as for a sharever.app world."""
        ctx = self.ctx
        reason = self.blocked_reason()
        if reason:
            ctx.toast(f"{world.title} can’t start yet", reason, "warning")
            return False
        from .start_guard import allow_start
        if not allow_start(ctx, self.window(), None, world.title):
            return False
        self.problem.hide()
        if not ctx.hosting.start(world.key, None, allow_steam_family_sharing=world.allow_steam_family_sharing):
            ctx.toast(f"{world.title} can’t start yet", "Connect is still busy with another task. Try again in a "
                      "moment.", "warning")
            return False
        phase = getattr(getattr(getattr(ctx.hosting, "evidence", None), "phase", None), "name", "")
        self.local_start = start_key(world.key)
        self.web.started_here = (world.title, time.monotonic(), phase, world.key)
        self.web.start_failure = ctx.hosting.start_failure = None
        self.refresh()
        self.show_page(("local", world.key))
        return True

    def show_page(self, key):
        """Open the page of the world with this key, unless it is on screen already."""
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        page = views[HOSTING] if views else None
        if page is not None and getattr(page, "key", None) == key and page.isVisible():
            return
        self.select(key)

    def starting_local(self):
        """True while the start Worlds waits for is of a world that lives only on this PC."""
        started = self.web.started_here
        return bool(started is not None and self.local_start and len(started) > 3
                    and start_key(started[3]) == self.local_start)

    def local_answered(self, error):
        """The local start's step on this PC has ended: ARK loads the world now, or it didn't start."""
        evidence = getattr(self.ctx.hosting, "evidence", None)
        if error:
            self.local_failed(error, FILES)
        elif getattr(evidence, "process_running", None) is False:
            self.web.started_here = None   # nothing came of it, and Connect asks about the save (damaged_save)

    def local_failed(self, reason, step):
        name, _at, _phase, key = self.web.started_here[:4]
        self.web.started_here = None
        self.ctx.hosting.start_failure = {"step": step, "reason": reason, "at": time.time(), "worldId": None,
                                          "key": key, "name": name}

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
            self.web.load(quiet=True)
            QTimer.singleShot(15000, self, then)
        else:
            then()
        self.crew_timer.start()

    def live_tick(self):
        # Also while another app is in front: a world another PC starts must show here within seconds.
        if self.isVisible():
            self.web.refresh(load=True)

    def app_state_changed(self, state):
        # Also on a world's own page: it may have been renamed, or its mods changed, on sharever.app meanwhile.
        page = self.world_page()
        if state == Qt.ApplicationState.ApplicationActive and (self.isVisible() or page is not None and page.isVisible()):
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
        self.signature = None
        self.keep_rows = True   # a sync: rows whose world is the same stay (rebuild_rows)
        if callable(note := getattr(self.ctx.hosting, "note_worlds", None)):
            note(self.web.worlds)
        statuses = {world.get("worldId"): world.get("status") for world in self.web.worlds if world.get("crewName")}
        before, self.crew_statuses = getattr(self, "crew_statuses", None), statuses
        if before and any(before.get(world_id) in ("running", "stopping")
                          and status not in ("running", "stopping", "unknown")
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
        failed, asked = failure_key(failure), start_key(started[3]) if len(started) > 3 else ""
        return not failed or not asked or failed == asked

    def start_step(self):
        """The step of the start under way on this PC (start_steps.current_step), or None."""
        recent = not self.start_over() and time.monotonic() - self.web.started_here[1] < START_PATIENCE_S
        return current_step(self.ctx, requested=recent, local=self.starting_local())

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
            if started is None and phase == "STARTING" and getattr(hosting, "web_kind", None) is None:
                return self.local_start or None   # started again from a good copy (damaged_save)
            return (start_key(started[3]) if started is not None and len(started) > 3 else "") or here or None
        # Pressed, and sharever.app hasn't answered yet: the start card waits for the answer, the world doesn't.
        asked = [uuid_key(world_id) for world_id in self.web.asked_here()] + sorted(self.requested)
        return next((key for key in asked if key), None)

    def ended_here(self, key):
        """True when a start of this world on this PC failed or was cancelled just now: sharever.app's list can
        still say it is starting here until it has heard."""
        for failure in (self.web.start_failure, getattr(self.ctx.hosting, "start_failure", None)):
            if isinstance(failure, dict) and time.time() - (failure.get("at") or 0) < START_PATIENCE_S \
                    and key == failure_key(failure):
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
            world = {**world, "siteStatus": status, "status": "stopped", "startingHere": False}
        if key in self.cancelled and world.get("status") in ("stopped", "error", "needs_attention"):
            last = world.get("lastStartFailure")
            by = last.get("deviceId") if isinstance(last, dict) else None
            if not by or by == self.web.me():   # a later start on another PC failed for a reason of its own
                return after_cancel(world)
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
        if self.steps.step == JOINABLE:
            self.refresh_steps()   # friends can join by now, or it has waited long enough
        elif not self.steps.failed and self.steps.step is not None and self.start_step() is None:
            self.refresh()

    def refresh_steps(self):
        """The start's steps, or why it didn't go ahead, on the world's own page: from the click on Start until
        friends can join (views.start_steps)."""
        self.fill_steps()
        page = self.world_page()
        if page is not None and hasattr(page, "show_start"):
            page.show_start()

    def world_page(self):
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        try:
            return views[HOSTING] if views else None
        except (IndexError, KeyError, TypeError):
            return None

    def failed_start(self, state):
        """The failed start to show, or None: it stays until the next start, a dismiss, or the world runs or is gone."""
        from ..social_qt import is_gone
        for holder in (self.web, self.ctx.hosting):
            failure = getattr(holder, "start_failure", None)
            if isinstance(failure, dict) and is_gone(self.web.social, failure.get("worldId")
                                                     or (failure.get("world") or {}).get("worldId")):
                holder.start_failure = None   # also when it was the only world: failure_resolved needs a list with one
        if self.web.start_failure is not None and failure_resolved(self.web.start_failure, self.web.worlds):
            self.web.start_failure = None
        failure = self.web.start_failure or (getattr(self.ctx.hosting, "start_failure", None) if state is None else None)
        return failure if isinstance(failure, dict) and not self.web.asked_here() else None

    def start_note(self, key):
        """What a world's card says after a Start that didn't go ahead, in the ways that fit there; its page has the
        reason and the next step. () otherwise."""
        blocked = self.web.blocked
        if blocked and key and start_key(blocked.get("worldId")) == key:
            return card_words.problem(blocked.get("title"), blocked.get("name") or "")
        failure = self.failed_start(self.start_step())
        if failure is None or cancelled_words(failure.get("reason")):
            return ()   # the player's own cancel is no news: its page says it
        return (card_words.FAILED,) if key and failure_key(failure) == key else ()

    def still_opening(self):
        """The world is up, but sharever.app doesn't see it yet, so friends can't join: the last step goes on."""
        hosting = self.ctx.hosting
        if self.steps.failed or self.steps.step is None or self.steps_for != getattr(hosting.evidence, "world", None):
            return False
        since = self.steps.step_started if self.steps.step == JOINABLE else None
        if since is not None and time.monotonic() - since > START_PATIENCE_S:
            return False   # the Live tab and the notice in the corner say it from here on
        from .state import LIVE_WAITING, live_line
        return live_line(self.ctx) == LIVE_WAITING

    def fill_steps(self):
        hosting = self.ctx.hosting
        started = self.web.started_here
        phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
        if started is not None and phase in ("STARTING", "RUNNING") and started[2] != phase:
            started = self.web.started_here = (*started[:2], phase, *started[3:])   # a problem from now on is its own
        if self.starting_local() and phase in ("ATTENTION", "CRASHED") and phase != started[2] \
                and hosting.evidence.process_running is False:
            self.local_failed(hosting.evidence.message or "The ARK server stopped before the world was up.", SERVER)
        if self.start_over():
            self.web.started_here = None
        if phase in ("READY", "PLAYING"):
            self.web.start_failure = None
            if hosting is not None:
                hosting.start_failure = None
        self.blocked.set(self.web.blocked)
        # "Getting ready" only once sharever.app accepted the start (started_here), never at the click.
        state = self.start_step()
        failure = self.failed_start(state)
        self.cancelled.discard(self.starting_key())   # a new start: what the site says of it counts again
        if failure is not None:
            self.steps_for = failure_key(failure)
            if cancelled_words(failure.get("reason")):
                self.cancelled.add(self.steps_for)
            self.show_start_failure(failure)
            self.steps_timer.stop()
            return
        if state is None and phase in UP and self.still_opening():
            from .state import LIVE_WAITING
            title = self.ctx.view.world_title() if self.ctx.view is not None else ""
            self.steps.set(f"{title or 'Your world'} is running", (JOINABLE, LIVE_WAITING, None, None))
            self.steps.set_shown_retry(None)
            if not self.steps_timer.isActive():
                self.steps_timer.start()
            return
        self.steps_for = (self.starting_key() or "") if state is not None else ""
        name = (self.start_name(start_key(started[3])) if len(started) > 3 else "") or started[0] \
            if started is not None else ""
        if not name and hosting is not None and getattr(hosting, "evidence", None) is not None:
            kept = getattr(hosting, "world_named", None)
            if kept is None and hasattr(hosting, "engine"):
                kept = hosting.engine.worlds.get
            world = kept(hosting.evidence.world) if kept is not None else None
            name = getattr(world, "title", "") if world is not None else ""
        self.steps.set(f"Starting {name}" if name else "Starting your world", state)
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
        if confirm(self.window(), "Cancel this start?", STOP_STARTING, "Cancel start", destructive=True,
                   cancel="Keep starting"):
            if getattr(self.ctx, "notifier", None) is not None:
                self.ctx.notifier.expect_stop()
            if hosting.stop_starting() is False:
                # Its step ended while the question was open: nothing was cancelled, and nobody is told it was.
                self.ctx.toast("The start couldn’t be cancelled just now", "Connect is in the middle of a step. Try "
                               "again in a moment.", "warning")
            else:
                self.start_join.drop("cancelled")
            self.refresh_steps()

    def start_shown(self):
        """The quiet hidden start's offer: stop it, and start ARK with its window shown on this PC from now on."""
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "stop_starting"):
            return
        if confirm(self.window(), "Start again with the server window shown?",
                   "Connect stops this start. Press Start again and ARK starts with its window shown. You can "
                   "change this in Settings.", "Stop and show the window"):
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

    def not_now(self, world):
        """Why Get ready to host waits, or "": this PC does one start, copy or preparation at a time."""
        world_id = str(world.get("worldId") or "").lower()
        if world_id in {str(one).lower() for one in self.web.starting}:
            return "This world is starting already."
        copying = getattr(getattr(self.ctx, "crew", None), "starting", None)
        if copying is not None:
            return ("This PC is getting this world’s save right now." if str(copying).lower() == world_id else
                    "This PC is getting another world’s save. Wait until it’s here.")
        ready = self.ready_host.working()
        if ready is None:
            return ""
        return ("This PC is getting it ready right now." if str(ready).lower() == world_id else
                "This PC is getting another world ready. Wait until that’s done.")

    def refresh_ready(self):
        """The Get ready to host card: the steps while it runs, where it stopped when it didn't finish."""
        ready = self.ready_host
        world_id = ready.working()
        listed = getattr(self.web.social, "listed_world", None)
        shown = world_id or next((key for key, state in ready.states.items() if state.get("state") == "failed"
                                  and not (callable(listed) and listed(key) is False)), None)   # deleted, or left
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
                                  retry if world is not None else None, None, close=lambda: ready.dismiss(shown),
                                  fix=repair(self.ctx, state.get("reason") or ""))
            self.ready_steps.retry.setVisible(world is not None)
            return
        self.ready_steps.set("", None)

    def started_back(self, key, saved):
        """The start under way has put the world back to the save its creator chose."""
        self.web.backs.pop(str(uuid.UUID(key)), None)
        self.ctx.toast(back_at(getattr(saved, "created_at", None)), GOES_ON, "success")
        self.refresh()

    def show_start_failure(self, failure):
        """The start card in its failed state: the step it stopped at, why, Try again and Details."""
        name = self.start_name(failure_key(failure)) or failure.get("name") or "your world"

        def retry():
            page = self.world_page()
            if page is not None and not page.guard.may_start(retry):
                return   # it asks about that world's changes that aren't saved; Save goes on from here
            local = self.kept_world(failure.get("key"))
            if local is not None:
                self.host(local)   # it clears the failure once it starts; else a note says why not yet
                return
            world = failure.get("world") or next((item for item in self.web.worlds if str(item.get("worldId") or "")
                                                  .lower() == str(failure.get("worldId") or "").lower()), None)
            self.web.start_failure = None
            hosting = self.ctx.hosting
            if hosting is not None:
                hosting.start_failure = None
            if world is not None:
                back = self.web.backs.get(str(world.get("worldId") or "").lower())   # it still goes back to that save
                self.web.start(world if back is None else {**world, "backTo": back})
            self.refresh()

        def details():
            from .start_steps import STEPS
            step = STEPS[max(0, min(len(STEPS) - 1, int(failure.get("step") or 0)))][0]
            when = time.strftime("%H:%M", time.localtime(failure.get("at") or time.time()))
            Dialog(self.window(), f"Starting {name} didn’t finish",
                   f"It stopped at “{step}” at {when}." + "\n\n" + (failure.get("reason") or "") + "\n\nThe save it "
                                                                                                   "replaces stays "
                                                                                                   "as a backup. "
                                                                                                   "Try again "
                                                                                                   "starts over, "
                                                                                                   "but steps "
                                                                                                   "already done go "
                                                                                                   "quickly.", confirm="Close", cancel=None).exec()

        def close():
            self.web.start_failure = None
            hosting = self.ctx.hosting
            if hosting is not None:
                hosting.start_failure = None
            self.steps.set("", None)
            self.refresh()   # its card's line goes too

        quiet = cancelled_words(failure.get("reason"))
        if quiet:
            self.steps.cancel(quiet, retry, close)
            return
        # The card names mods by name; the Workshop number stays in Details. A start never changes the save.
        # Every result card closes (0.4.8: this one stayed with no way to close it).
        reason = failure.get("reason") or ""
        self.steps.fail(f"Starting {name} didn’t finish", int(failure.get("step") or 0),
                        named_reason(self.ctx, reason), retry, details, close=close, safe=True,
                        fix=repair(self.ctx, reason))

    def card_that_starts(self, key):
        """The card of the world with this key while its button can start it now, or None."""
        for (_kind, own), card in self.rows_by_key().items():
            action = getattr(card, "action", None)
            if start_key(own) == key and action is not None and action.isEnabled() and action.text().startswith("Start"):
                return card
        return None

    def kept_world(self, key):
        """The world with this key among those that live only on this PC, or None."""
        return next((world for world in getattr(self.ctx.hosting, "worlds", ()) or () if world.key == key), None) \
            if key else None

    def start_name(self, key):
        """The name of the world a start was for, as its card says it."""
        for world in self.web.worlds:
            if key and uuid_key(world.get("worldId")) == key:
                return world.get("name") or ""
        return ""

    def web_rows(self, local_keys):
        """sharever.app worlds this PC doesn't keep, in the site's order."""
        if not self.web.listed:
            return ()
        return tuple(world for world in self.web.worlds
                     if uuid_key(world.get("worldId")) not in local_keys
                     and not hidden(self.ctx, world_ref(world.get("worldId"))))

    def truth(self, world, summary=None, files=None):
        """What to show of a world: ``world`` is this PC's record of it (None: never ran here), ``summary``
        sharever.app's row (as last listed, unless given)."""
        if summary is None and world is not None:
            summary = self.web.by_id().get(web_world_id(world) or "")
        return WorldTruth(world, summary, self.ctx.hosting, getattr(self.ctx, "client_mods", None), files)

    def refresh(self, *_):
        ctx = self.ctx
        hosting = ctx.hosting
        self.refresh_steps()
        self.refresh_ready()
        worlds = tuple(hosting.worlds) if hosting is not None else ()
        worlds += tuple(getattr(hosting, "web_worlds", ()) or ()) if hosting is not None else ()
        listed = self.web.by_id()   # its worlds by the names they have there, whatever this PC wrote down
        worlds = tuple(named(world, listed.get(web_world_id(world) or "")) for world in worlds)
        web_rows = tuple(self.as_now(world) for world in self.web_rows({world.key for world in worlds}))
        worlds = tuple(world for world in worlds if not hidden(ctx, world_ref(world.key)))   # waiting for its Undo
        evidence = hosting.evidence if hosting is not None else None
        current = evidence.world if evidence is not None and evidence.process_running else None
        reason = standing(self.blocked_reason)   # busy for a moment changes no card: a press says so
        crew = getattr(ctx, "crew", None)
        pulling = getattr(crew, "pulling", None) if crew is not None else None
        web = self.web.listed
        signature = (tuple((w.key, w.title, w.map, w.has_verified_save, w.allow_steam_family_sharing, w.studio,
                            w.managed_epoch, deleted_on_web(ctx, w)) for w in worlds),
                     current, evidence.phase if evidence else None, reason,
                     web_requests(ctx), tuple(sorted(self.requested)), web, steady(self.web.worlds),
                     tuple(sorted(self.web.starting)), pulling[0] if pulling else None,
                     (standing(host_blocked_reason, ctx), appearing_offline(ctx)) if web else "",
                     self.starting_key(), steady(self.as_now(world) for world in self.web.worlds),
                     self.joinable_signature(web), self.start_notes(), self.mod_counts(web), self.leaving_signature(),
                     hidden_refs(ctx))
        prep = ctx.preparation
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
                self.files_text.setText(f"{prep.doing()} the ARK server files…")
                self.files_action.setText("View progress")
            elif prep.failed and not prep.ready and not prep.work:
                self.files_text.setText("The check of the ARK server files didn’t finish." if prep.checking else
                                        "The ARK server files couldn’t be downloaded.")
                self.files_action.setText("See why")
            elif not prep.ready and prep.drive_state:
                self.files_text.setText(DRIVE_WORDS[prep.drive_state])
                self.files_action.setText("Get this PC ready")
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
        if self.isVisible() and QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            # A press is on its way: a card built again under it lost the click. The rows follow once it is let go.
            if not self.after_press.isActive():
                self.after_press.start()
            return
        if self.signature is None and not getattr(self, "keep_rows", False):
            # Something no signature holds changed (a ready-to-host copy, a filter, access settings): every row
            # is built again. Otherwise only the rows whose world changed are (rebuild_rows).
            self.row_cache, self.row_order = {}, None
        self.keep_rows = False
        self.signature = signature
        self.rebuild_rows(ctx, worlds, web_rows, web, current, reason)

    def save_on_its_way(self, key):
        """True while this world's newest save comes over from a crew PC (before its start): the card shows how far."""
        pulling = getattr(getattr(self.ctx, "crew", None), "pulling", None)
        return bool(pulling) and uuid_key(pulling[0]) == key

    def start_notes(self):
        """What the cards say about the last Start that didn't go ahead: (world key, its line), or ()."""
        blocked, failure = self.web.blocked, self.failed_start(self.start_step())
        keys = {start_key(blocked.get("worldId"))} if blocked else set()
        keys |= {failure_key(failure)} if failure is not None else set()
        return tuple((key, self.start_note(key)) for key in sorted(keys))

    def change_picture(self, key, anchor):
        """The world picture picker under the world's picture (round 2, step 9)."""
        from .picture_picker import open_picker
        return open_picker(self.window(), key, anchor)

    def prune_pictures(self, worlds, web):
        """Forget the pictures of worlds that are gone, once the site's list has loaded without an error."""
        pictures = getattr(self.window(), "pictures", None)
        if pictures is None or not web or self.web.loading or not self.web.loaded_at or self.web.error:
            return
        if getattr(self.web.social, "worlds_whole", True) is False:
            return   # a world was left out of the list: one it doesn't name may still be there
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
        joined, under the same page-wide state (why hosting is blocked for good …). What runs here, its phase and
        what is on its way belong to the one world they are about (0.5.6): a press used to build every card again,
        and the world's page with them."""
        word = ctx.view.status()[:2] if ctx.view is not None else ("Stopped", "neutral")
        summaries = {key: self.as_now(world) for key, world in self.web.by_id().items()} if web else {}
        kinds = self._groups(worlds, web_rows, summaries)
        wanted = [self.group in ("all", kind) for kind in kinds]
        shared = (reason, web, tuple(self.signature[i] for i in PAGE_WIDE) if self.signature else None)
        joining = bool(getattr(ctx.hosting, "joining", False))
        target = getattr(getattr(ctx.view, "evidence", None), "join_target", None) is not None
        mods_of = (lambda summary: self.mods_read(summary) if summary and web else None)
        plans = []
        for world, keep in zip(worlds, wanted):
            if keep:
                world_id = web_world_id(world)
                summary = self.stopped_here(world, summaries.get(world_id or ""))
                own = ((world.key, world.title, world.map, world.has_verified_save, world.allow_steam_family_sharing,
                        world.studio, world.managed_epoch, deleted_on_web(ctx, world)),
                       steady([summary]) if summary else None, mods_of(summary), self.can_join(world_id, web),
                       self.leaving_words(world_id), self.starts_now(world, summary),
                       self.start_note(start_key(world.key)), self.save_on_its_way(world.key),
                       world.key in self.requested, (word, target, joining) if world.key == current else None,
                       self.button_look(summary) if summary and world.key != current else None)
                plans.append((("here", world.key), own, lambda w=world, s=summary: self.world_row(
                    w, w.key == current, word, reason, s)))
        for world, keep in zip(web_rows, wanted[len(worlds):]):
            if keep:
                world_id = world.get("worldId")
                own = (steady([world]), mods_of(world), self.can_join(world_id, web),
                       self.leaving_words(world_id), self.start_note(uuid_key(world_id)),
                       self.save_on_its_way(uuid_key(world_id)), self.button_look(world))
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
        # Rows change in one frame, at their real heights: a Refresh never shows a half-built or empty list.
        with still(self):
            self.place_rows(cache, built, order, same)
            self.row_cache, self.row_order = built, order
            self.update_inspector()
            if self.isVisible():
                self.card_sizer.settle()
        self.follow_page()

    def button_look(self, summary):
        """What a sharever.app world's main button says and why, as its card would show it now."""
        action = self.web.play_button(summary)
        if action is None:
            return None
        look = (action.text(), action.isEnabled(), action.toolTip(), action.property("why"))
        action.deleteLater()
        return look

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
                    new.line.hover.follow(old.line.hover)   # the pointer is still on it: lit all along
                    old.hide()
                    old.deleteLater()
        else:
            kept = {id(entry[1]) for entry in built.values()}
            while self.list_layout.count():   # take everything out; kept cards go back in their new place
                # removeWidget, never takeAt: that left Qt's old item of a kept card alive, and Qt told only that
                # one of a new height. The grid kept the card's height from before for good: gaps between the cards
                # and a page over twice as tall as its cards, or the bottom of each card cut off (23 Dec).
                widget = widget_at(self.list_layout, 0)
                self.list_layout.removeWidget(widget)
                if id(widget) not in kept:
                    widget.hide()   # a dropped card: gone at once, not after the next paint
                    widget.deleteLater()
            columns = self.columns_shown = self.grid_columns()
            for index in range(4):
                self.list_layout.setColumnStretch(index, 1 if index < columns else 0)
            for index, key in enumerate(order):
                self.list_layout.addWidget(built[key][1], index // columns, index % columns)
        for entry in built.values():
            entry[1].show()
            self.card_sizer.watch(entry[1])
        self.card_sizer.later()

    def running_line(self, said, place):
        """The world running here ("The Island · 3 players"); it changes in place with every refresh."""
        view = getattr(self.ctx, "view", None)
        if view is None or not hasattr(view, "running"):
            return

        def now():
            if not view.running:
                return ()
            evidence = view.evidence
            up = view.status()[0] in ("Hosting", "Saving")
            return card_words.line(place, *card_words.players(getattr(evidence, "players", None) if up else None))

        said.put(NOW, now)

        def update():
            said.refresh()

        update.sentence = True   # refresh calls these too (cheap: no disk, no network)
        self.__dict__.setdefault("live_updates", []).append(update)

    def running_save(self):
        """Where the save of the world running here is, and from when; "" while Connect doesn't know."""
        view = getattr(self.ctx, "view", None)
        if view is None or not getattr(view, "running", False):
            return ""
        if view.status()[0] == "Saving":
            return "Saving now"
        when = getattr(view.evidence, "saved_at", None)
        return saved_here_words(when) if isinstance(when, (int, float)) and when > 0 else ""

    @staticmethod
    def say_why(said, action, place):
        """A world that can't be started or joined now says why under its name (its button's tip, or the reason the
        button carries), unless the card has something newer to say. Its page shows the whole of it."""
        if not action.isEnabled():
            reason = action.property("why") or tip_words(action.toolTip())   # its words, never the escaped tip
            said.put(WHY, card_words.line(place, *card_words.why_not(reason)))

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
            widget = widget_at(self.list_layout, index)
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

    def card_menu_at(self, key, point):
        """The right-click menu of a card (0.5.6)."""
        rows = self.rows_by_key()
        key = next((k for k in rows if repr(k) == key), None) if isinstance(key, str) else key
        if key in rows:
            open_menu(self, rows[key], point)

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

    def put_facts(self, line, band, world_id, save, mods):
        """The card's facts on its picture; they follow the save's and the mods' news in place."""
        facts = BandFacts(line, band, lambda: (card_words.saved(save() if save else ""), "neutral"),
                          mods or (lambda: ("", "neutral")))
        self.mod_lines[world_id] = line.facts = facts
        self.__dict__.setdefault("live_updates", []).append(facts.refresh)

    def refresh_mods(self):
        for line in self.mod_lines.values():
            line.refresh()
        if self.signature is not None and self.signature[-2] != self.mod_counts(self.web.listed):
            self.refresh()   # a world's mods changed: its row says so now

    def mod_counts(self, web):
        """The mods each listed world has, as far as known (rows show how many)."""
        return tuple(self.mods_read(world) for world in self.web.worlds) if web else ()

    def mods_read(self, summary):
        """(how many mods, their ids once the list itself was read) of a sharever.app world."""
        truth = self.truth(None, summary)
        return truth.mods, truth.listed

    def joinable_signature(self, web):
        """Which listed worlds can be joined right now, and whether a join is already on its way."""
        if not web:
            return ()
        from .network import in_world
        running = [w.get("worldId") for w in self.web.worlds
                   if w.get("status") == "running" and not w.get("hostIsThisDevice")]
        return (tuple(bool(joinable(self.ctx, world_id)) for world_id in running),
                bool(getattr(self.ctx.hosting, "joining", False)), in_world(self.ctx))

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
                            else "Starting…" if waiting else "Start",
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
                "This PC hosts it from the newest save, and your crew can join as soon as it’s running.",
                "Start"):
            return
        from .start_guard import allow_start
        if not allow_start(self.ctx, self.window(), copy.world_id, copy.title):
            return

        def done(epoch, error, code):
            self.crew_signature = None
            if error is None:
                if not on_world_page(self.ctx):
                    self.ctx.toast(f"Starting {copy.title} here", "Sharever is getting this PC ready. The world’s "
                                   "page shows each step.", "success")
            elif code == "needs_latest_save" and not continue_from_last:
                when = saved_text(copy.saved_at).removeprefix("from ") or "your copy"
                if confirm(self.window(), "Your copy isn’t the newest save",
                           f"{error} If the host’s PC stays off, you can go on from your copy. What was played after "
                           f"{when} may be lost.",
                           "Continue from my copy", picture=world_picture(getattr(copy, "map", ""))):
                    self.start_here(copy, continue_from_last=True)
            elif code == "stuck_unconfirmed" and not continue_from_last:
                # 2.13: the last host's final save never came. Continue from the last save sharever.app knows,
                # or wait for that PC (Not now).
                if confirm(self.window(), "The last save hasn’t arrived",
                           f"{error} Wait for that PC, or go on from the last save Sharever knows. What was played "
                           "after it is lost.",
                           "Continue from last save", picture=world_picture(getattr(copy, "map", ""))):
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
        """While such a start runs (the latest save may be on its way from a crew PC), show its progress: the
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
        band = widget_at(box, 0) if box.count() else None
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
        words, name = layout_at(box, 1) if box.count() > 1 else None, None
        if words is not None:
            words.setContentsMargins(20, 0, 20, 0)
        layout.setContentsMargins(20, 0, 20, 0)
        tag = next((widget_at(layout, i) for i in range(layout.count())
                    if isinstance(widget_at(layout, i), Pill)), None)
        if tag is not None and tag.text.text() == "Hosting":
            tag.text.setText("Running")   # the plan's state names: Running, Stopped, Starting …
        if tag is not None:
            tag.setProperty("card", True)   # the board's bordered pill (design review 15)
            tag.dot.setVisible(tag.property("tone") != "neutral")
            repolish(tag)
            repolish(tag.text)
        if tag is not None:
            layout.removeWidget(tag)
            line.state_place = StatePlace(line, band, tag)   # on the picture, so the name has the whole line
        if words is not None:
            # build12 (the owner): a card with fewer lines (no save line) spread its name and map down the spare
            # height, so names stood lower than the next card's. The words keep to the top.
            words.addStretch(1)
            name = widget_at(words, 0) if words.count() else None
            if name is not None:
                name.setProperty("elides", True)   # a name longer than the card ends in "…", whole on hover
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
            widget = widget_at(layout, index)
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
                if layout_at(box, index) is layout:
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
        holder.key, holder.action, holder.badge, holder.line = key, action, band, line
        holder.go, holder.title = None, name.text() if name is not None else ""
        if not CARD_BUTTONS:
            add_button(self, holder, box)   # 0.5.6: Start and join, or Join, on the card again
        line.setObjectName("worldCard")
        line.hover = HoverFill(line)   # its fill fades on hover; the border and size never change
        line.setCursor(Qt.CursorShape.PointingHandCursor)
        line.setProperty("rowKey", repr(key))
        line.setToolTip("Open this world’s page")
        holder.menu = getattr(line, "menu", None)
        holder.build_details, holder.tag = build, tag
        holder.saves = []
        return holder

    def web_details(self, world, panel):
        """Overview of a sharever.app world that was never on this PC."""
        world_overview.web_overview(self, world, panel)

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
        """Overview of a world kept on this PC."""
        world_overview.local_overview(self, world, panel)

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
        name, world_id = world.get("name") or "World", world.get("worldId")
        words.addWidget(OneLine(name, "row-title"))
        said = CardLine()
        words.addWidget(said)
        truth = self.truth(None, world)
        count, style = truth.mods, truth.style
        place = map_name(world.get("mapId") or "")
        place = "" if place == name else place   # never the same twice on a card
        said.put(INFO, card_words.line(place, style_words(style)))
        leaves = self.say_leaving(said, world_id)
        line.setProperty("leaving", world_id if leaves else "")   # what Stay or leave… asks about
        # Starting here: only that, on every step (its page has the steps); elsewhere, the step sharever.app names.
        here = world.get("status") in STARTING and starts_here(world)
        elsewhere = (world.get("hostName") or "") if (world.get("status") == "running"
                                                     and not world.get("hostIsThisDevice")) else None
        said.put(NOW, where_words(place, world, here))
        lock = start_lock(world)
        stuck = lock is not None and lock.get("reason") != "starting" and world.get("status") not in ("running",)
        note = self.start_note(uuid_key(world_id)) or world.get("statusNote") or last_start_failure_text(world)
        if isinstance(note, str):
            note = card_words.problem(note, name)
        if not note and stuck:
            note = (card_words.CLEARABLE if lock.get("clearable") is True else card_words.STUCK,)
        if note:
            said.put(NOTE, card_words.line(place, *note), "warning-small")
        ready = bool(world.get("crewName") and self.ready_host.row_text(world))   # nothing left to get for a Start here
        copies = bool(world.get("crewName") and (not here or self.save_on_its_way(uuid_key(world_id)))
                      and crew_words(self.ctx, world_id, elsewhere))

        def save():
            """Where its newest save is: as the crew's PCs know it, else as sharever.app does."""
            host = world.get("hostName") if not world.get("hostIsThisDevice") else None
            return self.running_save() if world.get("hostIsThisDevice") and world.get("status") == "running" else (
                crew_words(self.ctx, world_id, elsewhere) if world.get("crewName") else "") or web_save_words(world) or (
                f"Newest save on {pc_words(host)}")

        self.put_facts(line, badge, world_id, save, lambda: mods_fact(
            self.ctx, world_id, world, bool(world.get("hostIsThisDevice")), count))
        controls = self.row_columns(layout, words)
        status = world.get("status") or ""
        pill = RunPill(pill_text(world), STATUS_TONES.get(status, "neutral"))
        pill.setToolTip(plain_tip(world.get("statusNote") or status_text(world)))
        controls.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
        more = button("More", None, "ghost")
        more.setAccessibleName(f"More for {name}")
        menu = PopMenu(more)
        menu.addAction("Change picture…").triggered.connect(
            lambda checked=False, k=world.get("worldId"), b=badge: self.change_picture(k, b))
        if copies:
            menu.addAction("Save copies…").triggered.connect(lambda checked=False, w=world: self.show_handover(
                w.get("worldId"), w.get("name") or "World", w.get("hostName")))
        if self.web.can_get_latest(world) and not ready:
            # Start does all of it by itself; this does every step but the start ahead of time (0.4.8).
            fetch = menu.addAction("Get ready to host")
            fetch.setToolTip("Gets the newest save, the server files and the mods ready, so Start is quick.")
            menu.aboutToShow.connect(lambda a=fetch, w=world: refuse(a, self.not_now(w)))   # as it is then
            refuse(fetch, self.not_now(world))
            fetch.triggered.connect(lambda checked=False, w=world: self.get_ready(w))
        if world.get("crewName"):
            from .save_menu import add_save_actions
            add_save_actions(menu, self, world, name)   # Send save to…, Get newest save, Check save, Reset status
        local = self.web_world(world)
        if local is not None:
            # Also before the first start: the password is kept on this PC and used whenever it hosts the world.
            locked = menu.addAction("Server password and players…")
            locked.setToolTip("Set a server password and the player limit for this PC.")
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
            self.say_why(said, action, place)
        line.setAccessibleName(f"{name}, {status_text(world)}")
        if world.get("hostIsThisDevice") and world.get("status") == "running":
            self.running_line(said, place)
        holder = self.expandable(("web", world.get("worldId")), line, controls,
                                 lambda panel, w=world: self.web_details(w, panel))
        holder.inspect = (name, world.get("mapId") or "", status_text(world))
        holder.source = ("web", world)   # the world page's tabs read it (Worlds step 1)
        model_pill(self.ctx, holder)
        if copies:
            holder.saves.append((("Save copies", "Save copies…", "The newest save of this crew world, kept on "
                                  "the PCs that host it."), lambda checked=False, w=world: self.show_handover(
                w.get("worldId"), w.get("name") or "World", w.get("hostName"))))
        return holder

    def world_row(self, world, is_current, word, reason, summary=None):
        line = QWidget()
        layout = QHBoxLayout(line)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(14)
        truth = self.truth(world, summary)   # what sharever.app says of its worlds, not this PC's last start of them
        badge = map_badge(truth.map, 44, world=world.key)
        layout.addWidget(badge)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(OneLine(world.title, "row-title"))
        place = map_name(truth.map) if map_name(truth.map) != world.title else ""   # never the same twice on a card
        fresh = world.studio and world.managed_epoch is None and not world.has_verified_save
        from ..social_qt import is_gone
        left = (world.studio and summary is None and not is_current and not deleted_on_web(self.ctx, world)
                and is_gone(getattr(self.web, "social", None), web_world_id(world)))   # its saves here are what's left
        deleted = left or deleted_on_web(self.ctx, world)
        starting = not deleted and self.starts_now(world, summary)
        # Kept here, but another PC runs it: the site's words and its host, never this PC's "Ready" (23 Dec).
        away = summary if not (is_current or starting or deleted) and maybe_elsewhere(summary) else None
        state_word = "Starting" if starting else word[0] if is_current else ""
        # One line under the name: the map and one more thing. Where it was made, gamma, Family Sharing: on its page.
        said = CardLine()
        words.addWidget(said)
        said.put(INFO, card_words.line(place, *(("you’re not in it any more", "you left it") if left else
                                                ("deleted on Sharever",) if deleted else (style_words(truth.style),))))
        web_id = web_world_id(world)
        leaves = self.say_leaving(said, web_id)
        line.setProperty("leaving", web_id if leaves else "")
        host = (away.get("hostName") or "") if away is not None and away.get("status") == "running" else None
        if starting:
            said.put(NOW, where_words(place, None, True))   # its page has the steps
        elif is_current:
            self.running_line(said, place)
        elif away is not None:
            said.put(NOW, where_words(place, away))
        if not starting:
            note = self.start_note(start_key(world.key))
            said.put(NOTE, card_words.line(place, *note) if note else (), "warning-small")
        copies = bool(world.studio and (not starting or self.save_on_its_way(world.key))
                      and crew_words(self.ctx, web_id, host))

        when = saved_here(world)

        def save():
            """Where its newest save is: here while it runs here, else as the crew's PCs know it, else what is here."""
            found = self.running_save() if is_current else ""
            if not found and world.studio and not deleted:
                found = crew_words(self.ctx, web_id, host)
            if not found and away is not None:
                found = f"Newest save on {pc_words(away.get('hostName'))}"
            return found or (saved_here_words(when) if world.has_verified_save else no_save_words(world, summary))

        self.put_facts(line, badge, web_id or world.key, save, lambda: mods_fact(
            self.ctx, web_id if not deleted else None, self.web.by_id().get(web_id), away is None, truth.mods))
        controls = self.row_columns(layout, words)
        if is_current:
            controls.addWidget(RunPill(*word), 0, Qt.AlignmentFlag.AlignVCenter)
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
            controls.addWidget(RunPill("Local copy", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
            action = button("Backups", lambda checked=False, w=world: self.show_backups(w), "secondary")
            action.setToolTip("You’re not in this world any more. Its saves stay on this PC until you delete it here."
                              if left else
                              "This world was deleted on Sharever. Its saves stay on this PC until you delete it here.")
        elif world.studio and summary is not None:
            status = summary.get("status") or ""
            controls.addWidget(RunPill(pill_text(summary), STATUS_TONES.get(status, "neutral")), 0,
                               Qt.AlignmentFlag.AlignVCenter)
            action = self.web_button(summary)
        elif world.studio:
            controls.addWidget(RunPill("Not started yet" if fresh else "Stopped", "neutral"), 0,
                               Qt.AlignmentFlag.AlignVCenter)
            if web_requests(self.ctx):
                waiting = world.key in self.requested
                action = button("Starting…" if waiting else "Start",
                                lambda checked=False, w=world: self.request_start(w), "primary", "Play")
                action.setEnabled(not waiting)
                action.setProperty("web", True)
                action.setToolTip(plain_tip(f"Starts {world.title} on this PC."))
            else:
                action = button("Start", lambda checked=False: None, "primary", "Play")
                action.setEnabled(False)
                action.setToolTip("Connect is still connecting to Sharever. Start works in a few seconds.")
        else:
            controls.addWidget(RunPill("Stopped", "neutral"), 0, Qt.AlignmentFlag.AlignVCenter)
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
        if copies:
            menu.addAction("Save copies…").triggered.connect(
                lambda checked=False, w=world: self.show_handover(web_world_id(w), w.title))
            from .save_menu import add_save_actions
            add_save_actions(menu, self, {"worldId": web_world_id(world), "name": world.title}, world.title)
        menu.addSeparator()
        theirs = world.studio and summary is not None and summary.get("role") not in (None, "owner")
        delete = menu.addAction("Remove from this PC" if theirs else "Delete world")
        refuse(delete, delete_blocked_reason(self.ctx, world, is_current))
        menu.aboutToShow.connect(lambda a=delete, w=world, current=is_current: refuse(
            a, delete_blocked_reason(self.ctx, w, current)))
        delete.triggered.connect(lambda checked=False, w=world: self.delete_world(w))
        more.clicked.connect(menu.open)
        more.popup_menu = menu
        line.menu = menu
        controls.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)
        if action is not None:
            action.setAccessibleName(f"{action.text()} {world.title}")
            self.style_action(action)
            self.say_why(said, action, place)
            action.setMinimumWidth(ACTION_WIDTH)
            controls.addWidget(action, 0, Qt.AlignmentFlag.AlignVCenter)
        holder = self.expandable(("local", world.key), line, controls, (
            lambda panel, w=away: self.web_details(w, panel)) if away is not None else (
            lambda panel, w=world: self.local_details(w, panel)))
        holder.inspect = (world.title, truth.map, status_text(away) if away is not None else state_word)
        holder.source = ("web", away) if away is not None else ("local", world)
        # Also a sharever.app world: its page's Settings, Mods and People are the site's, as before its first start.
        holder.web_summary = summary if world.studio and not deleted else None
        holder.deleted_on_web = bool(deleted)
        if not deleted:
            model_pill(self.ctx, holder, state_word)
        holder.saves.append((("Backups", "Backups…", "Copies of this world’s save that Connect keeps on this PC. Restore "
                              "one to go back in time."), lambda checked=False, w=world: self.show_backups(w)))
        if copies:
            holder.saves.append((("Save copies", "Save copies…", "The newest save of this crew world, kept on the "
                                  "PCs that host it."), lambda checked=False, w=world: self.show_handover(
                web_world_id(w), w.title)))
        return holder

    def show_details(self, world):
        DetailsDialog(self.window(), self.ctx, world, self.web.by_id().get(web_world_id(world) or "")).exec()

    # A leave that waits for this PC's save to go back (build27, save_guard.PendingLeaves)
    def leaving_words(self, world_id):
        """("Leaving · the save goes back when …", what is happening or why the last try failed), or None."""
        leaving = getattr(self.ctx, "leaving", None)
        if leaving is None or not world_id:
            return None
        try:
            key, _entry = leaving.for_world(world_id)
            found = leaving.words(key, world_id) if key else None
        except Exception:   # noqa: BLE001 - the row draws without the line
            return None
        return found if found and found[0] else None

    def leaving_signature(self):
        leaving = getattr(self.ctx, "leaving", None)
        try:
            return tuple(sorted((key, *leaving.words(key), *(
                leaving.words(key, world["worldId"])[0] for world in entry["worlds"]))
                for key, entry in leaving.entries.items())) if leaving else ()
        except Exception:   # noqa: BLE001
            return ()

    def say_leaving(self, said, world_id):
        """The card of a world that is being left says that and nothing else: its line, and Stay or leave… for its
        button, which tells the rest. True when it is one."""
        found = self.leaving_words(world_id)
        if found:
            said.put(LEAVING, (found[0], found[0].partition(" · ")[0]), "warning-small")
        return bool(found)

    def decide_leave(self, world_id):
        """Stay or leave…: the same question as on the world's page, or on Friends for a crew."""
        from .save_first import STAY_CREW, STAY_WORLD, stay
        leaving = getattr(self.ctx, "leaving", None)
        key, entry = leaving.for_world(world_id) if leaving is not None else (None, None)
        if key and stay(self.window(), self.ctx, key, entry["name"],
                        STAY_CREW if entry["kind"] == "crew" else STAY_WORLD):
            self.refresh()

    def delete_world(self, world):
        ctx = self.ctx
        blocked = delete_blocked_reason(ctx, world, False)
        if blocked and blocked != STOP_RUNNING:
            return
        # Never refused over the newest save (build27): unless it is known to be safe elsewhere the dialog offers
        # Send the save first or Keep a copy beside Delete anyway, and goes on by itself once the save is confirmed
        # received or the copy is checked.
        world_id = web_world_id(world)
        if not world_id:   # a world made on this PC: no crew, only its own backup
            self.ask_delete(world, None)
            return
        if deletes_everywhere(self, world):
            from .world_menu import delete_both
            delete_both(ctx, self.window(), self.web, world_id, world.title, lambda: "", self.show_worlds)
            return
        decide_first(ctx, [(world_id, world.title)], lambda where: self.ask_delete(world, where))

    def show_worlds(self):
        from .common import WORLDS
        self.ctx.open_view(WORLDS)

    def remove_here(self, world):
        """Only this PC's copy goes; the world stays in the account. Its save is backed up first, as always."""
        blocked = delete_blocked_reason(self.ctx, world, False)
        if blocked and blocked != STOP_RUNNING:
            return
        world_id = web_world_id(world)
        decide_first(self.ctx, [(world_id, world.title)], lambda where: self.ask_delete(world, where))

    def ask_delete(self, world, where):
        ctx = self.ctx
        blocked = delete_blocked_reason(ctx, world, False)   # as it is now
        if blocked and blocked != STOP_RUNNING:
            return
        only_here = where is not None and not all_safe(where, [(web_world_id(world), world.title)])
        if not only_here and not blocked:   # nothing can be lost: one press, then Undo
            self.delete_soon(world)
            return
        dialog = DeleteWorldDialog(self.window(), world, deleted_on_web(ctx, world), only_here, ctx=ctx,
                                   running=bool(blocked), where=where)
        if dialog.exec() != Dialog.DialogCode.Accepted or dialog.running:
            return
        if delete_blocked_reason(ctx, world, False):   # a world started while the dialog was open
            return
        self.problem.hide()
        if ctx.hosting.delete_world(world.key):
            ctx.toast(f"Deleting {world.title}", "A backup of its saves is kept on this PC.", "info")

    def delete_soon(self, world):
        from .world_menu import once_free
        ctx = self.ctx
        account = world.studio and not deleted_on_web(ctx, world)

        def send(entry):
            def go():
                if not ctx.hosting.delete_world(world.key):
                    entry.finish(False)
                    ctx.toast(f"{world.title} wasn’t deleted", BUSY, "warning")
                    return
                self.when_done(lambda: entry.finish(world.key not in {
                    w.key for w in (*ctx.hosting.worlds, *(getattr(ctx.hosting, "web_worlds", None) or ()))}))

            def held(why):
                entry.finish(False)
                ctx.toast(f"{world.title} wasn’t deleted", why, "warning")

            once_free(self, lambda: delete_blocked_reason(ctx, world, False), go, held)

        # A world that stays in the account stays in the list too, so nothing is taken off the page before it is done.
        later(ctx).add([("copy", world.key)] if account else [world_ref(world.key)],
                       f"{world.title} removed from this PC" if account else f"{world.title} deleted",
                       "It stays in your Worlds list." if account else "You can bring it back from Recently deleted.",
                       send)
        if not account:
            self.show_worlds()

    def when_done(self, then):
        """``then()`` once the hosting step under way is over."""
        if self.ctx.hosting.busy:
            QTimer.singleShot(200, self, lambda: self.when_done(then))
        else:
            self.deleted_signature = None
            then()

    def bring_back(self, world):
        ctx = self.ctx
        if ctx.hosting is None or ctx.hosting.busy or ctx.hosting.active() is not False:
            return
        self.problem.hide()
        if ctx.hosting.restore_deleted(world):
            ctx.toast(f"Bringing back {world.title}", "Connect puts back its newest backup. This usually takes "
                                                      "under a minute.", "info")

    def bring_back_account(self, row, world):
        """Back in the account first, then its save on this PC, when there is one."""
        ctx, name = self.ctx, row.get("name") or (world.title if world is not None else "World")

        def back(error):
            if error:
                ctx.toast(f"Couldn’t bring back {name}", error, "error")
                return
            self.web.loaded_at = 0.0
            self.web.refresh(load=True)
            if world is None:
                ctx.toast(f"{name} is back", "Players you invited one by one may need a new invite.", "success")
                return
            hosting = ctx.hosting
            if hosting is not None and hosting.restore_deleted(world):
                ctx.toast(f"Bringing back {name}", "It’s in your account again. Connect puts back its newest save now.",
                          "info")
            else:   # a hosting step runs: its row stays for the save
                ctx.toast(f"{name} is back in your account", "Its save is still under Recently deleted: choose Bring "
                          "back there once Connect isn’t busy.", "warning")

        self.trash.restore(row, back)

    def purge_account(self, row, world):
        ctx, name = self.ctx, row.get("name") or (world.title if world is not None else "World")
        if not confirm(self.window(), f"Delete {name} for good?",
                       "It goes from your account" + (" and its backups from this PC" if world is not None else "")
                       + ". You can’t bring it back afterwards.", "Delete forever", destructive=True,
                       picture=world_picture(row.get("mapId") or getattr(world, "map", ""))):
            return

        def gone(error):
            if error:
                ctx.toast(f"{name} wasn’t deleted for good", error, "error")
                return
            if world is not None and ctx.hosting is not None:
                ctx.hosting.purge_deleted(world)
            self.forget_saves(row["worldId"])

        self.trash.purge(row, gone)

    def delete_forever(self, world):
        ctx = self.ctx
        if ctx.hosting is None or ctx.hosting.busy or ctx.hosting.active() is not False:
            return
        if not confirm(self.window(), f"Delete {world.title} for good?", self.forever_words(world),
                       "Delete forever", destructive=True, picture=world_picture(world.map)):
            return
        self.problem.hide()
        last = self.last_copy(world)
        if ctx.hosting.purge_deleted(world):
            ctx.toast(f"Deleting {world.title}", "Connect removes its backups from this PC.", "info")
            if world.studio and (last or ctx.hosting.web_deleted(world) is True):
                self.forget_saves(web_world_id(world))   # else its crew may still ask this PC for the packed one

    def forget_saves(self, world_id):
        """The packed saves of a world deleted for good go from this PC as well."""
        from ..save_tools import forget_saves
        try:
            forget_saves(getattr(self.ctx, "crew", None), world_id)
        except Exception:   # noqa: BLE001 - the world itself is gone; only files nobody sees may stay
            log.exception("The packed saves of a deleted world couldn't be removed")

    def last_copy(self, world):
        """True when this PC made the world's newest save and no other PC confirmed having it."""
        if not world.studio:
            return False
        from .save_menu import only_newest_here
        try:
            return only_newest_here(getattr(self.ctx, "crew", None), web_world_id(world)) is True
        except Exception:   # noqa: BLE001 - not known: the words as before
            return False

    def forever_words(self, world):
        """What Delete forever asks. When this PC made the world's newest save and no other PC confirmed having it, it
        says that this is the last copy (25 Dec review: it said "Copies on other PCs stay" without looking)."""
        if self.last_copy(world):
            return (f"No other PC has the newest save of {world.title}. This deletes its last copy, and it can’t be "
                    "brought back.")
        return (f"You can’t bring {world.title} back from this PC afterwards. Copies on other PCs stay.")

    def refresh_deleted(self, keys, reason):
        hosting = self.ctx.hosting
        if hosting is None or not hasattr(hosting, "deleted_worlds"):
            self.deleted_card.hide()
            return
        if self.isVisible():
            self.trash.read()
        busy = bool(hosting.busy or hosting.active() is not False)
        signature = (keys, busy, self.trash.rows())
        if signature == self.deleted_signature:
            return
        self.deleted_signature = signature
        # Reading the list walks a folder and every world in it: on a thread (20 Dec: it ran on the UI thread
        # after every hosting poll, every 2.5 s, and held a moving fold). The rows change only when it did.
        from ..background import read_later
        read_later(self, "deleted", lambda: list(hosting.deleted_worlds()[:10]),
                   lambda found, busy=busy: self.show_deleted(found, busy))

    def show_deleted(self, found, busy):
        site = {trash_key(row.get("worldId")): row for row in self.trash.rows()}
        shown = [(world.key, at, seq) for world, at, seq in found], tuple(site.values())
        if shown == getattr(self, "_deleted_shown", None) and busy == getattr(self, "_deleted_busy", None) \
                and self.deleted_card.isVisible() == bool(found or site):
            return
        self._deleted_shown, self._deleted_busy = shown, busy
        hosting = self.ctx.hosting
        self.deleted = found
        here = {world.key: world for world, _at, _seq in found}
        tiles = [self.account_tile(row, here.get(key), busy) for key, row in site.items()]   # they go on their own: first
        for world, _at, seq in found:
            if world.key not in site:
                place = map_name(world.map)
                tiles.append(deleted_tile(
                    world.title, place, busy,
                    lambda w=world: self.bring_back(w),
                    (lambda w=world: self.delete_forever(w)) if hasattr(hosting, "purge_deleted") else None,
                    saved=seq is not None))
        if tiles:
            self.deleted_card.fill(tiles, DELETED_ACCOUNT_TEXT if self.trash.live else DELETED_TEXT)
        self.deleted_card.setVisible(bool(tiles))

    def account_tile(self, listed, world, busy):
        """A world sharever.app still keeps: how long, back, or gone now. ``world``: its copy deleted here, if any."""
        place = map_name(listed.get("map") or (world.map if world is not None else ""))
        return deleted_tile(listed.get("name") or "World", place,
                            busy and world is not None,   # without a copy here nothing on this PC has to wait
                            lambda: self.bring_back_account(listed, world), lambda: self.purge_account(listed, world),
                            days=days_left(listed))

    def request_start(self, world):
        social = getattr(self.ctx, "social", None)
        if not web_requests(self.ctx) or world.key in self.requested:
            return
        key, title = world.key, world.title
        here = (self.web.by_id().get(str(web_world_id(world) or "").lower()) or {}).get("hostIsThisDevice")
        from .start_guard import allow_start
        if here and not allow_start(self.ctx, self.window(), web_world_id(world), title):
            return

        def done(_, error):
            self.requested.discard(key)
            if error:
                self.ctx.toast(f"Couldn’t start {title}", error, "error")
            else:
                # Accepted: only now the step card shows (0.4.8: before, at the click, so a refusal showed
                # "Starting… · Asking" beside "Couldn’t start" for two minutes).
                phase = getattr(getattr(getattr(self.ctx.hosting, "evidence", None), "phase", None), "name", "")
                self.web.started_here = (title, time.monotonic(), phase, key)
                if not on_world_page(self.ctx):
                    self.ctx.toast(f"Starting {title}", "Sharever is getting this PC ready. The world’s page shows "
                                   "each step.", "info")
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
        limit = self.truth(world).players if world.studio else None
        dialog = AccessDialog(self.window(), world, access, running, style, limit, owner=self.owns(world))
        if dialog.exec() != Dialog.DialogCode.Accepted:
            return
        self.keep_access(world, access, dialog.access())

    def password_row(self, world, **look):
        """The server password's row for a world's Settings tab, or None when this PC can't host the world. ``world``: a
        World, also the one a world of sharever.app becomes here (web_world)."""
        from .server_password import PasswordRow
        hosting = self.ctx.hosting
        if world is None or hosting is None or not hasattr(hosting, "world_access"):
            return None

        def protected():
            return self.truth(world).password

        def keep(chosen):
            try:
                kept = hosting.world_access(world)
            except ValueError:
                kept = Access()
            return self.keep_access(world, kept, chosen)

        return PasswordRow(lambda: hosting.world_access(world), keep, protected, lambda: self.owns(world), **look)

    def keep_access(self, world, access, chosen):
        """Save who may join and how the world plays, and say when it counts. False when it couldn't be saved."""
        hosting, evidence = self.ctx.hosting, self.ctx.hosting.evidence
        running = bool(evidence is not None and evidence.process_running and evidence.world == world.key)
        try:
            hosting.set_world_access(world, chosen)
        except (OSError, ValueError):
            self.ctx.toast("Couldn’t save the settings", "Check that your drive is available and try again.",
                           "warning")
            return False
        self.signature = None      # the row shows PvE and gamma
        self.refresh()
        from dataclasses import replace
        if running and replace(access, crash_protection=chosen.crash_protection) == chosen:
            # Only Crash protection changed: it applies to the running world within a minute.
            self.ctx.toast("Saved", f"Crash protection is {'on' if chosen.crash_protection else 'off'}.", "info")
            return True
        self.ctx.toast("Saved", ACCESS_RUNNING if running else "The change applies the next time the world "
                                                               "starts.", "info")
        return True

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
