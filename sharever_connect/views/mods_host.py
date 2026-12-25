"""Mods part E: a hosted world's mod updates on its Mods tab (boards 18 and 19).

At the top of the tab, for a world this PC hosts: one banner when there is something to say (newer versions on
Steam, an update under way, a start that failed after an update, an update that stopped), and the "Mod updates"
card: Update between sessions or Ask first, and the old files kept for a roll back. The facts and the work come
from host_updates_qt.HostUpdates; this module only words and draws them. Apply, Roll back and Raise the limit are
always the host's own click.
"""

from dataclasses import dataclass

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..components import (COLORS, Dialog, Hint, IconTile, Meter, Spinner, button, divider, icon_pixmap, label, set_shown)
from ..host_updates import ASK, AUTO
from ..host_updates_qt import HostUpdates, day_text
from .mods_parts import ChoiceRow, ModTile, fill_pictures, learn_pictures
from .mods_ready import StoreRoom, names_text, whole_size

CHANGE_NOTES = "https://steamcommunity.com/sharedfiles/filedetails/changelog/{id}"
UPDATES_TIP = ("Updates go in while the world is stopped, before its next start. With Ask first nothing updates until "
               "you press Apply, and friends can’t join while a mod is behind Steam.")
STORE_TIP = ("Connect keeps the files an update replaces, so a world that doesn’t start can go back without a download. "
             "Installed mods don’t count, and near the limit Connect asks first.")
WHAT, APPLY, CANCEL, DETAILS, ROLL_BACK, DOCTOR, AGAIN = ("what", "apply", "cancel", "details", "back", "doctor",
                                                          "again")
ACTIONS = {WHAT: ("What changed", None, "secondary"), APPLY: ("Apply", "Download", "primary"),
           CANCEL: ("Cancel", None, "secondary"), DETAILS: ("Details", None, "secondary"),
           ROLL_BACK: ("Roll back…", "Back", "primary"), DOCTOR: ("Check with Mod Doctor", "Sparkle", "primary"),
           AGAIN: ("Try again", "Refresh", "primary")}
NO_ROLL_BACK_NOTE = "Saves can be restored. Playable with the current mods only."


@dataclass(frozen=True)
class Banner:
    """What the banner says: its glyph and tone, two lines, the buttons, and progress while it works."""

    kind: str
    title: str
    text: str = ""
    actions: tuple = ()
    glyph: str = "Download"
    tone: str = "accent"
    busy: bool = False
    fraction: float | None = None
    note: str = ""


def plural(count, one, many):
    return one if count == 1 else many


def size_of_changes(found):
    sizes = [item.size for item in found]
    return whole_size(sum(sizes)) if sizes and all(size for size in sizes) else ""


def changes_line(found, tail=""):
    """ "Primal Fear and Super Structures · 3.8 GB · goes in before the next start"."""
    names = names_text([item.title or f"Mod {item.id}" for item in found])
    return " · ".join(part for part in (names, size_of_changes(found), tail) if part)


