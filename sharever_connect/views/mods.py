"""ARK mods on this PC: the line under a friend's world, the check before Join, and Settings → ARK mods."""

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..client_mods import BY_CONNECT, BY_GAME, BY_STEAM
from ..client_mods_qt import SERVER, count_text, server_offer, server_status, size_text
from ..components import plain_tip
from ..components import IconTile, Meter, OneLine, SettingRow, button, hint, label, set_shown
from ..steam_get import CollectionPlace, page_words

MODS_TIP = ("ARK only takes mods your own Steam has. Get them in Steam opens each missing one, and you press "
            "Subscribe there. ARK installs them in its main menu.")
# On the world card. Before Join itself, views/join_gate.py asks.
STEAM_FIRST = "Get them in Steam. You can join as soon as Steam and ARK have them."
ARK_INSTALLS = ("Steam has them or is downloading them. Open ARK and wait in its main menu until it has installed them, "
                "then join.")
SERVER_TIP = ("Downloads the server’s mods now instead of at the first Start. Nothing starts and nothing changes in "
              "the world.")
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
        layout.addStretch(1)   # room a taller card gives goes below the lines, never between them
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
        from .mods_ready import names_text
        named = names_text(_titles(mods.not_in_steam or mods.needed))
        self.status.setText(page_words(place) if place else
                            f"{count_text(wanted)} not in your Steam yet: {named}" if wanted
                            else f"ARK still has to install {count_text(len(mods.needed))}: {named}")
        self.offer.setText("" if place else STEAM_FIRST if offer else ARK_INSTALLS if not wanted else "")
        self.offer.setVisible(bool(self.offer.text()))
        self.meter.setVisible(False)
        self.error.setText(model.steam.problem)
        self.error.setVisible(bool(model.steam.problem))
        everything = wanted > 1 and bool(model.collections.get(self.world_id))
        self.download.setText("One by one" if isinstance(place, CollectionPlace) else "Next mod" if place else
                              "Get all in Steam" if everything else "Get them in Steam")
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
        self.status.setToolTip(plain_tip("\n".join(f"{item.title or 'Mod ' + item.id}: "
                                                   f"{STATE_WORDS[item.state]}" for item in mods.states)))
        self.setAccessibleName(f"Mods for {self.name}: {self.status.text()}")
        # All there and nothing going on: no line at all (0.4.8 feedback: "Mods ready ✓" on every row).
        set_shown(self, not (mods.ready and not busy and not queued and not mods.error))


SERVER_FILES_TOO = " + the ARK server files, about 36 GB"
WORLD_RUNS = "It can go on once no world runs on this PC."


