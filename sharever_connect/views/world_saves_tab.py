"""A world's Saves tab (0.5.6): every save kept on this PC on one timeline, newest first, each with Go back to
this. No second window: older ones open under the list, cleaning up is in the menu, and Crash protection has its
switch here.

The saves are read off the UI thread. Going back asks first and keeps the current save (worlds.restore_backup)."""

import logging
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import (IconTile, OneLine, Pill, Toggle, button, card, confirm, label, plain_tip, set_shown,
                          still)
from ..painting import ends_painters
from ..popover import PopMenu
from .moments import standing
from .parts import GAP, MARK, PictureRow, TabHead
from .state import size_text

log = logging.getLogger(__name__)

FIRST = 6        # rows before Show all
MOST = 100
GO_BACK = "Go back to this"
GO_BACK_TIP = "Put this save back. The current save is kept first."
STOP_FIRST = "Stop the world to go back to an earlier save."
WHY = ("The last half hour, then one an hour for a day and one a day for a week. The ones you made stay.\n"
       "Going back never deletes the newer ones.")
NONE_YET = ("No save yet", "The first one comes when the world has run.")   # what is so, and what its "?" says
NOT_HERE = ("No saves on this PC", "The world’s newest save is with its host.")
NONE_LISTED = ("No saves on this PC yet", "The next one comes when the world stops.")   # a world only this PC has
# This PC keeps the world's newest save as one file (it came from the crew, or its server folder is gone), with none to
# go back to. "No saves on this PC" beside Check save's "this PC has the newest save" read as a fault (26 Dec).
NEWEST_ONLY = ("This PC has the newest save", "Saves to go back to come when the world runs on this PC.")
PROTECTION_WHY = "On by default. Saves every 5 minutes while people play."
BY_OWNER = "Connect saves every 5 minutes while people play, so a crash costs you little.\nOnly the world’s owner can change it."
ORDINARY = ("automatic", "autosave")   # nothing to say about these: they come by themselves
WHY_KEPT = {
    "manual": "Saved by you", "automatic": "Saved by Connect", "autosave": "Saved by ARK", "pre-stop": "When it stopped",
    "pre-restore": "Before you went back", "pre-delete": "Before it was deleted", "handoff": "From another PC",
    "pre-import": "Before an import", "fork": "Kept after another PC took over", "go-back": "You went back to this one",
    "received": "From another PC",
}
# What a save's picture says at a glance: who or what made it.
PICTURES = {"manual": "user", "pre-stop": "Stop", "handoff": "pc", "received": "pc", "fork": "pc",
            "pre-restore": "history", "go-back": "history", "pre-import": "Upload", "pre-delete": "Trash"}
RECEIVED_TIP = "Start puts this save in place and goes on from it."
# With a newer save from another PC on top, a Start here goes on from that one, whatever was gone back to: the choice
# was undone without a word. Once this PC started from it, going back counts and is what the crew gets next.
NEWER_FIRST = "Another PC has a newer save. Start the world here once, then go back."


def when_words(created_at, now=None):
    """"Today 14:05", "Yesterday 22:58" or "21 December 20:15" in this PC's time; "" when unreadable."""
    try:
        when = datetime.fromisoformat(str(created_at).replace("Z", "+00:00")).astimezone()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    today = (now or datetime.now().astimezone()).date()
    clock = when.strftime("%H:%M")
    if when.date() == today:
        return f"Today {clock}"
    if when.date() == today - timedelta(days=1):
        return f"Yesterday {clock}"
    year = f" {when.year}" if when.year != today.year else ""
    return f"{when.day} {when.strftime('%B')}{year} {clock}"


def who_played(names):
    """"Anna, Ben and 3 more" for the players online at a save; "" when nobody was or it wasn't noted."""
    if not isinstance(names, tuple) or not names:
        return ""
    return ", ".join(names) if len(names) <= 3 else f"{', '.join(names[:2])} and {len(names) - 2} more"


@dataclass(frozen=True)
class Received:
    """The world's newest save as another PC sent it, kept until a start here puts it in place."""
    created_at: str
    size_bytes: int
    reason: str = "received"
    seq: int = 0