def banner_words(updates, world_id, name=""):
    """Banner for the world's Mods tab, or None when there's nothing to say."""
    facts = updates.facts.get(world_id)
    if facts is None:
        return None
    name = name or updates.name(world_id) or "The world"
    job = updates.job_for(world_id)
    if job is not None:
        total = len(job.numbers)
        if job.rollback:
            return Banner("working", f"Rolling back mod {job.index + 1} of {total}",
                          f"{job.title} · no download, the files on this PC are checked first", (CANCEL,), busy=True)
        fraction = job.fraction if not job.checking else None
        parts = [job.title, job.line(),
                 "the old files stay in place until the new ones pass the check"]
        return Banner("working", f"Updating mod {job.index + 1} of {total}", " · ".join(part for part in parts if part),
                      (CANCEL,), busy=True, fraction=fraction)
    failure = updates.failure(world_id)
    problem = updates.errors.get(world_id)
    if problem is not None and problem.rollback:   # Roll back again while the old files are here
        return Banner("problem", problem.title, problem.text,
                      (ROLL_BACK,) if failure is not None and failure.back else (DOCTOR,), "Alert", "error")
    if failure is not None:
        number, entry = failure.changed[0]
        if failure.back:
            cause = updates.title(number)
            when, since = day_text(entry["at"]), day_text(entry["fromAt"])
            text = (f"{cause}{f' from {when}' if when else ''} is the likely cause. The files from "
                    f"{since or 'before'} are still on this PC. (code M55)")
            return Banner("failed", f"{name} didn’t start after the update", text, (DETAILS, ROLL_BACK), "Alert",
                          "error")
        return Banner("failed", f"{name} didn’t start after the update",
                      "The older mod files are no longer on this PC. (code M60)", (DETAILS, DOCTOR), "Alert", "error",
                      note=NO_ROLL_BACK_NOTE)
    if problem is not None:
        return Banner("problem", problem.title, problem.text, (AGAIN,), "Alert", "error")
    if not facts.found:
        return None
    count = len(facts.found)
    busy = updates.busy_here()
    if busy:
        here = updates.running_here(world_id)
        until = "the world stops" if here else f"{busy} stops"
        text = ("Players who join now get the versions this PC is running." if here
                else "Server mods change only while no world runs on this PC.")
        return Banner("running", f"{count} {plural(count, 'update waits', 'updates wait')} until {until}", text,
                      (WHAT,), "Clock")
    waiting = facts.waiting or (facts.found if world_id in updates.paused else ())
    if waiting:
        why = ""
        if facts.room is not None:
            why = "the old files need more room"
        elif facts.short is not None:
            why = f"{facts.short.drive} needs more free space"
        return Banner("waiting", f"{count} {plural(count, 'update is', 'updates are')} waiting for you",
                      changes_line(facts.found, why), (WHAT, APPLY))
    return Banner("pending", f"{count} {plural(count, 'mod has', 'mods have')} a newer version on Steam",
                  changes_line(facts.found, "goes in before the next start"), (WHAT, APPLY))