class ServerLine(QWidget):
    """Under a world this PC hosts: get the server's mods (and server files) before the first Start."""

    def __init__(self, ctx, world_id, name):
        super().__init__()
        self.ctx, self.world_id, self.name = ctx, world_id, name
        across = QHBoxLayout(self)
        across.setContentsMargins(0, 4, 0, 0)
        across.setSpacing(14)
        across.addWidget(IconTile("puzzle", 40), 0, Qt.AlignmentFlag.AlignTop)   # a card of its own on the Overview
        layout = QVBoxLayout()
        layout.setSpacing(8)
        across.addLayout(layout, 1)
        self.status = label("", "row-title", wrap=True)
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
        self.pause = button("Pause", self.hold, "ghost")
        self.pause.setToolTip("Continue gets the rest later. What is already downloaded stays on this PC.")
        self.stop = button("Cancel", self.cancel, "ghost")
        self.stop.setToolTip("Stop the download. Mods that already finished stay on this PC.")
        self.tip = hint(SERVER_TIP)
        for widget in (self.ready, self.later, self.pause, self.stop, self.tip):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch(1)   # room a taller card gives goes below the lines, never between them (as in ReadyLine)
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

    def hold(self):
        model = self.model()
        if model is not None:
            model.pause(self.world_id, SERVER)

    def cancel(self):
        model = self.model()
        if model is None:
            return
        if self.paused(model) is not None:
            model.dismiss_offer(self.world_id, SERVER)
        else:
            model.cancel(self.world_id, SERVER)

    def paused(self, model):
        """(Run, the mods left) while this world's download is paused, else None."""
        look = getattr(model, "offer_of", None)
        held = look(self.world_id, SERVER) if callable(look) else None
        return held if held is not None and held[0].paused and not model.under_way(self.world_id, SERVER) else None

    def refresh(self):
        model = self.model()
        mods = model.server(self.world_id) if model is not None else None
        set_shown(self, mods is not None)
        if mods is None:
            return
        held = self.paused(model)
        busy = mods.job is not None and held is None
        queued = model.queued(self.world_id, SERVER)
        files = model.server_files_ready()
        offer = model.should_offer(self.world_id, SERVER) and held is None
        done = model.just_finished(self.world_id, SERVER) if mods.ready and not busy and not queued else ""
        words = "Waiting for the other download to finish…" if queued else server_status(mods) \
            if held is None else f"Server: mod download paused · {left_text(*held)}"
        self.status.setText(words + SERVER_FILES_TOO if offer and not files else words)
        self.ready.setToolTip(plain_tip(server_offer(mods, files)) if offer else "")   # the line above has the number and the size
        active = getattr(getattr(self.ctx, "hosting", None), "active", None)
        waits = held is not None and callable(active) and active() is True   # the server folder is in use
        self.offer.setText(WORLD_RUNS if waits else f"Finished: {done}." if done else "")
        self.offer.setVisible(bool(self.offer.text()))
        hold_height(self.status, busy)
        if self.meter.isVisibleTo(self) != busy:
            self.meter.setVisible(busy)
        self.meter.set_value(mods.job.fraction if busy else None)
        self.error.setText(mods.error)
        self.error.setVisible(bool(mods.error) and not busy)
        needed = bool(mods.needed)
        self.ready.setVisible(needed and not busy and not queued)
        self.ready.setText("Continue" if held is not None else "Try again" if mods.error else "Get ready now")
        self.ready.setEnabled(not waits)
        self.later.setVisible(offer)
        self.pause.setVisible(busy or queued)
        self.stop.setVisible(busy or queued or held is not None)
        self.tip.setVisible(needed or busy or queued)
        self.setAccessibleName(f"Server for {self.name}: {self.status.text()}")
        # All there: no line, but for a while after a download it says how that ended.
        set_shown(self, not (mods.ready and not busy and not queued and not mods.error and not done))


def left_text(run, rest):
    """How much of a download is left: "2 of 5 mods left"."""
    return f"{len(rest)} of {len(run.mods)} mods left" if len(run.mods) > 1 else "1 mod left"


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
    if through_steam(model):   # the app: Join starts only when every mod is really ready (views/join_gate.py)
        from .join_gate import may_join
        return may_join(ctx, world_id, name, parent)
    fresh = getattr(model, "is_fresh", None)
    if callable(fresh) and world_id in getattr(model, "lists", {}) and not fresh(world_id):
        model.reread(world_id)   # 0.4.9: the offer goes by the newest list from the next answer on
    # Mods part D hook: Smart Mod Sync knows when only the host's restart helps; say so before ARK can't join.
    from .mods_ready import ask_to_join, restart_first
    if not restart_first(ctx, world_id, name, parent):
        return False
    mods = model.world(world_id) if model is not None else None
    if mods is None or not mods.needed:
        return True
    if mods.job is not None:
        return ask_to_join(
            parent, "The mods are still downloading",
            f"{mods.status()}. If you join now, ARK downloads the rest itself, which can take a long time or fail. "
            "You can join as soon as the download finishes.", "Wait", "downloading", len(mods.needed)) == "join"
    size = size_text(mods.size)
    what = count_text(len(mods.needed)) + (f" ({size})" if size else "")
    answer = ask_to_join(
        parent, f"{name} needs {what} you don’t have yet",
        "If you join now, ARK downloads them when you connect, which can take a long time or fail. Connect can "
        "download them first. Then press Join again.", "Download first", "missing", len(mods.needed))
    if answer == "first":
        model.download(world_id)
    return answer == "join"


def _titles(states):
    return [item.title or f"Mod {item.id}" for item in states]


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
        from .mods_ready import LeftoverRow, StoreRow
        self.store = StoreRow(ctx)
        self.leftover = LeftoverRow(ctx)
        self.rows = [self.summary, self.store, self.leftover, self.list]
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
            self.leftover.load()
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
            row = SettingRow(title or f"Mod {number}", " · ".join(parts))
            row.setAccessibleName(f"Mod {title or number}")
            self.list_layout.addWidget(row)


