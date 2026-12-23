"""Is this PC ready to join? The mods line on a world card with Smart Mod Sync (board 17), and the dialog when
the old mod files need more room (board 20).

The facts come from mod_sync.SmartSync (the host's versions against this PC's); this module only words them.
Get mods ready, Continue and Choose another folder are always the player's own click, and nothing in ARK's
Mods folder moves while ARK is open.
"""

from datetime import datetime

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QDialog, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..client_mods import ARK_OPEN
from ..client_mods_qt import count_text, left_text, size_text, speed_text
from ..background import read_later
from ..components import COLORS, Dialog, Meter, Pill, SettingRow, button, hint, icon_pixmap, label, set_shown, set_tip
from ..mod_sync import (GETTING, HELD, HELD_CARD, MISSING_CARD, READY_CARD, RESTART, RESTARTS, SPACE, STOPPED, SWITCH,
                        STEAM_CARD, WAITING)
from ..steam_get import page_words
from ..words import pc_words
from ..painting import ends_painters

GET_READY, CANCEL, CONTINUE, CHOOSE, CHECK = "get", "cancel", "continue", "choose", "check"
STEAM, NEXT = "steam", "next"   # 0.5.0: open the missing mods in Steam, one after another
ACTION_WORDS = {STEAM: ("Get them in Steam", "Download", "primary"), NEXT: ("Next mod", "Play", "secondary"),
                GET_READY: ("Get mods ready", "Download", "primary"), CONTINUE: ("Continue", "Download", "primary"),
                CANCEL: ("Cancel", None, "secondary"), CHOOSE: ("Choose another folder", "Folder", "secondary"),
                CHECK: ("Check again", "Refresh", "secondary")}
GONE = "Followed list: No longer shared. The world keeps its own mods."
LATER = "Get them now and joining takes one click later."
ALERT = {STOPPED: "warning", RESTARTS: "warning", SPACE: "error"}   # board 17: these sentences are in colour
STORE_TIP = ("When an update replaces a mod, Connect keeps the old files on the same drive as ARK, so a world "
             "whose host hasn’t restarted yet can still be joined without a download. One old version per mod: "
             "a newer one replaces it. When keeping would go over the limit, Connect asks first.")
KEPT_ANYWAY = "The files a world last ran well with stay: {names}."
READY_TIP = ("ARK needs the same mods, in the same versions, as the world’s server, and it only takes mods your own "
             "Steam has. Connect compares them with what the host runs and opens the missing ones in Steam, where "
             "you press Subscribe. ARK installs them in its main menu.")


def whole_size(size):
    """size_text without a ".0": "10 GB", "212 GB" (board 20), "11.9 GB"."""
    text = size_text(size)
    return text[:-5] + " GB" if text.endswith(".0 GB") else text


def when_text(timestamp):
    """ "today 21:14", or "Dec 3, 21:14"."""
    moment = datetime.fromtimestamp(timestamp)
    clock = moment.strftime("%H:%M")
    if moment.date() == datetime.now().date():
        return f"today {clock}"
    return f"{moment.strftime('%b')} {moment.day}, {clock}"


def names_text(titles, most=2):
    """ "Primal Fear", "Primal Fear and S+", "Primal Fear, S+ and 3 more"."""
    titles = [title for title in titles if title]
    if len(titles) <= 1:
        return titles[0] if titles else "the mods"
    if len(titles) == 2:
        return f"{titles[0]} and {titles[1]}"
    shown = titles[:most]
    return f"{', '.join(shown)} and {len(titles) - len(shown)} more"


def _who(world):
    """(person's name or "", whether this PC hosts the world) from a worlds/list entry."""
    world = world if isinstance(world, dict) else {}
    host = str(world.get("hostName") or "").strip()
    return (host if host and pc_words(host) != host else ""), bool(world.get("hostIsThisDevice"))