def moment(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def received(crew, world_id, items, epoch=None):
    """The save another PC sent that is newer than ``items`` (this PC's own, newest first), or None: the player was told
    that it arrived, and looked for it here (25 Dec). Once this PC started from it, it is one of ``items``. ``epoch``:
    this PC's last time as the host; a later host's save is newer whatever that PC's clock says."""
    try:
        copy = None if not world_id or crew.hosts(world_id) else crew.copy_for(world_id)
        if not copy or any(item.created_at == copy["savedAt"] for item in items):
            return None
        later = type(epoch) is int and copy["hostEpoch"] > epoch
        if items and not later and moment(items[0].created_at) >= moment(copy["savedAt"]):
            return None
        return Received(copy["savedAt"], int(copy["size"]))
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


class Rail(QWidget):
    """A save's picture on the timeline: the line goes on to the saves above and below."""

    def __init__(self, glyph, first, last):
        super().__init__()
        self.first, self.last = first, last
        self.setFixedWidth(MARK)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(IconTile(glyph, MARK), 0, Qt.AlignmentFlag.AlignCenter)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 30))
        middle, gap = self.height() / 2, MARK / 2 + 4
        if not self.first:
            painter.drawRect(QRectF(MARK / 2 - 1, 0, 2, max(0.0, middle - gap)))
        if not self.last:
            painter.drawRect(QRectF(MARK / 2 - 1, middle + gap, 2, max(0.0, self.height() - middle - gap)))
        painter.end()