MOD_STATES = {"ready": "Installed and up to date", "update": "Update available", "missing": "Needs download"}


NOT_IN_STEAM = "Not in your Steam yet"
# A mod the player's Steam has, by what it still waits for (client_mods.ModState.why).
STEAM_WORDS = {"install": "In Steam, ARK still has to install it", "download": "Steam still has to download it",
               "repair": "ARK’s copy is damaged"}


def mod_state_text(item, mods, steam=False):
    """One mod's state on this PC, in the words the Mods section shows."""
    from ..client_mods import BUILT_IN
    if item.id in BUILT_IN:
        return "Comes with ARK"
    job = mods.job
    if job is not None and item.id in job.numbers:
        if job.numbers.index(item.id) >= job.index:
            words = job.row_words(item.id, item.size)
            return {"Checking": "Checking…", "Waiting": "Waiting to download", "Downloading": "Downloading…"}.get(
                words, words)
    if mods.error and item.state != "ready":
        return f"Failed (code M20) – {mods.error}"
    if steam and item.state != "ready":
        return STEAM_WORDS.get(item.why, STEAM_WORDS["install"]) if item.source == BY_STEAM else NOT_IN_STEAM
    return MOD_STATES.get(item.state, item.state)


class ModsPanel(QWidget):
    """A world's Mods section (0.4.9): every mod in sharever.app's current list with its state on this PC,
    its size and when it was checked; Check mods now; Download again. Only the world's own mods, in its load order:
    others on this PC, listed under them, were taken for mods of the world (24 Dec). Settings shows those.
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
        self.check.setToolTip("Reads the world’s mods from Sharever again and looks at the Mods folder on "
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
        self.rows = {}      # mod id -> (name, state label, size label, Download again)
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

    @staticmethod
    def mod_words(number, title):
        """"Primal Fear · 839162288": the name the world's own list has while Steam's details aren't here."""
        from ..workshop_search import shown_title
        return f"{title or shown_title(number) or 'Workshop item'} · {number}"

    def _row(self, number, title):
        line = QHBoxLayout()
        line.setSpacing(10)
        name = OneLine(self.mod_words(number, title))   # cut with …, whole in its tooltip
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
        self.rows[number] = (name, state, size, again)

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

    def why_no_states(self, model):
        """What is true while no mod here has a state: the list isn't read, it is empty, ARK isn't on this PC, or
        nobody has looked yet."""
        listed = model.lists.get(self.world_id)
        if listed is None:
            return "Mods: reading the list from Sharever…"
        count = len(listed[0])
        if not count:
            return "This world uses no mods"
        no_ark = getattr(model, "looked", False) and getattr(model, "game", None) is None
        return f"{count} mod{'' if count == 1 else 's'} · " + (
            "ARK wasn’t found on this PC" if no_ark else "not checked yet")

    def refresh(self):
        model = self.model()
        mods = self.mods()
        set_shown(self, model is not None and bool(self.world_id))
        if model is None or not self.world_id:
            return
        states = tuple(mods.states) if mods is not None else ()
        steam = through_steam(model) and not self.for_server()
        place = "for the server" if through_steam(model) and not steam else "on this PC"
        ids = (steam,) + tuple(item.id for item in states)
        if ids != self.shown_ids:   # the list itself changed: rows added or removed once, not per tick
            self._clear()
            for item in states:
                self._row(item.id, item.title)
            self.shown_ids = ids
        ready = sum(1 for item in states if item.state == "ready")
        if mods is None:
            self.header.setText(self.why_no_states(model))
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
        elif when and (mods is not None or not model.lists.get(self.world_id, ((),))[0]):
            import time as _time
            summary += " · checked " + _time.strftime("%H:%M", _time.localtime(when))
        if summary != self.summary:
            self.summary = summary
            self.summary_changed.emit(summary)
        for item in states:
            name, state, size, again = self.rows[item.id]
            name.setText(self.mod_words(item.id, item.title))
            if steam and item.source is None and item.id in model.steam.have:
                item = replace(item, source=BY_STEAM)   # it arrived in Steam a moment ago
            words = mod_state_text(item, mods, steam)
            state.setText(words)
            size.setText(size_text(item.size) or "—")
            busy = mods.job is not None and item.id in mods.job.numbers
            again.setVisible(not busy and words.startswith(("Failed", "Needs download", "Update available", NOT_IN_STEAM)))