def card_words(ready, world=None):
    """(pill, tone, sentence, detail, action) for a mod_sync.Readiness."""
    person, hosted_here = _who(world)
    kind = ready.kind

    def titles(action):
        return [step.title or f"Mod {step.id}" for step in ready.steps if step.action == action]

    if kind == STEAM_CARD:
        wanted = len(ready.todo) - ready.in_steam
        if ready.place is not None:
            return "Getting mods in Steam", "accent", page_words(ready.place), \
                "The next one opens by itself. Mods you already have are skipped.", NEXT
        if wanted:
            return (f"{count_text(wanted)} not in Steam", "neutral",
                    "Get them in Steam first, or let ARK download them when you join.",
                    ready.problem or "ARK may time out while it does. Then wait until it’s done and join again.", STEAM)
        return (f"ARK has {count_text(ready.in_steam)} to install", "neutral",
                "Steam has them or is downloading them. Open ARK and wait in its main menu until it’s done.", "", "")
    if kind == GETTING:
        job = ready.job
        place = f"{job.index + 1} of {len(job.numbers)}"
        current = job.numbers[job.index] if job.index < len(job.numbers) else None
        if job.checking:
            return "Getting mods", "accent", f"Checking mod {place}", "", CANCEL
        if job.installing:
            return "Getting mods", "accent", f"Installing mod {place} · a big mod can take a few minutes", "", CANCEL
        if current in job.steps:
            return "Getting mods", "accent", f"Switching mod {place} · no download", "", CANCEL
        parts = [f"Mod {place}"]
        fraction = job.fraction
        if fraction is not None:
            parts.append(f"{int(fraction * 100)}%")
        speed = speed_text(job.speed)
        if speed:
            parts.append(speed)
            left = left_text(job.time_left)
            if left:
                parts.append(left)
        return "Getting mods", "accent", " · ".join(parts), "", CANCEL
    if kind == WAITING:
        return "Getting mods", "neutral", "Waiting for the other download to finish.", "", CANCEL
    if kind == SPACE:
        short = ready.short
        need = ("about " if short.about else "") + size_text(short.need)
        return ("Not enough space", "error", f"Needs {need}, and {short.drive} has {size_text(short.free)} free.",
                "" if short.downloads else f"Free up space on {short.drive} for ARK’s Mods folder, then check again.",
                CHOOSE if short.downloads else CHECK)
    if kind == STOPPED:
        done = ready.total - len(ready.todo)
        stop = ready.stop
        detail = {"ark": "ARK was opened, so Connect stopped.",
                  "closed": "Connect was closed before it finished."}.get(stop.reason, stop.detail)
        return ("Download stopped", "warning",
                f"{done} of {ready.total} mods are ready. The rest carries on from here.",
                detail, CONTINUE)
    if kind == MISSING_CARD:
        count = len(ready.todo)
        downloads = [step for step in ready.todo if step.action != SWITCH]
        sizes = [step.size for step in downloads]
        size = None if not sizes or any(item is None for item in sizes) else sum(sizes)
        if not downloads:
            words = "No download needed: this PC keeps the right versions. " + LATER
        else:
            words = (f"{size_text(size)}. " if size else "") + LATER
        return f"{count_text(count)} to get", "neutral", words, "", GET_READY
    if kind == RESTARTS:
        names = titles(RESTART)
        verb = "was" if len(names) == 1 else "were"
        who = "you restart it" if hosted_here else f"{person} restarts it" if person else "the host restarts it"
        return ("Host has to restart", "warning",
                f"{names_text(names)} {verb} updated on Steam after this world started. Joining works again after "
                f"{who}.", "", "")
    if kind == HELD_CARD:
        names = titles(HELD)
        verb = "stays" if len(names) == 1 else "stay"
        whose = "the server’s" if hosted_here else f"{person}’s" if person else "the host’s"
        return "Ready to join", "success", f"{names_text(names)} {verb} on {whose} version until the world restarts.", \
            "", ""
    if kind == READY_CARD:
        if ready.reported:
            host = str((world or {}).get("hostName") or "")
            target = "the server" if hosted_here else pc_words(host, "the host’s PC")
            return "Ready to join", "success", f"The mods on this PC match {target}.", "", ""
        return "Ready to join", "success", f"All {count_text(ready.total)} are on this PC.", "", ""
    # IDLE: the world isn't running
    checked = f"Checked {when_text(ready.checked)}, and again when it starts." if ready.checked else \
        "Checked again when it starts."
    return "Mods ready", "neutral", f"Ready for the mods the world used last. {checked}", "", ""


def restart_first(ctx, world_id, name, parent):
    """Join while only the host's restart helps (board 17, "Host has to restart"): ARK can't join a server that
    runs another version of a mod, so ask first. True when Join may go ahead."""
    sync = getattr(getattr(ctx, "client_mods", None), "sync", None)
    try:
        ready = sync.readiness(world_id) if sync is not None else None
    except Exception:   # noqa: BLE001 - a check never stops Join by itself
        return True
    if ready is None or ready.kind != RESTARTS:
        return True
    names = [step.title or f"Mod {step.id}" for step in ready.steps if step.action == RESTART]
    verb = "was" if len(names) == 1 else "were"
    box = Dialog(parent, "The world has to restart first",
                 f"{names_text(names)} {verb} updated on Steam after {name} started, so this PC has a newer version "
                 "than the server. ARK can’t join until the host restarts the world.",
                 confirm="Join anyway", cancel="Close")
    return box.exec() == QDialog.DialogCode.Accepted


