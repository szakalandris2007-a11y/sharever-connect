"""ARK mods on this PC: the line under a friend's world, the check before Join, and Settings → ARK mods."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..client_mods import BY_CONNECT, BY_GAME, BY_STEAM
from ..client_mods_qt import SERVER, count_text, server_offer, server_status, size_text
from ..components import plain_tip
from ..components import Dialog, Meter, SettingRow, button, hint, label, set_shown
from ..steam_get import page_words

MODS_TIP = ("ARK needs the same mods as the world, and it only takes mods your own Steam has. Get them in Steam opens "
            "each missing mod in Steam, and you press Subscribe there. Steam downloads them, and ARK installs them in "
            "its main menu. Without this, ARK downloads them when you join, which can take a long time or time out.")
# Before Join (0.5.0). Joining is never blocked by it.
STEAM_FIRST = ("Get them in Steam first, or let ARK download them when you join. ARK may time out while it does. "
               "Then wait until it’s done and join again.")
ARK_INSTALLS = ("Steam has them or is downloading them. Open ARK and wait in its main menu until it has installed them, "
                "then join. If you join now, ARK may time out. Then wait until it’s done and join again.")
SERVER_TIP = ("This PC hosts this world. Its server needs the same mods, and the first Start downloads them, "
              "which can take a while. Get ready now downloads them ahead, into the ARK server files on this PC. "
              "Nothing starts and nothing changes in the world: the mods are only used when you press Start. "
              "They come from Steam, so how fast they download depends on Steam.")
NO_ARK = "ARK: Survival Evolved wasn’t found on this PC, so there’s no Mods folder yet."
FOLDER_TIP = "Opens ARK’s Mods folder (ShooterGame\\Content\\Mods) in File Explorer."
STATE_WORDS = {"ready": "on this PC", "update": "update available", "missing": "not on this PC yet"}
SOURCE_WORDS = {BY_CONNECT: "Added by Connect", BY_STEAM: "From your Steam subscriptions", BY_GAME: "comes with ARK"}


class ModsLine(QWidget):
    """Under a friend's world: "3 mods ready ✓", the Get mods ready / Later offer, or the progress bar."""

    def __init__(self, ctx, world_id, name):
        super().__init__()
        self.ctx, self.world_id, self.name = ctx, world_id, name
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)
        self.status = label("", "small", wrap=True)
        layout.addWidget(self.status)
        self.offer = label("", "muted", wrap=True)
        layout.addWidget(self.offer)
        self.meter = Meter(warn_above=None)
        layout.addWidget(self.meter)
        self.error = label("", "error", wrap=True)
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.download = button("Get mods ready", self.start, "secondary", "Download")   # 21 Dec, its own name
        self.download.setAccessibleName(f"Download the mods for {name}")
        self.later = button("Later", self.dismiss, "ghost")
        self.later.setToolTip("Hide this for now. You can still download the mods from here before you join.")
        self.stop = button("Cancel", self.cancel, "ghost")
        self.stop.setToolTip("Stop the download. Mods that already finished stay on this PC.")
        for widget in (self.download, self.later, self.stop):
            actions.addWidget(widget)
        self.tip = hint(MODS_TIP)
        actions.addWidget(self.tip)
        actions.addStretch()
        layout.addLayout(actions)
        self.refresh()

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def start(self):
        model = self.model()
        if model is None:
            return
        steam = getattr(model, "steam", None)
        if steam is not None and steam.place(self.world_id) is not None:
            steam.next()
        else:
            model.download(self.world_id)

    def dismiss(self):
        model = self.model()
        if model is not None:
            model.later(self.world_id)

    def cancel(self):
        model = self.model()
        if model is None:
            return
        if through_steam(model):
            model.steam.stop()
        else:
            model.cancel()

    def refresh_steam(self, model, mods):
        """Through Steam: how many are missing, or the mod whose page is open in Steam."""
        place, wanted = model.steam.place(self.world_id), len(mods.not_in_steam)
        offer = bool(wanted) and place is None and model.should_offer(self.world_id)
        self.status.setText(page_words(place) if place else f"{count_text(wanted)} not in your Steam yet" if wanted
                            else f"ARK still has to install {count_text(len(mods.needed))}")
        self.offer.setText("" if place else STEAM_FIRST if offer else ARK_INSTALLS if not wanted else "")
        self.offer.setVisible(bool(self.offer.text()))
        self.meter.setVisible(False)
        self.error.setText(model.steam.problem)
        self.error.setVisible(bool(model.steam.problem))
        self.download.setText("Next mod" if place else "Get them in Steam")
        self.download.setVisible(bool(place or wanted))
        self.later.setVisible(offer)
        self.stop.setVisible(bool(place))
        self.tip.setVisible(True)
        self.setAccessibleName(f"Mods for {self.name}: {self.status.text()}")
        set_shown(self, not mods.ready)

    def refresh(self):
        model = self.model()
        mods = model.world(self.world_id) if model is not None else None
        set_shown(self, mods is not None)
        if mods is None:
            return
        if through_steam(model):
            self.refresh_steam(model, mods)
            return
        busy = mods.job is not None
        queued = model.queued(self.world_id)
        offer = model.should_offer(self.world_id) and not mods.error
        self.status.setText("Waiting for the other download to finish…" if queued else mods.status())
        self.status.setProperty("role", "small")
        self.offer.setText(mods.offer(self.name) if offer else "")
        self.offer.setVisible(offer)
        hold_height(self.status, busy)
        if self.meter.isVisibleTo(self) != busy:
            self.meter.setVisible(busy)
        self.meter.set_value(mods.job.fraction if busy else None)
        self.error.setText(mods.error)
        self.error.setVisible(bool(mods.error) and not busy)
        needed = bool(mods.needed)
        self.download.setVisible(needed and not busy and not queued)
        self.download.setText("Try again" if mods.error else "Get mods ready")
        self.later.setVisible(offer)
        self.stop.setVisible(busy or queued)
        self.tip.setVisible(needed or busy or queued)
        self.status.setToolTip(plain_tip("\n".join(f"{item.title or 'Workshop item ' + item.id}: "
                                                   f"{STATE_WORDS[item.state]}" for item in mods.states)))
        self.setAccessibleName(f"Mods for {self.name}: {self.status.text()}")
        # All there and nothing going on: no line at all (0.4.8 feedback: "Mods ready ✓" on every row).
        set_shown(self, not (mods.ready and not busy and not queued and not mods.error))