class UpdateBanner(QFrame):
    """The one banner at the top of the Mods tab (boards 18 and 19): a tile, two lines, its buttons beside them on a
    wide page (below them on a narrow one), and a bar across the whole card while an update runs."""

    WIDE = 720      # px: the buttons fit beside the words

    def __init__(self, act):
        super().__init__()
        self.setObjectName("card")
        self.words = None
        self.wide = None
        grid = QGridLayout(self)
        grid.setContentsMargins(20, 16, 20, 16)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        self.grid = grid
        self.tile = QLabel()
        self.tile.setObjectName("toastTile")
        self.tile.setFixedSize(40, 40)
        self.tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spinner = Spinner(self.tile)
        self.spinner.move(13, 13)
        grid.addWidget(self.tile, 0, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label("", "row-title", wrap=True)
        self.text = label("", "muted", wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.text)
        words.addStretch(1)   # a taller row (the tile, the buttons beside) never pulls the two lines apart (M19)
        grid.addLayout(words, 0, 1)
        self.actions = QWidget()
        row = QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.buttons = {}
        for key, (text, glyph, kind) in ACTIONS.items():
            control = button(text, lambda checked=False, key=key: act(key), kind, glyph)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.hide()
            self.buttons[key] = control
            row.addWidget(control)
        self.meter = Meter(warn_above=None, tone="accent")
        grid.addWidget(self.meter, 2, 0, 1, 3)
        grid.setColumnStretch(1, 1)
        self.place()

    def place(self):
        """The buttons beside the words when they fit (and always beside an update's progress), else below."""
        busy = self.words is not None and self.words.busy
        wide = busy or self.width() >= self.WIDE
        if wide == self.wide:
            return
        self.wide = wide
        self.grid.removeWidget(self.actions)
        if wide:
            self.grid.addWidget(self.actions, 0, 2, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        else:
            self.grid.addWidget(self.actions, 1, 1, Qt.AlignmentFlag.AlignLeft)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()

    def show_words(self, words):
        set_shown(self, words is not None)
        if words is None or words == self.words:
            return
        self.words = words
        error = words.tone == "error"
        self.setStyleSheet(f"QFrame#card {{ border-color: {_tinted(COLORS['error'], 0.45)}; }}" if error else "")
        if words.busy:
            self.tile.clear()   # the spinner turns in the tile instead
        else:
            self.tile.setPixmap(icon_pixmap(words.glyph, "error" if error else "accentHighlight", 18))
        self.spinner.setVisible(words.busy)
        self.title.setText(words.title)
        self.text.setText(words.text)
        set_shown(self.text, bool(words.text))
        set_shown(self.meter, words.busy and words.fraction is not None)
        self.meter.set_value(words.fraction)
        for key, control in self.buttons.items():
            set_shown(control, key in words.actions)
        self.place()
        self.setAccessibleName(f"{words.title}. {words.text}")


def player_words(ready, world, name):
    """Board 19's "What a player sees": (title, text) when the host updated mods this PC still has to get, else
    None. ``ready``: mod_sync.Readiness of a world this PC doesn't host."""
    from ..mod_sync import MISSING_CARD, SWITCH, UPDATE
    from .mods_ready import _who
    if ready is None or ready.kind != MISSING_CARD:
        return None
    updated = [step for step in ready.todo if step.action in (UPDATE, SWITCH)]
    if not updated:
        return None
    person, _here = _who(world)
    count = len(updated)
    title = f"{person or 'The host'} updated {count} {plural(count, 'mod', 'mods')}"
    sizes = [step.size for step in ready.todo if step.action != SWITCH]
    size = whole_size(sum(sizes)) if sizes and all(sizes) else ""
    if not sizes:
        need = "no download: this PC keeps the right versions"
    elif size:
        need = f"{size} to get before you can join"
    else:
        need = "to get before you can join"
    return title, f"{name} · {need}"


class PlayerUpdateCard(QFrame):
    """Board 19's player card: the host updated mods, and this PC has to get them before it can join. Get mods
    ready is the same as on the world card (mods_ready.ReadyLine): the player's own click, never while ARK is
    open, and the old-files dialog first when the store needs more room."""

    def __init__(self, ctx, world_id, name, world):
        super().__init__()
        self.setObjectName("card")
        self.ctx, self.world_id, self.name, self.world = ctx, world_id, name, world
        grid = QGridLayout(self)
        grid.setContentsMargins(20, 16, 20, 16)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        self.tile = IconTile("Download", 40)
        grid.addWidget(self.tile, 0, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label("", "row-title", wrap=True)
        self.text = label("", "muted", wrap=True)
        self.blocked = label("", "warning-small", wrap=True)
        for widget in (self.title, self.text, self.blocked):
            words.addWidget(widget)
        words.addStretch(1)
        grid.addLayout(words, 0, 1)
        self.get = button("Get mods ready", self.get_ready, "primary", "Download")
        self.get.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        grid.addWidget(self.get, 1, 1, Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(1, 1)
        self.words = None

    def sync(self):
        return getattr(getattr(self.ctx, "client_mods", None), "sync", None)

    def ark_open(self):
        return bool(getattr(getattr(self.ctx, "hosting", None), "ark_client_open", False))

    def refresh(self):
        sync = self.sync()
        world = self.world() if callable(self.world) else self.world
        try:
            ready = sync.readiness(self.world_id, world) if sync is not None else None
        except Exception:   # noqa: BLE001 - nothing to say then
            ready = None
        self.words = player_words(ready, world if isinstance(world, dict) else {}, self.name)
        set_shown(self, self.words is not None)
        if self.words is None:
            return False
        self.title.setText(self.words[0])
        self.text.setText(self.words[1])
        from ..client_mods import ARK_OPEN
        blocked = ARK_OPEN if self.ark_open() else ""
        self.blocked.setText(blocked)
        set_shown(self.blocked, bool(blocked))
        self.get.setEnabled(not blocked)
        self.setAccessibleName(f"{self.words[0]}. {self.words[1]}")
        return True

    def get_ready(self):
        sync = self.sync()
        if sync is None or self.ark_open():
            return False
        room = sync.room(self.world_id)
        if room is None:
            sync.get_ready(self.world_id)
            return True
        choice = self.ask_room(room)
        if choice == "raise":
            sync.raise_limit(self.world_id, room.raise_to, lambda: sync.get_ready(self.world_id))
        elif choice == "skip":
            sync.get_ready(self.world_id, keep=False)
        return choice is not None

    def ask_room(self, room):
        dialog = StoreRoom(self.window(), room)
        dialog.exec()
        return dialog.choice


def _tinted(colour, alpha):
    from PySide6.QtGui import QColor
    found = QColor(colour)
    return f"rgba({found.red()}, {found.green()}, {found.blue()}, {alpha})"


class NoteCard(QFrame):
    """A calm line in its own card under the banner (board 19: what still works without a roll back). Its icon
    sits on the same line as the words, centred on the first line, never above it."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 12, 20, 12)
        row.setSpacing(12)
        self.glyph = QLabel()
        self.glyph.setPixmap(icon_pixmap("Save", "secondary", 16))
        self.glyph.setFixedSize(16, 16)
        row.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        self.text = label("", "muted", wrap=True)
        row.addWidget(self.text, 1, Qt.AlignmentFlag.AlignVCenter)

    def show_text(self, text):
        self.text.setText(text)
        set_shown(self, bool(text))


class ModUpdatesCard(QFrame):
    """Board 18's "Mod updates": Update between sessions (the default) or Ask first, and the old files kept."""

    def __init__(self, pick):
        super().__init__()
        self.setObjectName("card")
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(label("Mod updates", "panel-title"))
        head.addWidget(Hint(UPDATES_TIP), 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch()
        column.addLayout(head)
        self.auto = ChoiceRow("Update between sessions")
        tag = label("Default", "tag")
        line = QHBoxLayout()
        line.setSpacing(8)
        self.auto.box.removeWidget(self.auto.title)
        self.auto.title.setWordWrap(False)   # beside the tag a wrapping title took three lines with room to spare
        line.addWidget(self.auto.title)
        line.addWidget(tag, 0, Qt.AlignmentFlag.AlignVCenter)
        line.addStretch()
        self.auto.box.insertLayout(0, line)
        self.ask = ChoiceRow("Ask first")
        for row, mode in ((self.auto, AUTO), (self.ask, ASK)):
            row.picked.connect(lambda mode=mode: pick(mode))
            column.addWidget(row)
        column.addSpacing(2)
        column.addWidget(divider())
        store = QHBoxLayout()
        store.setContentsMargins(0, 6, 0, 0)
        store.setSpacing(12)
        glyph = QLabel()
        glyph.setPixmap(icon_pixmap("Storage", "accentHighlight", 18))
        glyph.setFixedSize(20, 20)
        store.addWidget(glyph, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.store_title = label("Old mod files", "row-title")
        self.store_text = label("", "small", wrap=True)
        named = QHBoxLayout()
        named.setSpacing(8)
        named.addWidget(self.store_title)
        named.addWidget(Hint(STORE_TIP), 0, Qt.AlignmentFlag.AlignVCenter)
        named.addStretch()
        words.addLayout(named)
        words.addWidget(self.store_text)
        self.kept_for = QVBoxLayout()   # one line per kept version a world last ran well with
        self.kept_for.setContentsMargins(0, 4, 0, 0)
        self.kept_for.setSpacing(4)
        self.kept_shown = None
        words.addLayout(self.kept_for)
        self.lost = label("", "warning-small", wrap=True)   # a protected copy failed its check (M36)
        self.lost.hide()
        words.addWidget(self.lost)
        store.addLayout(words, 1)
        self.meter = Meter(warn_above=0.9, tone="accent")
        self.meter.setFixedWidth(160)
        store.addWidget(self.meter, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(store)
        column.addStretch(1)

    def show_facts(self, facts, title=None, world_name=None):
        row = self.ask if facts.mode == ASK else self.auto
        if not row.isChecked():
            row.setChecked(True)
        used = whole_size(facts.used) if facts.used else "0 MB"
        self.store_text.setText(f"{used} of {whole_size(facts.limit)} on this PC")
        self.meter.set_value(facts.used / facts.limit if facts.limit else None)
        self.show_kept_for(kept_for_lines(facts.protected, title, world_name))
        text = lost_text(facts.lost, title, world_name)
        self.lost.setText(text)
        set_shown(self.lost, bool(text))

    def show_kept_for(self, lines):
        """ "Primal Fear  [Kept for Ragnarok Trio]": the kept versions a world last ran well with (protected)."""
        if lines == self.kept_shown:
            return
        self.kept_shown = lines
        while self.kept_for.count():
            item = self.kept_for.takeAt(0)
            holder = item.widget()
            if holder is not None:
                holder.deleteLater()
        for mod, worlds in lines:
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            line.addWidget(label(mod, "small"), 0, Qt.AlignmentFlag.AlignVCenter)
            for world in worlds:
                line.addWidget(label(f"Kept for {world}", "tag"), 0, Qt.AlignmentFlag.AlignVCenter)
            line.addStretch()
            holder.setAccessibleName(f"{mod}: " + ", ".join(f"kept for {world}" for world in worlds))
            self.kept_for.addWidget(holder)


def lost_text(lost, title=None, world_name=None):
    """ "The files of Primal Fear kept for Ragnarok Trio changed on this PC, so Connect removed them. (code M36)" """
    if not lost:
        return ""
    title = title or (lambda number: f"Mod {number}")
    world_name = world_name or (lambda world: "")
    mods = names_text([title(number) for number, _ in lost])
    worlds = names_text(list(dict.fromkeys(world_name(world) or "a world on this PC"
                                           for _, items in lost for world in items)))
    return (f"The files of {mods} kept for {worlds} changed on this PC, so Connect removed them. The next good "
            "run keeps the files in place. (code M36)")


def kept_for_lines(protected, title=None, world_name=None):
    """((mod title, (world name, …)), …) for Facts.protected, in a steady order."""
    title = title or (lambda number: f"Mod {number}")
    world_name = world_name or (lambda world: "")
    lines = []
    for number, _version, worlds in sorted(protected, key=lambda item: (title(item[0]).casefold(), item[1])):
        names = tuple(dict.fromkeys(world_name(world) or "a world on this PC" for world in worlds))
        lines.append((title(number), names))
    return tuple(lines)


class WhatChanged(Dialog):
    """Board 19's What changed: each mod's versions, its change notes on Steam, and what Apply does."""

    def __init__(self, parent, facts, name, *, running=False, also=(), pictures=None, client_mods=None):
        found = facts.found
        super().__init__(parent, "What changed", "", confirm="Close" if running else "Apply",
                         cancel=None if running else "Not now", header_icon="Download")
        self.setMinimumWidth(self.MAX_WIDTH)
        tiles = [ModTile(item.id, 36) for item in found]
        for index, item in enumerate(found):
            if index:
                self.body.addWidget(divider())
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addWidget(tiles[index], 0, Qt.AlignmentFlag.AlignVCenter)
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(label(item.title or f"Mod {item.id}", "row-title", wrap=True))
            since, now = day_text(item.old_at), day_text(item.new_at)
            versions = f"{since} → {now}" if since and now else (f"New: {now}" if now else "")
            words.addWidget(label(" · ".join(part for part in (versions, whole_size(item.size) if item.size else "")
                                             if part), "small", wrap=True))
            row.addLayout(words, 1)
            notes = button("Change notes", lambda checked=False, number=item.id: self.open_notes(number), "ghost",
                           "External")
            notes.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            notes.setAccessibleName(f"Change notes of {item.title or item.id} on Steam")
            row.addWidget(notes, 0, Qt.AlignmentFlag.AlignVCenter)
            self.body.addLayout(row)
        self.body.addWidget(divider())
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(8)
        if running:
            when = f"Once {name} stops, before its next start."
        elif facts.waiting:
            when = "When you press Apply."
        else:
            when = f"Before the next start of {name}."
        if facts.room is not None:
            kept = (f"They need {whole_size(facts.room.needed)}, over the {whole_size(facts.room.limit)} limit: "
                    "Apply asks first.")
        else:
            kept = "Kept on this PC for a roll back."
        facts_rows = [("When", when), ("Old files", kept), ("Players", "Get the same versions when they join.")]
        if also:
            facts_rows.append(("Also", f"{names_text(list(also))} on this PC {plural(len(also), 'uses', 'use')} "
                                       f"{plural(len(found), 'it', 'them')} too."))
        for index, (key, value) in enumerate(facts_rows):
            grid.addWidget(label(key, "fact-label"), index, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(label(value, "fact-value", wrap=True), index, 1)
        grid.setColumnStretch(1, 1)
        self.body.addLayout(grid)
        learn_pictures(pictures, client_mods, [tile.mod_id for tile in tiles])
        fill_pictures(self, pictures, tiles)   # the lists' pictures and cache

    @staticmethod
    def open_notes(number):
        from ..mods_api import workshop_id
        if workshop_id(str(number)) is not None:
            QDesktopServices.openUrl(QUrl(CHANGE_NOTES.format(id=number)))


class HostUpdatesPanel(QWidget):
    """The banner and the "Mod updates" card at the top of a hosted world's Mods tab. Hidden for a world this PC
    doesn't host (its server mods aren't here)."""

    def __init__(self, ctx, world_id, name="", tab=None, world=None):
        super().__init__()
        self.ctx, self.world_id, self.world_name, self.tab = ctx, world_id, name, tab
        self.updates = HostUpdates.attach(ctx)
        self.player = PlayerUpdateCard(ctx, world_id, self.name(), world if world is not None else
                                       (lambda: (getattr(tab, "source", (None, {}))[1] or {}) if tab is not None
                                        else {}))
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 4)
        column.setSpacing(12)
        self.banner = UpdateBanner(self.act)
        self.note = NoteCard()
        self.card = ModUpdatesCard(self.pick)
        column.addWidget(self.player)
        column.addWidget(self.banner)
        column.addWidget(self.note)
        column.addWidget(self.card)
        self.updates.changed.connect(self.refresh)
        changed = getattr(getattr(ctx, "client_mods", None), "changed", None)
        if changed is not None and hasattr(changed, "connect"):
            changed.connect(self.refresh)   # the player card follows Smart Mod Sync
        self.updates.finished.connect(self.finished)
        self.updates.look_soon()
        self.refresh()

    def name(self):
        return self.world_name or self.updates.name(self.world_id) or "The world"

    def refresh(self):
        import shiboken6
        if not shiboken6.isValid(self):
            return
        facts = self.updates.facts.get(self.world_id)
        player = facts is None and self.player.refresh()   # a world this PC hosts has its own banner
        if facts is not None:
            set_shown(self.player, False)
        set_shown(self.banner, facts is not None and self.banner.words is not None)
        set_shown(self.card, facts is not None)
        set_shown(self, facts is not None or bool(player))
        if facts is None:
            set_shown(self.note, False)
            return
        words = banner_words(self.updates, self.world_id, self.name())
        self.banner.show_words(words)
        self.note.show_text(words.note if words is not None else "")
        self.card.show_facts(facts, self.updates.title, self.updates.name)

    # The host's clicks -------------------------------------------------------------------------
    def pick(self, mode):
        self.updates.set_mode(self.world_id, mode)

    def act(self, key):
        updates = self.updates
        if key == CANCEL:
            updates.cancel()
        elif key == WHAT:
            self.what_changed()
        elif key in (APPLY, AGAIN):
            self.apply()
        elif key == DETAILS:
            self.details()
        elif key == ROLL_BACK:
            self.ask_roll_back()
        elif key == DOCTOR and self.tab is not None:
            from .mods_doctor import open_for_world_tab
            open_for_world_tab(self.tab)
        self.refresh()

    def what_changed(self):
        facts = self.updates.facts.get(self.world_id)
        if facts is None or not facts.found:
            return
        running = bool(self.updates.busy_here())
        numbers = {item.id for item in facts.found}
        also = [self.updates.name(world) or "A world" for world, mods in self.updates.hosted().items()
                if world != self.world_id and numbers & set(mods)]
        from .. import mod_pictures
        dialog = WhatChanged(self.window(), facts, self.name(), running=running, also=also,
                             pictures=mod_pictures.shared(), client_mods=getattr(self.ctx, "client_mods", None))
        if dialog.exec() == QDialog.DialogCode.Accepted and not running:
            self.apply()

    def apply(self):
        facts = self.updates.facts.get(self.world_id)
        if facts is None or not facts.found:
            return
        if facts.room is not None:
            choice = self.ask_room(facts.room)
            if choice == "raise":
                self.updates.raise_limit(facts.room.raise_to, lambda: self.updates.apply(self.world_id))
            elif choice == "skip":
                self.updates.apply(self.world_id, keep=False)
            return
        self.updates.apply(self.world_id)

    def ask_room(self, room):
        """Board 20, over the world's page: raise the limit, update without keeping, or not now."""
        dialog = StoreRoom(self.window(), room)
        dialog.exec()
        return dialog.choice

    def ask_roll_back(self):
        failure = self.updates.failure(self.world_id)
        if failure is None or not failure.back:
            return
        names = names_text([self.updates.title(number) for number in failure.back])
        since = [day_text(entry["fromAt"]) for number, entry in failure.changed if number in failure.back]
        when = f"from {since[0]}" if len(set(since)) == 1 and since[0] else "from before the update"
        box = Dialog(self.window(), f"Roll back {names}?",
                     f"Connect puts back the files {when}, without a download. Apply brings the newer version back "
                     "when you want it.", confirm="Roll back", header_icon="Back")
        if box.exec() == QDialog.DialogCode.Accepted:
            self.updates.roll_back(self.world_id)

    def details(self):
        failure = self.updates.failure(self.world_id)
        if failure is None:
            return
        from .start_steps import STEPS
        step = STEPS[max(0, min(len(STEPS) - 1, failure.step))][0]
        lines = []
        for number, entry in failure.changed:
            since, when = day_text(entry["fromAt"]), day_text(entry["at"])
            kept = "old files kept" if number in failure.back else "old files no longer here"
            lines.append(f"{self.updates.title(number)}: {since or 'before'} → {when} ({kept})")
        Dialog(self.window(), f"{self.name()} didn’t start after the update",
               f"It stopped at “{step}”.\n\n{failure.reason}\n\nChanged on this PC before that start:\n"
               + "\n".join(lines), confirm="Close", cancel=None).exec()

    def finished(self, world_id, outcome):
        if world_id != self.world_id or self.tab is None or not callable(getattr(self.tab, "toast", None)):
            return
        problem, changed, rollback = outcome
        if not changed:
            return
        names = names_text([self.updates.title(number) for number, _, _ in changed])
        if rollback:
            self.tab.toast(f"{names} rolled back", "The files from before the update are back. Start the world "
                                                   "again when you’re ready.")
        elif problem is None:
            self.tab.toast(f"{names} updated", "Players get the new versions when they join.")


def attach_to(tab, ctx):
    """The world page's hook: the panel at the top of a web world's Mods tab (views.world_mods.WorldModsTab)."""
    world_id = getattr(tab, "world_id", "")
    if not world_id or getattr(ctx, "client_mods", None) is None:
        return None
    source = getattr(tab, "source", None)
    name = str((source[1] or {}).get("name") or "") if isinstance(source, tuple) and len(source) == 2 \
        and isinstance(source[1], dict) else ""
    panel = HostUpdatesPanel(ctx, world_id, name, tab)
    tab.host_updates = panel
    tab.layout().insertWidget(0, panel)
    return panel