class ReadyLine(QWidget):
    """Under a world's card: is this PC ready to join (board 17)? A state pill, one sentence, progress while
    mods arrive, and the one action that helps (Get mods ready, Cancel, Continue, Choose another folder)."""

    def __init__(self, ctx, world_id, name, world=None):
        super().__init__()
        self.ctx, self.world_id, self.name = ctx, world_id, name
        self.world = world if callable(world) else (lambda: world)   # the worlds/list entry, read when shown
        self.action = ""
        self.fit, self.fitted, self.fit_pending = None, None, False   # the Worlds page's card fitting
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self.pill = Pill("", "neutral")
        top.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch()
        layout.addLayout(top)
        self.words = label("", "person-line", wrap=True)
        layout.addWidget(self.words)
        self.meter = Meter(warn_above=None, tone="accent")
        layout.addWidget(self.meter)
        self.detail = label("", "small", wrap=True)
        layout.addWidget(self.detail)
        self.blocked = label("", "warning-small", wrap=True)
        layout.addWidget(self.blocked)
        self.problem = label("", "field-error", wrap=True)
        layout.addWidget(self.problem)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 2, 0, 0)
        actions.setSpacing(8)
        self.buttons = {}
        for key, (text, glyph, kind) in ACTION_WORDS.items():
            control = button(text, lambda checked=False, key=key: self.act(key), kind, glyph)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setAccessibleName(f"{text} for {name}")
            control.hide()
            self.buttons[key] = control
            actions.addWidget(control)
        actions.addStretch()
        layout.addLayout(actions)
        self.note = label(GONE, "small", wrap=True)
        layout.addWidget(self.note)
        # An equal-height world card gives the line more room than it needs: that room goes below its lines,
        # never between the pill and the sentence (board M17, 22 Dec: a ~50 px gap in "mods to get").
        layout.addStretch(1)
        hosting = getattr(ctx, "hosting", None)
        changed = getattr(hosting, "changed", None)
        if changed is not None and hasattr(changed, "connect"):
            changed.connect(self.refresh)   # ARK opened or closed: Get mods ready turns off or back on
        self.refresh()

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def sync(self):
        return getattr(self.model(), "sync", None)

    def ark_open(self):
        return bool(getattr(getattr(self.ctx, "hosting", None), "ark_client_open", False))

    def readiness(self):
        sync = self.sync()
        return sync.readiness(self.world_id, self.world()) if sync is not None else None

    def refresh(self):
        try:
            ready = self.readiness()
        except RuntimeError:   # its card was just replaced
            return
        set_shown(self, ready is not None)
        if ready is None:
            return
        pill, tone, words, detail, action = card_words(ready, self.world())
        self.pill.set(pill, tone)
        self.words.setText(words)
        alert = ALERT.get(ready.kind, "")
        if self.words.property("alert") != alert:
            self.words.setProperty("alert", alert)
            self.words.setStyleSheet(f"color: {COLORS[alert]};" if alert else "")
        busy = ready.kind == GETTING
        if self.meter.isVisibleTo(self) != busy:
            self.meter.setVisible(busy)
        self.meter.set_value(ready.job.fraction if busy else None)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        self.action = action
        blocked = ARK_OPEN if action in (GET_READY, CONTINUE) and self.ark_open() else ""
        self.blocked.setText(blocked)
        self.blocked.setVisible(bool(blocked))
        for key, control in self.buttons.items():
            shown = key == action or (action == NEXT and key == CANCEL)
            if control.isVisibleTo(self) != shown:
                control.setVisible(shown)
            if key == action and control.isEnabled() != (not blocked):
                control.setEnabled(not blocked)
        if not action and self.problem.text():
            self.problem.setText("")
        self.problem.setVisible(bool(self.problem.text()))
        self.note.setVisible(ready.gone)
        set_tip(self.pill, READY_TIP)
        self.setAccessibleName(f"Mods for {self.name}: {pill}. {words}")
        self.refit()

    def refit(self):
        """The Worlds cards are all as tall as the tallest (worlds.CardSizer), fitted when the list is built: when
        the card's mods lines grow or shrink later (a download starts, a stop says why, the server's line shows),
        they are fitted again, so nothing is cut off at a card's foot. Looked at once the lines have refreshed."""
        if callable(self.fit) and not self.fit_pending:
            self.fit_pending = True
            QTimer.singleShot(0, self, self._refit)

    def _refit(self):
        self.fit_pending = False
        lines = self.parentWidget() or self   # this line and, for a world this PC hosts, the server's line
        if lines.width() <= 0:
            return
        height = lines.heightForWidth(lines.width()) if lines.hasHeightForWidth() else lines.sizeHint().height()
        shown = (self.isHidden(), height)
        if shown != self.fitted:
            self.fitted = shown
            try:
                self.fit()
            except RuntimeError:   # the page was closed meanwhile
                self.fit = None

    # Actions -------------------------------------------------------------------------------------------
    def act(self, action):
        sync, model = self.sync(), self.model()
        if sync is None or model is None:
            return
        self.problem.setText("")
        if action == CANCEL and getattr(model, "through_steam", False) is True:
            model.steam.stop()
        elif action == CANCEL:
            model.cancel()
        elif action == STEAM:
            model.download(self.world_id)
        elif action == NEXT:
            model.steam.next()
        elif action in (GET_READY, CONTINUE):
            if self.ark_open():
                self.refresh()
                return
            self.get_ready(sync)
        elif action == CHECK:
            sync.check_again(self.world_id)
        elif action == CHOOSE:
            self.choose_folder(sync)
        self.refresh()

    def get_ready(self, sync):
        room = sync.room(self.world_id)
        if room is None:
            sync.get_ready(self.world_id)
            return
        choice = self.ask_room(room)
        if choice == "raise":
            sync.raise_limit(self.world_id, room.raise_to, lambda: sync.get_ready(self.world_id))
        elif choice == "skip":
            sync.get_ready(self.world_id, keep=False)

    def ask_room(self, room):
        """Board 20: three equal choices, none of them the default. "raise", "skip" or None."""
        dialog = StoreRoom(self.window(), room)
        dialog.exec()
        return dialog.choice

    def choose_folder(self, sync):
        ready = self.readiness()
        need = ready.short.need if ready is not None and ready.short is not None else 0
        folder = self.pick_folder()
        if not folder:
            return

        def done(error):
            try:
                self.problem.setText(error)
                self.refresh()
            except RuntimeError:   # its card was replaced meanwhile
                pass

        sync.move_downloads(folder, need, done)

    def pick_folder(self):
        return QFileDialog.getExistingDirectory(self.window(), "Choose a folder for mod downloads")