class ServerLine(QWidget):
    """Under a world this PC hosts: get the server's mods (and server files) before the first Start."""

    def __init__(self, ctx, world_id, name):
        super().__init__()
        self.ctx, self.world_id, self.name = ctx, world_id, name
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)
        self.status = label("", "small", wrap=True)
        layout.addWidget(self.status)
        self.offer = label("", "muted", wrap=True)
        layout.addWidget(self.offer)
        self.meter = Meter(warn_above=None)
        layout.addWidget(self.meter)
        self.error = label("", "error", wrap=True)
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.ready = button("Get ready now", self.start, "secondary", "Download")
        self.ready.setAccessibleName(f"Get the server ready for {name}")
        self.later = button("Later", self.dismiss, "ghost")
        self.later.setToolTip("Hide this for now. Start still downloads what’s missing.")
        self.stop = button("Cancel", self.cancel, "ghost")
        self.stop.setToolTip("Stop the download. Mods that already finished stay on this PC.")
        self.tip = hint(SERVER_TIP)
        for widget in (self.ready, self.later, self.stop, self.tip):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        self.refresh()

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def start(self):
        model = self.model()
        if model is None:
            return
        if not model.server_files_ready():
            from .common import HOSTING
            self.ctx.open_view(HOSTING)   # the server files come first; the mods are offered right after
            return
        model.download(self.world_id, SERVER)

    def dismiss(self):
        model = self.model()
        if model is not None:
            model.later(self.world_id, SERVER)

    def cancel(self):
        model = self.model()
        if model is not None:
            model.cancel()

    def refresh(self):
        model = self.model()
        mods = model.server(self.world_id) if model is not None else None
        set_shown(self, mods is not None)
        if mods is None:
            return
        busy = mods.job is not None
        queued = model.queued(self.world_id, SERVER)
        files = model.server_files_ready()
        offer = model.should_offer(self.world_id, SERVER)
        self.status.setText("Waiting for the other download to finish…" if queued else server_status(mods))
        self.offer.setText(server_offer(mods, files) if offer else "")
        self.offer.setVisible(offer)
        hold_height(self.status, busy)
        if self.meter.isVisibleTo(self) != busy:
            self.meter.setVisible(busy)
        self.meter.set_value(mods.job.fraction if busy else None)
        self.error.setText(mods.error)
        self.error.setVisible(bool(mods.error) and not busy)
        needed = bool(mods.needed)
        self.ready.setVisible(needed and not busy and not queued)
        self.ready.setText("Try again" if mods.error else "Get ready now")
        self.later.setVisible(offer)
        self.stop.setVisible(busy or queued)
        self.tip.setVisible(needed or busy or queued)
        self.setAccessibleName(f"Server for {self.name}: {self.status.text()}")
        set_shown(self, not (mods.ready and not busy and not queued and not mods.error))