class SavesTab(QWidget):
    """``page`` is the world's page (local_world, ctx, web...); ``handover`` opens the crew's save copies, or None."""

    def __init__(self, page, world, *, web=None, handover=None):
        super().__init__()
        self.page, self.ctx, self.world, self.web, self.handover = page, page.ctx, world, web, handover
        self.items = None
        self.restores = []
        self.all_shown = False
        self.look = None   # what the list was built from
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.head = TabHead("Saves", WHY)
        if handover is not None:
            self.head.add(button("Send to another PC", lambda: self.handover(), "secondary", "pc"))
        self.more = self.head.add(button("More", self.open_menu, "secondary", "More"))
        self.more.setAccessibleName("More for the saves")
        self.more.hide()
        column.addWidget(self.head)
        self.body = QWidget()   # once the saves are read: nothing under the list moves when it comes
        self.body.hide()
        cards = QVBoxLayout(self.body)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(GAP)
        self.frame, body = card(spacing=0, margins=(20, 8, 20, 8), kind="card")
        self.frame.setAccessibleName("Saves")
        self.note = label("", "small", wrap=True)
        self.note.setContentsMargins(0, 8, 0, 4)
        self.note.hide()
        body.addWidget(self.note)
        self.listing = QVBoxLayout()
        self.listing.setContentsMargins(0, 0, 0, 0)
        self.listing.setSpacing(0)
        body.addLayout(self.listing)
        cards.addWidget(self.frame)
        self.protection = None
        self.add_protection(cards)
        column.addWidget(self.body)
        self.came = self.arrived()
        self.load()
        set_shown(self.more, bool(self.menu_actions()))

    # The list
    def renew(self, world, *, web=None, handover=None):
        """The same world, newer facts: True when this tab can show them. The list stays until the saves are read
        again, and only a list that differs is built."""
        if (world is None) != (self.world is None) or (handover is None) != (self.handover is None) \
                or (web is None) != (self.web is None):
            return False
        self.world, self.web, self.handover = world, web, handover
        self.load()
        return True

    def world_id(self):
        """The world's id on sharever.app; "" for a world only this PC has."""
        if self.web and self.web.get("worldId"):
            return str(self.web["worldId"]).lower()
        return str(uuid.UUID(self.world.key)) if self.world is not None and self.world.studio is True else ""

    def arrived(self):
        """When a save of this world last arrived from another PC, or None."""
        steps = getattr(getattr(self.ctx, "crew", None), "log", None)
        last = steps.last(self.world_id()) if hasattr(steps, "last") and self.world_id() else None
        return last["at"] if isinstance(last, dict) and last.get("step") == "ready" else None

    def follow(self):
        """A save that arrives while the list is open belongs at its top."""
        came = self.arrived()
        if came != self.came:
            self.came = came
            self.load()

    def load(self):
        hosting = getattr(self.ctx, "hosting", None)
        key = self.world.key if self.world is not None and hasattr(hosting, "snapshots") else None
        crew, world_id = getattr(self.ctx, "crew", None), self.world_id()
        epoch = getattr(self.world, "managed_epoch", None)
        if key is None and (crew is None or not world_id):
            self.show_items([])
            return
        from ..background import read_later

        def read():
            items = list(hosting.snapshots(key) or []) if key is not None else []
            newer = received(crew, world_id, items, epoch)
            return [newer, *items] if newer is not None else items

        def failed(_error):
            log.warning("Saves couldn’t be read")
            self.show_items([])

        read_later(self, "saves", read, self.show_items, failed)

    def show_items(self, items):
        from .worlds import backup_blocked_reason, backups_running, world_owner
        self.items = list(items or [])
        self.running = self.world is not None and backups_running(self.ctx, self.world)
        self.owner = self.world is not None and world_owner(self.ctx, self.world)
        self.reason = standing(backup_blocked_reason, self.ctx)
        look = (repr(self.items), self.running, self.owner, self.reason, self.all_shown, self.none_words(),
                self.made(), datetime.now().date())
        if look == self.look:
            return
        self.look = look
        with still(self):
            self.lay_rows()
            set_shown(self.body, True)

    def lay_rows(self):
        while self.listing.count():
            item = self.listing.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self.restores = []
        size = size_text(sum(item.size_bytes for item in self.items))
        count = len(self.items)
        self.head.say("Saves" if not count else "1 save" if count == 1 else f"{count} saves")
        takes = f"\n{'It takes' if count == 1 else 'They take'} {size} on this PC." if count else ""
        self.head.title.set_tip(WHY + takes + self.made())
        note = "" if not self.kept() or not self.owner else STOP_FIRST if self.running else self.why_not_back()
        self.note.setText(note)
        set_shown(self.note, bool(note))
        shown = self.items[:MOST if self.all_shown else FIRST]
        for index, item in enumerate(shown):
            self.listing.addWidget(self.row(item, index == 0, index == len(shown) - 1))
        if not shown:
            title, why = self.none_words()
            self.listing.addWidget(PictureRow("save", title, why=why))
        if count > FIRST:
            self.fold = button("Show fewer" if self.all_shown else f"Show all {min(count, MOST)}", self.turn, "ghost")
            self.fold.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            holder = QWidget()   # under the saves' own words, not under the timeline
            line = QHBoxLayout(holder)
            line.setContentsMargins(MARK - 2, 0, 0, 0)
            line.addWidget(self.fold)
            line.addStretch(1)
            self.listing.addWidget(holder)
        set_shown(self.more, bool(self.menu_actions()))

    def made(self):
        """" The world was made on 20 December 2026.", or "" while that isn't known."""
        view = self.page.worlds_view()
        try:
            truth = view.truth(self.world, self.web) if self.web else None   # a folder's own date says nothing
        except AttributeError:
            return ""
        return f" The world was made on {truth.created_day}." if truth is not None and truth.created else ""

    def kept(self):
        """The saves this PC made or started from: those one can go back to."""
        return [item for item in self.items or () if not isinstance(item, Received)]

    def none_words(self):
        """No save anywhere yet, or only none on this PC."""
        why = getattr(self.page, "no_saves", None)
        if not callable(why) or why() == "No save yet":
            return NONE_YET
        kind, world = self.page.source()
        if self.newest_is_here():
            return NEWEST_ONLY
        return NOT_HERE if kind == "web" or world.studio else NONE_LISTED

    def newest_is_here(self):
        """True when the save sharever.app lists as the world's newest is on this PC as a file: a copy from the crew, or
        the one this PC packed as host. By fingerprint and size only, as the save menu does: no file is read."""
        crew, world_id = getattr(self.ctx, "crew", None), self.world_id()
        try:
            latest = (crew.known.get(world_id) or {}).get("latest") if world_id else None
            return bool(latest and latest.get("sha256") and crew.has_save(world_id, latest["sha256"]))
        except (AttributeError, TypeError, ValueError, OSError):
            return False

    def turn(self):
        self.all_shown = not self.all_shown
        self.show_items(self.items)

    def why_not_back(self):
        """Why no save can be gone back to now, or ""."""
        return self.reason or (NEWER_FIRST if any(isinstance(item, Received) for item in self.items) else "")

    def row(self, item, first, last):
        from .worlds import HELD_TAG, SHARE_HELD, ModSet, mods_chip
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        line = QHBoxLayout()
        line.setSpacing(14)
        line.addWidget(Rail(PICTURES.get(item.reason, "save"), first, last))
        title = QHBoxLayout()
        title.setContentsMargins(0, 18, 0, 18)
        title.setSpacing(10)
        title.addWidget(OneLine(when_words(item.created_at) or f"Save {item.seq}", "row-title"))
        if first:
            title.addWidget(Pill("Newest"))
        why = WHY_KEPT.get(item.reason, "Saved")
        if item.reason not in ORDINARY:   # its picture in words, on the same line
            title.addWidget(OneLine(why, "small"))
        title.addStretch(1)
        line.addLayout(title, 1)
        played = who_played(getattr(item, "players", None))
        holder.setToolTip(plain_tip("\n".join(filter(None, (
            f"{why} · {size_text(item.size_bytes)}", f"Playing then: {', '.join(item.players)}" if played else "",
            RECEIVED_TIP if isinstance(item, Received) else "")))))
        middle = Qt.AlignmentFlag.AlignVCenter
        listing = None
        if isinstance(getattr(item, "mods", None), ModSet) and item.mods.mods:
            chip, listing = mods_chip(item.mods)
            line.addWidget(chip, 0, middle)
        if getattr(item, "held", False) is True:
            tag = Pill(HELD_TAG, "warning")
            tag.setProperty("held", True)
            tag.setToolTip("This save looks damaged next to the one before it, so it isn’t shared.")
            line.addWidget(tag, 0, middle)
            if self.owner:
                fine = button(SHARE_HELD, lambda checked=False, seq=item.seq: self.share(seq), "ghost")
                fine.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                fine.setAccessibleName(f"Share save {item.seq}")
                fine.setToolTip("Clear the warning. This save is then shared like any other.")
                line.addWidget(fine, 0, middle)
        elif self.owner and not self.running and not isinstance(item, Received):
            back = button(GO_BACK, lambda checked=False, seq=item.seq: self.go_back(seq), "secondary")
            back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            back.setAccessibleName(f"Go back to {when_words(item.created_at) or item.seq}")
            why = self.why_not_back()
            back.setEnabled(not why)
            back.setToolTip(plain_tip(why) if why else GO_BACK_TIP)
            self.restores.append(back)
            line.addWidget(back, 0, middle)
        column.addLayout(line)
        if listing is not None:
            inset = QHBoxLayout()
            inset.setContentsMargins(MARK + 14, 0, 0, 0)
            inset.addWidget(listing)
            column.addLayout(inset)
        return holder

    # Doing
    def go_back(self, seq):
        from .worlds import restore_backup
        restore_backup(self.window(), self.ctx, self.world, seq)

    def share(self, seq):
        from .worlds import share_held
        share_held(self.ctx, self.world, seq, then=self.page.refill_after_step)

    def menu_actions(self):
        """[(words, run)] the ⋯ menu always has; a crew world's save actions are added when it opens."""
        found = []
        hosting = getattr(self.ctx, "hosting", None)
        if len(self.kept()) > 1 and hosting is not None:
            found.append(("Clean up old saves…", self.clean_up))
        if self.web and getattr(self.ctx, "crew", None) is not None:
            found.append(("", None))
        return found

    def open_menu(self):
        from .save_menu import add_save_actions
        menu = PopMenu(self.more, name="saveActions")
        for words, run in self.menu_actions():
            if run is not None:
                menu.addAction(words).triggered.connect(lambda checked=False, r=run: r())
            else:
                add_save_actions(menu, self.page.worlds_view(), self.web, self.web.get("name") or "this world")
        while menu.actions() and menu.actions()[0].isSeparator():
            menu.removeAction(menu.actions()[0])
        if menu.actions():
            self.menu = menu
            menu.open()

    def clean_up(self):
        hosting = getattr(self.ctx, "hosting", None)
        if hosting is None or hosting.busy:
            self.ctx.toast("Not right now", "Connect is busy with another task. Try again in a moment.", "info")
            return
        if confirm(self.window(), "Clean up old saves?",
                   "Keeps the newest save, the newest of each kind and the latest automatic ones. The world doesn’t "
                   "change.", "Clean up") and hosting.tidy_backups(self.world.key):
            self.page.refill_after_step()

    # Crash protection
    def add_protection(self, column):
        hosting = getattr(self.ctx, "hosting", None)
        if self.world is None or hosting is None or not hasattr(hosting, "world_access"):
            return
        try:
            access = hosting.world_access(self.world)
        except ValueError:
            return   # unreadable: the password window puts it right
        on = getattr(access, "crash_protection", None)
        if type(on) is not bool:
            return
        owner = self.page.worlds_view() is None or self.page.worlds_view().owns(self.world)
        frame, body = card(spacing=0, margins=(20, 6, 20, 6), kind="card")
        self.protection = Toggle("Crash protection")
        self.protection.setChecked(on)
        self.protection.setEnabled(owner)
        self.protection.toggled.connect(self.protect)
        body.addWidget(PictureRow("shield", "Crash protection", "", self.protection,
                                  why=PROTECTION_WHY if owner else BY_OWNER))
        column.addWidget(frame)

    def protect(self, on):
        """Counts at once, also while the world runs (within a minute)."""
        hosting = self.ctx.hosting
        try:
            hosting.set_world_access(self.world, replace(hosting.world_access(self.world), crash_protection=bool(on)))
        except (OSError, ValueError):
            self.protection.blockSignals(True)
            self.protection.setChecked(not on)
            self.protection.blockSignals(False)
            self.ctx.toast("Crash protection didn’t change", "Check that your drive is available and try again.",
                           "warning")