class ChoiceRow(QAbstractButton):
    """One of a dialog's equal choices (board 20): an icon tile, a title and a line, a chevron. Painted, so the
    three rows are exactly alike and none of them looks like the default."""

    def __init__(self, key, glyph, title, detail):
        super().__init__()
        self.key = key
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(title)
        self.setAccessibleDescription(detail)
        self.setObjectName("choiceRow")
        self.box = QHBoxLayout(self)
        self.box.setContentsMargins(16, 12, 14, 12)
        self.box.setSpacing(14)
        tile = QLabel()
        tile.setObjectName("toastTile")
        tile.setFixedSize(36, 36)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setPixmap(icon_pixmap(glyph, "accentHighlight", 18))
        self.box.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label(title, "row-title", wrap=True)
        self.line = label(detail, "small", wrap=True)
        words.addWidget(self.title)
        words.addWidget(self.line)
        self.box.addLayout(words, 1)
        chevron = QLabel()
        chevron.setPixmap(icon_pixmap("Chevron", "secondary", 16))
        chevron.setFixedSize(QSize(16, 16))
        self.box.addWidget(chevron, 0, Qt.AlignmentFlag.AlignVCenter)
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    # Sized from heightForWidth at a dialog's width, never from the wrapped words' own hints: those measure the
    # words at a narrow guess (narrower still on a small screen) and made the dialog twice as tall as its rows.
    ROW_WIDTH = Dialog.WIDTH - 44

    def sizeHint(self):   # noqa: N802
        return QSize(self.ROW_WIDTH, self.heightForWidth(self.ROW_WIDTH))

    def minimumSizeHint(self):   # noqa: N802
        return QSize(280, self.heightForWidth(self.ROW_WIDTH))

    def hasHeightForWidth(self):   # noqa: N802
        return True

    def heightForWidth(self, width):   # noqa: N802
        return self.box.heightForWidth(width) if self.box.hasHeightForWidth() else self.box.sizeHint().height()

    def enterEvent(self, event):   # noqa: N802
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):   # noqa: N802
        super().leaveEvent(event)
        self.update()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        from ..theme import color
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QColor(color("glassBorder"))
        if self.underMouse() and self.isEnabled():
            pen.setAlpha(min(255, pen.alpha() + 70))   # a calm lighter border under the pointer
        painter.setPen(QPen(pen, 1))
        painter.setBrush(color("solidCard"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)


class StoreRoom(Dialog):
    """Board 20: keeping the replaced versions would take the old-version store over its limit. Three equal
    rows (raise the limit, update without keeping, not now), no default, and nothing changes until one is
    clicked."""

    def __init__(self, parent, room):
        names = names_text(room.titles)
        super().__init__(parent, "The old mod files need more room",
                         f"Updating {names} and keeping their old files needs {whole_size(room.needed)}. The limit "
                         f"on this PC is {whole_size(room.limit)}. Nothing has been changed.",
                         cancel=None, close_x=True, header_icon="Storage")
        self.setMinimumWidth(self.MAX_WIDTH)   # the rows read best wide (board 20)
        self.choice = None
        free = f" {room.drive} has {whole_size(room.free)} free." if room.free is not None and room.drive else ""
        whole = f"{round(room.raise_to / 1024**3)} GB"
        anyway = tuple(getattr(room, "kept_anyway", ()) or ())
        loose = [title for title in room.titles if title not in anyway]
        skip = f"No roll back for {names_text(loose)}."
        if anyway:   # never deleted, whatever is picked here (mod_store.protect)
            skip += " " + KEPT_ANYWAY.format(names=names_text(list(anyway)))
        self.rows = [ChoiceRow("raise", "Storage", "Raise the limit on this PC", f"To {whole}.{free}"),
                     ChoiceRow("skip", "Download", "Update without keeping old files", skip),
                     ChoiceRow(None, "Clock", "Not now", "Nothing updates. The mods on this PC stay as they are.")]
        for row in self.rows:
            row.clicked.connect(lambda checked=False, key=row.key: self.pick(key))
            self.body.addWidget(row)

    def pick(self, key):
        self.choice = key
        self.accept()


class StoreRow(SettingRow):
    """Settings → Mods on this PC: the old mod files kept for switching back (mod_store, board 18's "Old files
    kept"), and Clear. Read when Settings opens; nothing is removed without the player's own click."""

    def __init__(self, ctx):
        super().__init__("Old mod files", "")
        self.ctx = ctx
        self.clear_button = button("Clear", self.ask_clear, "ghost")
        self.clear_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clear_button.setAccessibleName("Clear old mod files")
        self.add(self.clear_button)
        self.add(hint(STORE_TIP))
        self.used = None
        self.wanted = False   # Settings opened: read it as soon as ARK's folder is known
        self.hide()   # until it has been read
        changed = getattr(getattr(ctx, "client_mods", None), "changed", None)
        if changed is not None and hasattr(changed, "connect"):
            changed.connect(self.first_look)

    def store(self):
        engine = getattr(getattr(self.ctx, "client_mods", None), "engine", None)
        return getattr(getattr(engine, "workshop", None), "store", None)

    def busy(self):
        model = getattr(self.ctx, "client_mods", None)
        return model is not None and (model.job is not None or bool(model.queue))

    def load(self):
        self.wanted = True
        store = self.store()
        if store is None:   # ARK's folder isn't known yet: first_look reads it once it is
            return
        read_later(self, "store", lambda: (store.used(), store.limit), self.show_used)

    def first_look(self):
        if self.wanted and self.used is None and self.store() is not None:
            self.load()

    def show_used(self, answer):
        used, limit = answer
        self.used = used
        self.detail.setText(f"{whole_size(used) if used else '0 MB'} of {whole_size(limit)} on this PC. Installed "
                            "mods don’t count.")
        self.detail.show()
        self.clear_button.setEnabled(used > 0)
        self.show()

    def ask_clear(self):
        store = self.store()
        if store is None or not self.used:
            return
        if self.busy():
            self.detail.setText("Wait until the mod download finishes, then clear.")
            return
        box = Dialog(self.window(), "Clear the old mod files?",
                     f"This frees {whole_size(self.used)}. A world whose host still runs one of these versions then "
                     "needs a download again before you can join.", confirm="Clear", destructive=True)
        if box.exec() != QDialog.DialogCode.Accepted or self.busy():
            return
        self.clear_button.setEnabled(False)
        read_later(self, "store clear", lambda: (store.clear(), (store.used(), store.limit))[1], self.cleared)

    def cleared(self, answer):
        self.show_used(answer)
        model = getattr(self.ctx, "client_mods", None)
        if model is not None:
            model.check()   # what Get mods ready would do changes: a switch is a download again