def hold_height(words, busy):
    """While a download runs its line only grows, never jumps back (0.4.9: the app jumped on every progress
    tick as the wrapped status changed between one and two lines). Back to normal when it's done."""
    if busy:
        words.setMinimumHeight(max(words.minimumHeight(), words.sizeHint().height(),
                                   words.heightForWidth(words.width()) if words.width() > 0 else 0))
    elif words.minimumHeight():
        words.setMinimumHeight(0)


def through_steam(model):
    """Whether the game's mods come through the player's own Steam (the app; tests may keep Connect's download)."""
    return getattr(model, "through_steam", False) is True


def join_own(ctx):
    """Join the world this PC hosts: the server has its own mods, but the player's ARK needs them in Steam too."""
    hosting = ctx.hosting
    if through_steam(getattr(ctx, "client_mods", None)):
        from .worlds import web_world_id
        key = getattr(getattr(hosting, "evidence", None), "world", None)
        world = next((item for item in getattr(hosting, "worlds", ()) if item.key == key), None)
        world_id = web_world_id(world) if world is not None else None
        if world_id and not check_before_join(ctx, world_id, world.title, ctx.window):
            return False
    hosting.request_join()
    return True


def check_before_join(ctx, world_id, name, parent):
    """True when Join may go ahead. When mods are missing or downloading, ask first."""
    model = getattr(ctx, "client_mods", None)
    fresh = getattr(model, "is_fresh", None)
    if callable(fresh) and world_id in getattr(model, "lists", {}) and not fresh(world_id):
        model.reread(world_id)   # 0.4.9: the offer goes by the newest list from the next answer on
    # Mods part D hook: Smart Mod Sync knows when only the host's restart helps; say so before ARK can't join.
    from .mods_ready import restart_first
    if not restart_first(ctx, world_id, name, parent):
        return False
    mods = model.world(world_id) if model is not None else None
    if mods is None or not mods.needed:
        return True
    if through_steam(model):
        wanted = len(mods.not_in_steam)
        if not wanted:
            box = Dialog(parent, f"ARK still has to install {count_text(len(mods.needed))}", ARK_INSTALLS,
                         confirm="Join anyway", cancel="Wait")
            joins = box.exec() == Dialog.DialogCode.Accepted
            model.steam.follow()
            return joins
        verb = "isn’t" if wanted == 1 else "aren’t"
        box = Dialog(parent, f"{count_text(wanted)} {verb} in your Steam yet", STEAM_FIRST,
                     confirm="Get them in Steam", cancel="Join anyway")
        if box.exec() == Dialog.DialogCode.Accepted:
            model.download(world_id)
            return False
        model.steam.follow()   # ARK gets them now: say when they are there
        return True
    if mods.job is not None:
        box = Dialog(parent, "The mods are still downloading",
                     f"{mods.status()}. If you join now, ARK downloads the rest itself, which can take a long time "
                     "or fail. You can join as soon as the download finishes.", confirm="Join anyway", cancel="Wait")
        return box.exec() == Dialog.DialogCode.Accepted
    size = size_text(mods.size)
    what = count_text(len(mods.needed)) + (f" ({size})" if size else "")
    box = Dialog(parent, f"{name} needs {what} you don’t have yet",
                 "If you join now, ARK downloads them when you connect, which can take a long time or fail. "
                 "Connect can download them first. Then press Join again.",
                 confirm="Download first", cancel="Join anyway")
    if box.exec() == Dialog.DialogCode.Accepted:
        model.download(world_id)
        return False
    return True


class ModsSection:
    """Settings → ARK mods: what's in ARK's Mods folder, its size, which world uses it, and the folder."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.summary = SettingRow("Mods on this PC", "Looking at ARK’s Mods folder…")
        self.open_button = button("Open mods folder", self.open, "ghost", "Folder")
        self.open_button.setToolTip(FOLDER_TIP)
        self.summary.add(self.open_button)
        self.summary.add(hint(MODS_TIP))
        self.list = QWidget()
        self.list_layout = QVBoxLayout(self.list)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        # Mods part D hook: the old mod files kept for switching back (mod_store), and Clear.
        from .mods_ready import StoreRow
        self.store = StoreRow(ctx)
        self.rows = [self.summary, self.store, self.list]
        self.shown = None
        model = self.model()
        if model is not None:
            model.changed.connect(self.refresh)

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def open(self):
        model = self.model()
        if model is None or not model.open_folder():
            self.summary.detail.setText(NO_ARK)

    def load(self):
        """Read the folder again (sizes take a moment). Called when Settings opens."""
        model = self.model()
        if model is not None:
            model.read_inventory()
            self.store.load()

    def refresh(self):
        model = self.model()
        if model is None:
            self.summary.detail.setText("Mods aren’t available in this build.")
            self.open_button.setEnabled(False)
            return
        items = model.inventory
        if items is None:
            return
        if model.folder() is None:
            self.summary.detail.setText(NO_ARK)
            self.open_button.setEnabled(False)
        else:
            total = sum(size for _, size, _ in items)
            self.summary.detail.setText(f"{count_text(len(items))} · {size_text(total) or '0 MB'} on disk" if items
                                        else "No mods yet. Mods a world needs appear here once ARK has installed them.")
            self.open_button.setEnabled(True)
        lines = tuple((number, size, source, model.title(number), tuple(model.used_by(number)))
                      for number, size, source in items)
        if lines == self.shown:
            return
        self.shown = lines
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().hide()   # gone at once, not after the next paint
                item.widget().deleteLater()
        for number, size, source, title, used in lines[:200]:
            if source == BY_GAME:   # part of ARK: its name and where it comes from say it all
                row = SettingRow(f"{title} · {SOURCE_WORDS[BY_GAME]}", size_text(size) or "0 MB")
                row.setAccessibleName(f"Mod {title}, comes with ARK")
                self.list_layout.addWidget(row)
                continue
            parts = [size_text(size) or "0 MB", SOURCE_WORDS.get(source, "Added outside Connect")]
            parts.append(("Used by " + ", ".join(used[:3])) if used else "Not used by your worlds")
            row = SettingRow(title or f"Workshop item {number}", " · ".join(parts))
            row.setAccessibleName(f"Mod {title or number}")
            self.list_layout.addWidget(row)


MOD_STATES = {"ready": "Installed and up to date", "update": "Update available", "missing": "Needs download"}


NOT_IN_STEAM = "Not in your Steam yet"


def mod_state_text(item, mods, steam=False):
    """One mod's state on this PC, in the words the Mods section shows."""
    from ..client_mods import BUILT_IN
    if item.id in BUILT_IN:
        return "Comes with ARK"
    job = mods.job
    if job is not None and item.id in job.numbers:
        position = job.numbers.index(item.id)
        if position == job.index:
            if job.checking:
                return "Checking…"
            if job.installing:
                return "Installing · a big mod can take a few minutes"
            part = int(min(1.0, job.done / item.size) * 100) if item.size else None
            return f"Downloading {part}%" if part is not None else "Downloading…"
        if position > job.index:
            return "Waiting to download"
    if mods.error and item.state != "ready":
        return f"Failed (code M20) – {mods.error}"
    if steam and item.state != "ready":
        return "In Steam, ARK still has to install it" if item.source == BY_STEAM else NOT_IN_STEAM
    return MOD_STATES.get(item.state, item.state)


class ModsPanel(QWidget):
    """A world's Mods section (0.4.9): every mod in sharever.app's current list with its state on this PC,
    its size and when it was checked; mods here that no world uses any more; Check mods now; Download again.
    Values change in place: rows are only added or removed when the list itself changes (no flicker)."""

    summary_changed = Signal(str)   # "1 of 1 ready on this PC · checked 21:14", for a folding card's header

    def __init__(self, ctx, world_id=None, name="this world", kind=None, embedded=False):
        super().__init__()
        self.ctx, self.world_id, self.name, self.kind = ctx, world_id, name, kind
        self.embedded = embedded   # in a folding card: its header says the count and holds Check mods now
        self.summary = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.header = label("", "group")
        top.addWidget(self.header, 1)
        self.check = button("Check mods now", self.check_now, "ghost", "Refresh")
        self.check.setToolTip("Reads the world’s mods from sharever.app again and looks at the Mods folder on "
                              "this PC.")
        top.addWidget(self.check, 0)
        layout.addLayout(top)
        self.checked = label("", "small")
        layout.addWidget(self.checked)
        if embedded:
            self.header.hide()
            self.check.hide()
            self.checked.hide()
            layout.setContentsMargins(0, 8, 0, 4)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(4)
        layout.addLayout(self.rows_box)
        self.rows = {}      # (mod id, leftover) -> (state label, size label, Download again)
        self.shown_ids = None
        model = self.model()
        if model is not None:
            model.changed.connect(self.refresh)
        self.read_fresh()
        self.refresh()

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def read_fresh(self):
        """Opened: the live list from sharever.app, never only what was read a while ago."""
        model = self.model()
        fresh = getattr(model, "is_fresh", None)
        if callable(fresh) and self.world_id and not fresh(self.world_id) and model.available():
            model.reread(self.world_id)

    def set_world(self, world_id, name):
        if world_id != self.world_id:
            self.world_id, self.name, self.shown_ids = world_id, name, None
            self.read_fresh()
        self.refresh()

    def check_now(self):
        model = self.model()
        if model is not None and self.world_id:
            model.check_now(self.world_id)
            self.checked.setText("Checking…")
            self.refresh()

    def mods(self):
        model = self.model()
        if model is None or not self.world_id:
            return None
        if self.kind == SERVER or (self.kind is None and model.server(self.world_id) is not None):
            return model.server(self.world_id)
        return model.world(self.world_id)

    def for_server(self):
        """The list shows the server's own copies (a world this PC hosts), not the player's game."""
        model = self.model()
        return self.kind == SERVER or (self.kind is None and model is not None
                                       and model.server(self.world_id) is not None)

    def again(self, number):
        model = self.model()
        if model is not None:
            model.download_mod(self.world_id, number, SERVER if self.kind == SERVER else "game")

    def _row(self, number, title, leftover):
        line = QHBoxLayout()
        line.setSpacing(10)
        name = label(f"{title or 'Workshop item'} · {number}", "body", wrap=True)
        line.addWidget(name, 3)
        state = label("", "small", wrap=True)
        line.addWidget(state, 3)
        size = label("", "mono")
        size.setMinimumWidth(70)
        line.addWidget(size, 0)
        again = button("Download again", lambda checked=False, n=number: self.again(n), "ghost")
        if through_steam(self.model()) and not self.for_server():
            again.setText("Open in Steam")
        again.setVisible(False)
        line.addWidget(again, 0)
        self.rows_box.addLayout(line)
        self.rows[(number, leftover)] = (name, state, size, again)

    def _clear(self):
        while self.rows_box.count():
            item = self.rows_box.takeAt(0)
            inner = item.layout()
            while inner is not None and inner.count():
                widget = inner.takeAt(0).widget()
                if widget is not None:
                    widget.hide()
                    widget.deleteLater()
        self.rows = {}

    def refresh(self):
        model = self.model()
        mods = self.mods()
        set_shown(self, model is not None and bool(self.world_id))
        if model is None or not self.world_id:
            return
        states = tuple(mods.states) if mods is not None else ()
        leftovers = model.leftovers(self.world_id) if hasattr(model, "leftovers") else []
        steam = through_steam(model) and not self.for_server()
        place = "for the server" if through_steam(model) and not steam else "on this PC"
        ids = (steam,) + tuple((item.id, False) for item in states) + tuple(
            (number, True) for number, _, _ in leftovers)
        if ids != self.shown_ids:   # the list itself changed: rows added or removed once, not per tick
            self._clear()
            for item in states:
                self._row(item.id, item.title, False)
            for number, _, title in leftovers:
                self._row(number, title, True)
            self.shown_ids = ids
        ready = sum(1 for item in states if item.state == "ready")
        if mods is None:
            self.header.setText("Mods: reading the list from sharever.app…" if model.lists.get(self.world_id) is None
                                else "This world uses no mods")
        else:
            self.header.setText(f"{ready} of {len(states)} mod{'' if len(states) == 1 else 's'} ready {place}")
        when = getattr(model, "checked_wall", {}).get(self.world_id)
        if when:
            import time as _time
            self.checked.setText("Last checked " + _time.strftime("%H:%M:%S", _time.localtime(when)))
        if mods is None:
            summary = self.header.text()
        else:
            summary = f"{ready} of {len(states)} ready {place}"
        if self.checked.text() == "Checking…":
            summary += " · checking…"
        elif when:
            import time as _time
            summary += " · checked " + _time.strftime("%H:%M", _time.localtime(when))
        if summary != self.summary:
            self.summary = summary
            self.summary_changed.emit(summary)
        for item in states:
            name, state, size, again = self.rows[(item.id, False)]
            name.setText(f"{item.title or 'Workshop item'} · {item.id}")
            words = mod_state_text(item, mods, steam)
            state.setText(words)
            size.setText(size_text(item.size) or "—")
            busy = mods.job is not None and item.id in mods.job.numbers
            again.setVisible(not busy and words.startswith(("Failed", "Needs download", "Update available", NOT_IN_STEAM)))
        for number, bytes_, title in leftovers:
            name, state, size, again = self.rows[(number, True)]
            state.setText("Not used by this world")
            size.setText(size_text(bytes_) or "—")
