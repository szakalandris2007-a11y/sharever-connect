"""View models: one place that listens to the runtime and tells every screen what changed.

The runtime objects (DeviceSession, PreparationJobs, HostingJobs) stay untouched. These adapters
fan their single callbacks out to Qt signals and turn raw evidence into words and tones.
"""

import logging
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import shiboken6
from PySide6.QtCore import QObject, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFileDialog

from ..ark_hosting import Phase
from ..ark_join import JoinTarget
from ..ark_worlds import CHECK_TITLE, MAPS, server_build
from ..background import NewestRead, read_later
from ..components import (Dialog, OneLine, Toggle, button, confirm, dialog, label, plain_tip, repolish, row,
                          set_shown)
from ..device_session import ConnectionState
from ..estimates import StartupHistory, TransferRate, duration_text, first_start, hardware, span_text
from ..game_discovery import drive_there, drives_now, managed_marker_matches
from ..preparation_io import PrepareCancelled, PrepareError, check_cancel, trouble
from ..quick_look import QuickLook
from ..server_preparation import (CHECK_FREE, GIB, MIN_FREE, RECEIPT, Progress, has_partial_download, installed_here,
                                  lock_policy, need_text, seed_source, windows_supported)
from ..storage_move import (CLEAN, DELETE, MOVE, ROOM, anything_here, clean_up, delete_server_files, move_storage,
                            server_size)
from ..uninstall import tree_size
from .moments import CHECKING_HERE
from .room_bar import FromTo, RoomBar

log = logging.getLogger("sharever_connect.preparation")

STEPS = ("Preparing", "Starting", "Hosting", "Saving", "Stopping")


def map_name(key):
    return MAPS[key][0] if key in MAPS else (key or "Unknown map")


def map_tag(key):
    words = [part for part in map_name(key).replace(":", " ").split() if part[:1].isalnum()]
    if not words:
        return "AR"
    return (words[0][:2] if len(words) == 1 else words[0][0] + words[1][0]).upper()


def ago(timestamp, now=None):
    if timestamp is None:
        return "Not yet"
    seconds = max(0, int((now or time.time()) - timestamp))
    if seconds < 45:
        return "Just now"
    if seconds < 3600:
        minutes = max(1, round(seconds / 60))
        return f"{minutes} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    days = seconds // 86400
    return "Yesterday" if days == 1 else f"{days} days ago"


JOIN_TIP = ("Opens ARK. The first join can take a few minutes.")
FIRST_JOIN_NOTE = ("The first join can take several minutes while ARK loads. It hasn’t frozen.")


def start_eta_text(evidence, now=None):
    """"Usually ready in 1–2 min · 0:45 elapsed" while a server starts; "" without evidence."""
    started = getattr(evidence, "started_at", None)
    elapsed = f"{duration_text((now or time.time()) - started)} elapsed" if started else ""
    expected = getattr(evidence, "expected_start", None)
    if expected is None:
        return elapsed
    span = span_text(expected.low, expected.high) + (" on this PC" if expected.measured else "")
    return f"Usually ready in {span}" + (f" · {elapsed}" if elapsed else "")


def join_elapsed_text(hosting, now=None):
    started = getattr(hosting, "join_started", None)
    if started is None:
        return ""
    return f"{duration_text((now or time.monotonic()) - started)} since you pressed Join world"


_hardware = None


def first_start_text(hosting, root):
    """"A world usually starts in 2–4 min on this PC. …" until this PC has timed a start of its own."""
    global _hardware
    try:
        startup = getattr(getattr(hosting, "engine", None), "startup", None)
        if isinstance(startup, StartupHistory) and startup.expected(Path(root).absolute(), (1, 1)).measured:
            return ""
        if _hardware is None:
            _hardware = hardware()
        if not any(_hardware):
            return ""
        estimate = first_start(*_hardware)
    except Exception:
        return ""
    return (f"Usually {span_text(estimate.low, estimate.high)} on this PC. The first start takes longer while its "
            "mods download.")


def size_text(value):
    if value is None:
        return "Unknown"
    if value >= 1000 * GIB:
        return f"{value / 1024 / GIB:.1f} TB"
    if value >= GIB:
        return f"{value / GIB:.{0 if value >= 100 * GIB else 1}f} GB"
    return f"{value / 1024**2:.0f} MB"


LOST_GRACE = 60   # seconds a dropped link to Sharever may take to come back before Connect shows "Reconnecting"


class DeviceModel(QObject):
    """Fans DeviceSession.on_change out to any number of views.

    A link that drops for a moment (Connect checking it at start, a slow reply while a world starts) and
    comes back within LOST_GRACE seconds isn't shown as a problem."""

    changed = Signal(object)

    def __init__(self, session, record=lambda state: None, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self.session = session
        self.record = record
        self.previous = None
        self.clock = clock
        self.lost_at = None          # clock time the link dropped, None while it isn't lost
        self.was_connected = False   # the link worked at least once since Connect started
        session.on_change = self._update
        QTimer.singleShot(0, self, lambda: self._update(session.connection))

    @property
    def connection(self):
        return self.session.connection

    @property
    def device_name(self):
        return getattr(self.session, "device_name", "") or "This PC"

    @property
    def account_name(self):
        """The linked account's public display name (untrusted plain text), or None."""
        name = getattr(self.session, "account_display_name", None)
        return name[:40] if isinstance(name, str) and name else None

    def _update(self, connection):
        state = connection.state
        if state is ConnectionState.LOST:
            if self.lost_at is None:
                self.lost_at = self.clock()
                QTimer.singleShot(LOST_GRACE * 1000 + 250, self, lambda: self.changed.emit(self.session.connection))
        else:
            self.lost_at = None
        if state is ConnectionState.CONNECTED:
            self.was_connected = True
        if state is not self.previous:
            first = self.previous is None
            self.previous = state
            if not (first and state is ConnectionState.LOST):   # "checking the link" at start isn't a loss
                self.record(state)
        self.changed.emit(connection)

    def settling(self):
        """True while a lost link is still inside its grace period."""
        return (self.connection.state is ConnectionState.LOST and self.lost_at is not None
                and self.clock() - self.lost_at < LOST_GRACE)

    def summary(self):
        """(headline, detail, tone) for status tiles."""
        state = self.connection.state
        if self.settling():
            if not self.was_connected:
                return "Connecting…", "Checking the connection to Sharever", "neutral"
            state = ConnectionState.CONNECTED   # a short drop: keep showing the link as it was
        if state is ConnectionState.CONNECTED:
            name = self.account_name
            return ("Connected", f"Signed in as {name} · {self.device_name}" if name
                    else f"This PC is signed in as {self.device_name}", "success")
        if state is ConnectionState.WAITING:
            return "Waiting for approval", "Approve the code on sharever.app", "warning"
        if state is ConnectionState.LOST:
            return "Reconnecting", "Checking the connection to Sharever", "warning"
        if state is ConnectionState.RECONNECT:
            return "Sign in again", "This PC needs to sign in again", "error"
        return "Not signed in", "Sign in to your Sharever account", "neutral"


SPACE_FRESH_S = 15   # how old a shown free-space reading may get before it is read again (off the UI thread)
TIDY_AGAIN_MS = 60_000   # what a move left behind is deleted while no world runs: asked again this much later
DRIVES_EVERY_MS = 3000       # how often Windows' list of drives is read
DRIVE_SETTLES_MS = 5000      # ARK is looked for once more this long after a drive came
LOOK_AGAIN_S = 30            # without ARK found, a return to the window looks again at most this often
PROGRESS_EVERY_MS = 250   # how often the pages hear of server-file progress at most


SERVERS_FOLDER = "Sharever Connect Servers"
# Why this PC can't host while its server folder's drive is missing or slow (PreparationModel.drive_state)
DRIVE_WORDS = {"away": "The drive with your ARK server folder isn’t connected. Plug it in first.",
               "waiting": "The drive with your ARK server folder hasn’t answered yet. Try again in a moment."}
USE_HOME = "Use the folder with this save"


def servers_folder(selected, default=None):
    """Connect's own folder inside the one the player chose, or that one when it is Connect's already: by its name,
    by Connect's mark in it, or as the ``default`` folder (its name is another one)."""
    selected = Path(selected)
    ours = (selected.name.casefold() == SERVERS_FOLDER.casefold() or selected == default
            or managed_marker_matches(selected))
    return selected if ours else selected / SERVERS_FOLDER


def drive_name(folder):
    return folder.anchor.rstrip("\\/") or str(folder)


def free_at(folder):
    """Free bytes on the drive ``folder`` is or would be on, or None when that can't be read."""
    for candidate in (folder, *folder.parents):
        try:
            if candidate.is_dir():
                return shutil.disk_usage(candidate).free
        except OSError:
            return None
    return None


def drive_away(folder):
    """True when the drive of ``folder`` isn't connected to this PC now."""
    try:
        if not drive_there(folder):
            return True
        return not Path(folder.anchor).is_dir()
    except OSError:
        return True


def look_at(folder):
    """(free bytes or None, what is there): "ready" (verified server files), "part" (server files a download didn't
    finish, or another version's), "away" (its drive isn't connected) or "" (nothing yet). On a worker."""
    if drive_away(folder):
        return None, "away"
    try:
        there = "ready" if (folder / RECEIPT).is_file() else "part" if (folder / "server").is_dir() else ""
    except OSError:
        there = ""
    return free_at(folder), there


class DownloadQuestion(Dialog):
    """"Download ARK server files?": what it needs, where it goes and whether it fits there. Change… picks another
    drive or folder; the folder, its free space, what is needed and whether it fits then change together here.
    Nothing is kept until Download: Cancel leaves the folder as it was. ``saves_in``: the folder that holds the saves
    of the world this is for; the world can't start from another one, so no other is taken. While the folder is another
    one, one button uses the right one (go_home)."""

    def __init__(self, parent, model, free, saves_in=None):
        self.model, self.saves_in = model, saves_in
        self.folder, self.free = model.jobs.root, free
        self.there = "away" if free is None and drive_away(self.folder) else ""
        self.needed = model.needed_bytes()
        elsewhere, away = self.elsewhere(), saves_in is not None and self.there == "away"
        self.about_save = elsewhere or away   # it opens about the save's folder, not about a download
        self.here = model.installed and not elsewhere   # in this folder, only their last check didn't finish
        super().__init__(
            parent, "This world’s save is in another folder" if elsewhere else
            "This world’s drive isn’t connected" if away else
            "Check the ARK server files?" if self.here else "Download ARK server files?",
            "This world can only start from the server folder its save is in. Use that folder, and it becomes your "
            "Server storage. Nothing is moved or deleted." if elsewhere else
            "Connect can only start this world from the server folder its save is in." if away else
            "The last check of the ARK server files didn’t finish. Steam downloads only what is missing." if self.here else
            "It usually takes 10–15 minutes.",
            confirm="Check files" if self.here else "Download", header_icon="Download",
            why="" if elsewhere or away or self.here else
            f"The ARK server comes from Steam. It needs {need_text(self.needed)}.")
        self.reads = NewestRead(self, "server folder")
        self.where = OneLine("", "small")
        self.change = button("Change…", self.choose, "secondary", "Folder")
        self.change.setAccessibleName("Change the folder")
        self.change.setProperty("scale", "small")
        self.change.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.change.setAutoDefault(False)
        # Another folder would mean all of it again, and a world with a save can't use another one at all
        self.change.setVisible(not self.here and saves_in is None)
        self.body.addLayout(row(self.where, self.change, stretch_at=0))
        self.space_bar = RoomBar()
        self.body.addWidget(self.space_bar)
        self.space = label("", "small", wrap=True)
        self.body.addWidget(self.space)
        self.home = button(USE_HOME, self.go_home, "primary", "Folder")   # without words it would be an icon's size
        self.home.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.home.setAutoDefault(False)
        self.body.addWidget(self.home, 0, Qt.AlignmentFlag.AlignLeft)
        self.show_folder()

    def elsewhere(self):
        """True while the folder isn't the one this world's saves are in."""
        return self.saves_in is not None and self.folder != self.saves_in

    def go_home(self):
        """The button: the folder this world's saves are in. With its server files there the start just goes on."""
        self.take(self.saves_in or self.folder, home=True)

    def fits(self):
        """True when the files are there already, there is room, or the room couldn't be read (the download itself
        checks again). Never for a folder without this world's saves, or one whose drive isn't connected."""
        if self.elsewhere() or self.there == "away":
            return False
        return self.there == "ready" or self.free is None or self.free >= self.needed

    def show_folder(self, looking=False):
        drive = drive_name(self.folder)
        self.where.setText(f"{'Server storage now' if self.elsewhere() else 'Folder'}: {self.folder}")
        fits = not looking and self.fits()
        away = self.there == "away" and not looking and not self.elsewhere()
        if looking:
            words = f"Checking the free space on {drive}…"
        elif self.elsewhere():
            words = f"This world’s saves are in {self.saves_in}."
        elif away and self.saves_in is not None:
            words = (f"This world’s save is on {drive}, which isn’t connected. Connect it, then press Look again. "
                     "Without it, only another PC that has the save can start the world.")
        elif away:
            words = (f"{drive} isn’t connected. Connect it and press Look again, or press Change… to pick another "
                     "drive.")
        elif self.there == "ready":
            words = "The server files are in this folder already. Nothing has to be downloaded."
        elif self.free is None:
            words = f"The free space on {drive} couldn’t be checked."
        elif fits:
            words = f"{drive} has {size_text(self.free)} free. That is enough."
            if self.about_save:   # the window's own words didn't say it: this folder has no (whole) server files
                words = f"The ARK server files have to be downloaded there. They need {size_text(self.needed)}. " + words
        else:
            words = (f"{drive} has {size_text(self.free)} free and {size_text(self.needed)} is needed. " +
                     ("Free up space there first." if self.here or self.saves_in is not None else
                      "Press Change… to pick another drive, or free up space there."))
        self.space.setText(words)
        drawn = not (looking or away or self.elsewhere() or self.free is None or self.there == "ready")
        set_shown(self.detail, self.here or self.about_save or self.there != "ready")   # nothing to wait for
        self.space_bar.say(self.needed if drawn else None, self.free, drive)
        set_shown(self.space, not (drawn and fits and not self.about_save))   # the bar says that it fits
        self.space.setProperty("role", "small" if looking or fits or self.elsewhere() else "field-error")
        self.space.style().unpolish(self.space)
        self.space.style().polish(self.space)
        self.confirm_button.setText("Use this folder" if self.there == "ready" and not looking else
                                    "Check files" if self.here else "Download")
        self.confirm_button.setEnabled(fits)
        self.home.setText("Look again" if away else USE_HOME)
        set_shown(self.home, away or self.elsewhere() and not looking)   # one red button at a time
        set_shown(self.confirm_button, not (away or self.elsewhere() and not looking))
        if self.isVisible():
            self.fit()

    def choose(self):
        folder = self.model.pick_folder(
            self, "Choose where the server files go",
            f"The ARK server needs {need_text(self.needed)}.", self.needed)
        if folder is not None:
            self.take(folder)

    def take(self, folder, home=False):
        """Another folder: its free space and what is there are read off the UI thread, and show when they are in.
        ``home``: the player asked to start from it, so with its server files there nothing is left to ask."""
        self.folder, self.free, self.there = folder, None, ""
        self.show_folder(looking=True)

        def found(answer):
            self.free, self.there, self.needed = answer
            self.show_folder()
            if home and self.saves_in is not None and self.there == "ready":
                self.accept()

        self.reads.ask(lambda: (*look_at(folder), self.model.needed_bytes(folder)), found, read_later)


class MoveQuestion(Dialog):
    """"Move everything to D:?": how much it is and whether it fits (both read off the UI thread), what happens to the
    old copy, and a quiet way to switch without a move."""

    SWITCH = 2

    def __init__(self, parent, model, folder, stays):
        old = model.jobs.root
        super().__init__(parent, f"Move everything to {drive_name(folder)}?",
                         "No world can run on this PC until that’s done.", confirm="Move", header_icon="Folder",
                         why=f"The ARK server files and your worlds go to {folder}. The old copy on {drive_name(old)} "
                             "is deleted once the new one is checked.")
        self.folder = folder
        self.body.addWidget(FromTo(drive_name(old), drive_name(folder)))
        self.space_bar = RoomBar()
        self.body.addWidget(self.space_bar)
        self.space = label("Checking how much it is…", "small", wrap=True)
        self.body.addWidget(self.space)
        self.confirm_button.setEnabled(False)   # until it is known to fit
        only = button("Switch without moving", lambda: self.done(self.SWITCH), "link")
        only.setToolTip(plain_tip(stays))
        only.setAutoDefault(False)
        self.body.addWidget(only, 0, Qt.AlignmentFlag.AlignLeft)
        read_later(self, "server folder size", lambda: (tree_size(old), free_at(folder)), self.measured)

    def measured(self, answer):
        size, free = answer
        drive, fits = drive_name(self.folder), free is not None and free >= size + ROOM
        self.space.setText(f"The free space on {drive} couldn’t be checked. Choose another drive." if free is None else
                           f"{size_text(size)} to move. {drive} has {size_text(free)} free." if fits else
                           f"{drive} has {size_text(free)} free and {size_text(size + ROOM)} is needed.")
        self.space_bar.say(None if free is None else size + (0 if fits else ROOM), free, drive)
        set_shown(self.space, not fits)   # the bar says that it fits
        self.space.setProperty("role", "small" if fits else "field-error")
        repolish(self.space)
        self.confirm_button.setEnabled(fits)
        if self.isVisible():
            self.fit()


class DeleteQuestion(Dialog):
    """"Delete the ARK server files?": what it frees, read off the UI thread, and what stays."""

    def __init__(self, parent, root):
        super().__init__(parent, "Delete the ARK server files?",
                         "Your worlds, saves and settings stay. To host here again, download the server again.", confirm="Delete", destructive=True)
        self.space = label("Checking how much it frees…", "small", wrap=True)
        self.body.addWidget(self.space)
        read_later(self, "server files size", lambda: server_size(root),
                   lambda size: self.space.setText(f"Frees {size_text(size)} on {drive_name(root)}."))


class PreparationModel(QObject):
    """Owns discovery and server-file preparation state for the views."""

    changed = Signal()

    def __init__(self, jobs, parent=None):
        super().__init__(parent)
        self.jobs = jobs
        self.progress = None
        self.rate = TransferRate()
        self.transfer = None  # (bytes per second, seconds left) once the download speed is known
        self.result = ""
        self.failed = False
        self.checking = False   # the job under way, or the last one, is Check server files
        self.work = ""   # "move" or "delete" while (or after) that is what is done with the server files
        self.scanning = False
        self._start_when_found = False   # a download waits for the scan of its new folder
        self._choose_next = None   # Change… was pressed during a download: asks for the folder once that has stopped
        jobs.discovered.connect(self._found, Qt.ConnectionType.QueuedConnection)
        jobs.updated.connect(self._update, Qt.ConnectionType.QueuedConnection)
        jobs.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        jobs.stored.connect(self._stored, Qt.ConnectionType.QueuedConnection)
        jobs.availability_changed.connect(self._availability)
        self._available = None
        # A drive that comes or goes (the ARK on an external SSD) is noticed by itself: Windows' list of drives is
        # asked every few seconds while the window can be seen (on_screen), which wakes none of them, and ARK is looked
        # for again when it changed.
        self._drives = drives_now()
        self._looked_at = 0.0
        self._drive_timer = QTimer(self)
        self._drive_timer.setInterval(DRIVES_EVERY_MS)
        self._drive_timer.timeout.connect(self.watch_drives)
        app = QGuiApplication.instance()
        if app is not None and hasattr(app, "applicationStateChanged"):
            app.applicationStateChanged.connect(self._came_to_front)
        QTimer.singleShot(0, self, self.scan)

    # Drives ----------------------------------------------------------------------------------
    @property
    def looks(self):
        """The looks at the server folder: none of them holds the window (quick_look)."""
        looks = self.__dict__.get("_looks")
        if looks is None:
            looks = self._looks = QuickLook()
            looks.late.connect(self._late)
        return looks

    def _late(self, key):
        """A slow drive answered: what the pages show is asked again."""
        self._ready_seen = None
        if key[0] == "free" and key[1] == self.jobs.root:
            self._space = (key[1], time.monotonic(), self.looks.known.get(key))
        self.changed.emit()

    def _look(self, what, work, default=None):
        return self.looks.ask((what, self.jobs.root), work, default)

    @property
    def drive_state(self):
        """The server folder's drive: "away" (not connected), "waiting" (it hasn't answered once yet) or ""."""
        root = self.jobs.root
        if self._look("away", lambda: drive_away(root), False):
            return "away"
        return "waiting" if self.looks.waiting(("ready", root)) and ("ready", root) not in self.looks.known else ""

    def client_away(self):
        """The drive ARK is on ("E:") when ARK is only missing because that isn't connected, else ""."""
        inventory = self.jobs.inventory
        away = getattr(inventory, "away", ()) if inventory is not None else ()
        return drive_name(away[0]) if away and not self.client_found() else ""

    def on_screen(self, shown):
        """The window came or went. In the tray no timer runs for this; coming back looks at once, so a drive that
        came or went meanwhile is known then."""
        if not shown:
            self._drive_timer.stop()
        elif drives_now():
            self._drive_timer.start()
            QTimer.singleShot(0, self, self.watch_drives)

    def watch_drives(self):
        now = drives_now()
        if now == self._drives or self.jobs.busy:
            return   # looked at again once the download is over
        self._drives = now
        log.info("A drive was connected or removed: looking for ARK again (code P31)")
        self.looks.rest.clear()
        self.look_again()
        self.changed.emit()
        # Windows lists a drive a moment before its files can be read.
        QTimer.singleShot(DRIVE_SETTLES_MS, self, lambda: self.client_found() is False and self.look_again())

    def _came_to_front(self, state):
        """Back in Connect without ARK found: it may have been installed meanwhile."""
        if (state == Qt.ApplicationState.ApplicationActive and self.client_found() is False
                and time.monotonic() - self._looked_at > LOOK_AGAIN_S):
            self.look_again()

    def look_again(self):
        """Look for ARK again without saying "Checking…" meanwhile."""
        if self.jobs.busy or self.scanning:
            return
        self._looked_at = time.monotonic()
        self.jobs.refresh(quiet=True)

    def _availability(self):
        """``changed`` only when what the pages show of it moved: every hosting change asks (__main__), and each
        ask refreshed Worlds, Hosting, Home, Settings and Games a second time (20 Dec: 40-90 ms each pass)."""
        try:
            now = (id(self.jobs.inventory), self.jobs.busy, self.can_prepare, self.ready)
        except Exception:   # noqa: BLE001 - when unsure, tell the pages
            now = object()
        if now != self._available:
            self._available = now
            self.changed.emit()

    # State -----------------------------------------------------------------------------------
    @property
    def busy(self):
        return self.jobs.busy

    @property
    def ready(self):
        """The server files' receipt is there. Read from disk once per event-loop pass: one hosting change asks
        about eight times (every page that shows it), and on a slow disk each look cost over 1 ms on the UI thread
        (22 Dec frame watchdog). A job that ends (busy turns off) is when the receipt appears: that looks again too."""
        key = (self.jobs.root, self.jobs.busy)
        root = key[0]
        cached = getattr(self, "_ready_seen", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        value = self._look("ready", lambda: (root / RECEIPT).is_file(), False)
        self._ready_seen = (key, value)
        QTimer.singleShot(0, self, self._forget_ready)   # the next pass looks again
        return value

    def _forget_ready(self):
        self._ready_seen = None

    @property
    def inventory(self):
        return self.jobs.inventory

    @property
    def can_prepare(self):
        return (self.jobs.inventory is not None and not self.jobs.busy and self.jobs.can_prepare()
                and windows_supported())

    def client_found(self):
        inventory = self.jobs.inventory
        if inventory is None:
            return None
        return any(item.kind == "client" for item in inventory.installations)

    def inventory_text(self):
        inventory = self.jobs.inventory
        if self.scanning and inventory is None:
            return "Checking Steam and your game folders…"
        if inventory is None:
            return "Connect couldn’t scan your game folders. Try again or choose a folder."
        if self.client_away():
            return f"ARK is on {self.client_away()}, which isn’t connected. Plug it in and Connect finds it by itself."
        if not inventory.installations:
            return "No ARK installation found. Choose a folder if ARK is installed elsewhere."
        names = sorted({"Sharever-managed ARK SE server" if item.kind == "Sharever-managed server" else item.name
                        for item in inventory.installations})
        text = "Found " + ", ".join(names) + "."
        managed = next((item for item in inventory.installations if item.kind == "Sharever-managed server"), None)
        seed = seed_source(inventory)
        if managed is not None:
            text += f" Server files on {managed.root.parent}" + (" (verified)." if self.ready else ".")
        elif seed is not None:
            text += (f" ARK server files found on {seed}: Connect copies them instead of downloading.")
        return text

    def free_bytes(self):
        root = self.jobs.root
        return self._look("free", lambda: free_at(root))

    def free_bytes_shown(self, clock=time.monotonic):
        """Free space for what the screens show (Hosting's meter, Diagnostics, Settings): the last reading at
        once, read again on a worker thread when older than SPACE_FRESH_S (redesign phase 3: a sleeping or
        network drive kept the UI thread waiting). Decisions (Download, a new folder) still use free_bytes()."""
        root, now = self.jobs.root, clock()
        cached = getattr(self, "_space", None)
        if cached is None or cached[0] != root:
            value = self.free_bytes()   # the first reading for this folder: needed now, once
            self._space = (root, now, value)
            return value
        if now - cached[1] > SPACE_FRESH_S and not getattr(self, "_space_reading", False):
            self._space_reading = True

            def read():
                try:
                    value = self.free_bytes()
                except Exception:   # noqa: BLE001 - shown as "unknown", never a crash on a worker thread
                    value = None
                self._space = (root, clock(), value)
                self._space_reading = False

            threading.Thread(target=read, name="free-space", daemon=True).start()
        return cached[2]

    def storage_text(self):
        free = self.free_bytes_shown()
        if free is None:
            return str(self.jobs.root)
        amount = f"{size_text(free)} free".replace(" ", "\u00a0")   # the number and its words stay on one line
        return f"{self.jobs.root} · {amount}"

    # Runtime callbacks -----------------------------------------------------------------------
    def _found(self, request, inventory):
        if request != self.jobs.generation:
            return
        if inventory is None and self.jobs.inventory is not None:
            return   # a look on the side failed: what is known stays
        self.jobs.inventory = inventory
        self.scanning = False
        start, self._start_when_found = self._start_when_found, False
        if start and self.can_prepare:
            return self.start_download()   # the folder chosen in the download window is looked at now
        if start:
            self.failed, self.result = True, "The new folder couldn’t be checked. Press Download to try again."
        self.changed.emit()

    def _update(self, current):
        if not self.jobs.cancel.is_set():
            self.progress = current
            self.transfer = self.rate.update(current.done, current.total)
        # Progress arrives once a copied file (thousands while the server files are copied): the pages it
        # refreshes hear it at most four times a second, and always hear the newest (20 Dec).
        timer = getattr(self, "_progress_timer", None)
        if timer is None:
            timer = self._progress_timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(PROGRESS_EVERY_MS)
            timer.timeout.connect(self._progress_due)
        if not timer.isActive():
            timer.start()

    def transfer_text(self):
        """"12.4 MB/s · about 9 min left", or "" until there is enough evidence."""
        if self.transfer is None:
            return ""
        rate, left = self.transfer
        return f"{rate / 1024**2:.1f} MB/s · about {span_text(left * 0.9, left * 1.15)} left"

    def left_text(self):
        """"about 4–5 min", or "" while the time left isn't measured (never a guessed time)."""
        if self.transfer is None:
            return ""
        _rate, left = self.transfer
        return f"about {span_text(left * 0.9, left * 1.15)}"

    def _progress_due(self):
        from ..frame_clock import when_idle
        when_idle(("preparation progress", id(self)), self.changed.emit)   # after any motion on screen

    def _finished(self, prepared, error):
        timer = getattr(self, "_progress_timer", None)
        if timer is not None:
            timer.stop()   # the result's own change below replaces the progress still waiting
        self.jobs.busy = False
        self.looks.rest.clear()   # the folder has changed: looked at anew
        self.progress = None
        self.transfer = None
        self.failed = not prepared
        self.result = (self._check_result(prepared, error) if self.checking else
                       "Server files verified." if prepared else error)
        self.jobs.availability_changed.emit()
        if prepared:
            self.scan()
        self.changed.emit()
        choose, self._choose_next = self._choose_next, None
        if choose is not None and not self.jobs.closed:
            QTimer.singleShot(0, self, choose)

    def doing(self):
        """What is done with the server files now, to put into words: "Moving", "Deleting", "Checking", "Downloading"."""
        return {"move": "Moving", "delete": "Deleting"}.get(self.work) or ("Checking" if self.checking else "Downloading")

    def _check_result(self, prepared, error):
        if prepared:
            build = getattr(getattr(prepared, "build", None), "build", None)
            return ("The server files are complete and up to date." if build == self._build_before else
                    "The server files are updated to the newest version from Steam.")
        words = "The check was cancelled." if self.jobs.cancel.is_set() else error
        return words + (" The server files here stay as they were." if self.ready else
                        f" Worlds can’t start on this PC until the check has finished: press {CHECK_TITLE} again.")

    # Check server files ----------------------------------------------------------------------
    @property
    def installed(self):
        """A whole ARK server is in the folder, checked or not (a file lookup or two: ask only when not ready)."""
        root = self.jobs.root
        return self._look("installed", lambda: installed_here(root), False)

    def check_blocked(self, hosting=None, looked=True):
        """Why the server files can't be checked right now, or "". Never while a world uses them, or a step on them.
        ``looked``: it needs to know the games on this PC (deleting doesn't)."""
        if not windows_supported():
            return "Hosting needs Windows 10 or 11, 64-bit."
        if self.jobs.busy:
            return "Connect is working on the server files right now."
        if hosting is not None:
            active = hosting.active()
            if active is None:
                return CHECKING_HERE
            if active:
                phase = getattr(getattr(hosting, "evidence", None), "phase", None)
                return {Phase.STARTING: "A world is starting on this PC. Wait until it’s up, then save and stop it first.",
                        Phase.SAVING: "The world on this PC is saving. Save and stop it first.",
                        Phase.STOPPING: "The world on this PC is stopping. Try again once it has stopped.",
                        }.get(phase, "A world is running on this PC. Save and stop it first.")
        if (hosting is not None and hosting.busy) or not self.jobs.can_prepare():
            return "Connect is busy with a world on this PC. Try again once it’s done."
        if looked and self.jobs.inventory is None:
            return ("Connect is still looking at this PC’s game folders. Try again in a moment." if self.scanning else
                    "Connect couldn’t look at this PC’s game folders. Press Scan again below first.")
        return ""

    def check_files(self, hosting=None):
        """Have Steam check the server files here and fetch what is missing, changed or new. Worlds, saves and
        settings are never touched. False when it can't run now (check_blocked says why)."""
        if self.check_blocked(hosting):
            return False
        self.start_download(check=True)
        return True

    # Actions ---------------------------------------------------------------------------------
    def scan(self):
        if self.jobs.busy:
            return
        self.scanning = True
        self.jobs.refresh()
        self.changed.emit()

    def save_settings(self, parent):
        try:
            self.jobs.save_paths()
        except OSError:
            dialog(parent, "Couldn’t save your changes",
                   ("They work until Connect closes. To keep them, check that Connect can write to your Windows "
                    "user folder."), warning=True)

    def set_sharing(self, enabled, parent=None):
        self.jobs.allow_steam_family_sharing = bool(enabled)
        self.save_settings(parent)
        self.changed.emit()

    def choose_installation(self, parent):
        selected = QFileDialog.getExistingDirectory(parent, "Choose a Steam, SteamCMD or ARK folder")
        if selected:
            self.jobs.manual = ([Path(selected)] + [p for p in self.jobs.manual if p != Path(selected)])[:16]
            self.save_settings(parent)
            self.scan()

    def choose_storage(self, parent, hosting=None):
        """Settings: Server storage, Move… (or Change… with nothing to move). Another drive or folder for the server
        files. While Connect downloads or checks them it asks first, stops that, and the drives show as soon as it has
        stopped. What is in the folder used now moves along, unless the player only wants to switch."""
        if parent is not None and not shiboken6.isValid(parent):
            return
        old = self.jobs.root
        if self.jobs.busy:
            if self.work:
                return dialog(parent, f"Connect is {self.doing().lower()} the server files",
                              "You can pick another drive once that’s done.")
            work = "checking the ARK server files on" if self.checking else "downloading the ARK server files to"
            if not self.jobs.cancel.is_set() and not confirm(
                    parent, "Stop the check first?" if self.checking else "Stop the download first?",
                    f"Connect is {work} {drive_name(old)}. It has to stop before you can pick another drive.",
                    "Stop and pick a drive"):
                return
            if self.jobs.busy:   # it may have finished while the question was open
                self._choose_next = lambda: self.choose_storage(parent, hosting)
                return self.cancel()
        needed = self.needed_elsewhere()
        folder = self.pick_folder(parent, "Choose a drive for the ARK server files",
                                  f"The ARK server needs about {round(needed / GIB)} GB.", needed, leave=old)
        if folder is None or folder == old or self.jobs.busy:
            return
        # Server files of Connect's that are in the new folder already stay: two folders are never put together.
        if hosting is not None and self.to_move(hosting) and not managed_marker_matches(folder):
            question = MoveQuestion(parent, self, folder, self.stays_text(hosting))
            answer = question.exec()
            if answer == MoveQuestion.SWITCH:
                return self.switch_storage(folder, parent, hosting)
            if answer == Dialog.DialogCode.Accepted:
                self.move_storage(folder, parent, hosting)
            return
        unfinished = hosting is not None and not self.to_move(hosting) and has_partial_download(old / "server")
        self.switch_storage(folder, parent, hosting)
        if unfinished and confirm(parent, "Delete the unfinished download?",
                                  f"What was downloaded to {drive_name(old)} so far isn’t needed any more.", "Delete",
                                  destructive=True, cancel="Keep it"):
            self.delete_server_files(parent, hosting, old)

    def switch_storage(self, folder, parent, hosting=None):
        """Use ``folder`` from now on. What is in the one used until now stays there. Worlds whose own folder is in
        ``folder`` already (the server folder was moved by hand) are known there from now on."""
        self.jobs.root = folder
        log.info("Server files: the player chose %s (code P02)", drive_name(folder))
        self.save_settings(parent)
        follow = getattr(hosting, "follow_folder", None)
        if callable(follow):
            follow()
        self.scan()

    def to_move(self, hosting=None):
        """True with server files or a world in the folder used now."""
        root = self.jobs.root
        # Not known yet counts as yes: another folder is then chosen with the question about what is in this one.
        return self._look("anything", lambda: anything_here(root), True) or self.used_by_world(self.jobs.root, hosting)

    def used_by_world(self, folder, hosting=None):
        worlds = getattr(getattr(hosting, "engine", None), "worlds", None)
        return isinstance(worlds, dict) and any(Path(world.install) == folder for world in list(worlds.values()))

    def stays_text(self, hosting=None):
        """What switching without a move means for what is in the folder used now."""
        if self.used_by_world(self.jobs.root, hosting):
            return ("Nothing moves. Worlds on this PC stay in the folder you use now.")
        return "Nothing moves. The files in the folder you use now stay there."

    def move_storage(self, folder, parent, hosting):
        """Everything in the server folder goes to ``folder`` (storage_move.move_storage), as a step of hosting: nothing
        else is done with a world meanwhile."""
        old, engine, jobs = self.jobs.root, hosting.engine, self.jobs

        def switch(new):
            engine.relocate(old, new)
            jobs.root = new
            try:
                jobs.save_paths()
            except BaseException:
                jobs.root = old
                engine.relocate(new, old)
                raise

        def work(report):
            engine._need_idle()
            return move_storage(old, folder, switch=switch, used=lambda place: self.uses(place, hosting),
                                note=jobs.move_note, protected=jobs.protected(), cancel=jobs.cancel, report=report)

        return self._store("move", work, parent, hosting)

    def uses(self, folder, hosting):
        return folder == self.jobs.root or self.used_by_world(folder, hosting)

    def ask_delete(self, parent, hosting):
        """Settings: Server storage, Delete…. Only what Steam can bring again."""
        blocked = self.check_blocked(hosting, looked=False)
        if blocked:
            return dialog(parent, "Not right now", blocked)
        if DeleteQuestion(parent, self.jobs.root).exec() == Dialog.DialogCode.Accepted:
            self.delete_server_files(parent, hosting, self.jobs.root)

    def delete_server_files(self, parent, hosting, root):
        def work(report):
            hosting.engine._need_idle()
            delete_server_files(root, report)
            return ""

        return self._store("delete", work, parent, hosting)

    def _store(self, kind, work, parent, hosting):
        """Run ``work(report)`` as a step of hosting, with its progress and Cancel at Server storage."""
        blocked = self.check_blocked(hosting, looked=kind == "move")
        if blocked:
            dialog(parent, "Not right now", blocked)
            return False
        jobs = self.jobs
        self.result, self.failed, self.checking, self.work = "", False, False, kind
        self.progress = Progress(MOVE if kind == "move" else DELETE)
        jobs.cancel.clear()

        def run():
            try:
                with lock_policy(f"the {kind} of the server files", wait=True, cancel=lambda: check_cancel(jobs.cancel),
                                 report=lambda words: jobs.updated.emit(Progress(words))):
                    words = work(jobs.updated.emit)
            except PrepareCancelled:
                jobs.stored.emit(False, "The move was cancelled. Everything is where it was.")
            except PrepareError as error:
                jobs.stored.emit(False, str(error))
            except Exception as error:   # noqa: BLE001 - it always ends, or Connect would stay busy for good
                log.exception("The server folder couldn't be changed (code P25)")
                jobs.stored.emit(False, trouble(error, "Connect couldn’t finish that."))
            else:
                jobs.stored.emit(True, words)

        jobs.busy = True
        if not hosting.submit(run, action=True):
            jobs.busy = False
            self.progress, self.work = None, ""
            dialog(parent, "Not right now", "Connect is busy with a world on this PC. Try again once it’s done.")
            return False
        jobs.availability_changed.emit()
        self.changed.emit()
        return True

    def _stored(self, done, words):
        """The move or the deleting ended."""
        timer = getattr(self, "_progress_timer", None)
        if timer is not None:
            timer.stop()
        self.jobs.busy = False
        self.progress = self.transfer = None
        self._space = None   # the free space is another one now
        self.failed, self.result = not done, words
        self.jobs.availability_changed.emit()
        self.scan()
        self.changed.emit()

    @property
    def can_cancel(self):
        """False while what runs can only go on to its end: deleting."""
        return (self.busy and not self.jobs.cancel.is_set() and self.work != "delete"
                and not (self.work and self.progress is not None and self.progress.stage == CLEAN))

    def tidy(self, hosting):
        """After a start: what a move left behind (this PC lost power, or a file was in use) is deleted, unseen. Decided
        on hosting's worker, where the record of the worlds is read by then; a record that can't be read deletes nothing."""
        note = getattr(self.jobs, "move_note", None)
        if note is None or note.read() is None or self.jobs.closed:
            return

        def clean():
            if hosting.engine.storage_available and not self.jobs.busy:
                clean_up(note, lambda place: self.uses(place, hosting))

        if self.jobs.busy or hosting.active() is not False or not hosting.submit(clean):
            QTimer.singleShot(TIDY_AGAIN_MS, self, lambda: self.tidy(hosting))

    def open_storage(self, parent):
        """Settings: Server storage, Open folder."""
        root = self.jobs.root
        there = self._look("there", root.is_dir, False)
        if there and QDesktopServices.openUrl(QUrl.fromLocalFile(str(root))):
            return
        if there:
            dialog(parent, "Windows couldn’t open the folder", f"You can open it yourself: {root}")
        elif self.drive_state == "away":
            dialog(parent, f"{drive_name(root)} isn’t connected", "The server files are on that drive. Connect it, then "
                   "try again.")
        else:
            dialog(parent, "The folder isn’t there yet", "Connect makes it when it downloads the ARK server files.")

    def default_root(self):
        """The folder Connect uses until the player picks one."""
        return getattr(self.jobs, "default_root", None)

    def needed_bytes(self, root=None):
        """Free space the first preparation needs on the chosen drive (or in ``root``): less when server files on this
        PC are copied (only what Steam changed since is downloaded)."""
        if (installed_here(root) if root else self.installed):
            return CHECK_FREE   # only what is missing or changed comes down
        return self.needed_elsewhere()

    def needed_elsewhere(self):
        """Free space all of the server files need in a folder that has none yet."""
        from ..server_preparation import ROOM_GIB, SERVER_GIB
        return (SERVER_GIB + ROOM_GIB) * GIB if seed_source(self.jobs.inventory) is not None else MIN_FREE

    def drive_choices(self, needed=None, leave=None):
        """[(folder for the server files, free bytes, enough room)] for every local drive (0.4.9 laptop). ``leave``:
        the folder used now, when another drive is looked for: its drive isn't offered."""
        from ..game_discovery import local_drives
        needed = self.needed_bytes() if needed is None else needed
        choices = []
        for drive in local_drives():
            if leave is not None and Path(leave.anchor) == Path(drive):
                continue
            try:
                free = shutil.disk_usage(drive).free
            except OSError:
                continue
            folder, default = drive / SERVERS_FOLDER, self.default_root()
            if (default is not None and Path(default.anchor) == Path(drive) and managed_marker_matches(default)
                    and not managed_marker_matches(folder)):
                folder = default   # Connect's folder on this drive already, under its first name
            whole = leave is not None and installed_here(folder)   # server files from before are there: only what changed
            choices.append((folder, free, free >= (min(needed, CHECK_FREE) if whole else needed)))
        return choices

    def pick_folder(self, parent, title, detail, needed, leave=None):
        """Ask for the folder of the server files: every drive here with its free space (read off the UI thread:
        a sleeping drive takes seconds), or any folder. None when nothing was chosen. ``leave``: see drive_choices."""
        choice = Dialog(parent, title, detail, confirm="Choose folder…", header_icon="Folder")
        chosen = {}
        looking = label("Looking at this PC’s drives…", "small")
        choice.body.addWidget(looking)

        def arrived(drives):
            set_shown(looking, not drives)
            looking.setText("No drive could be read. Choose a folder instead." if leave is None else
                            "Connect found no other drive in this PC. You can still choose another folder.")
            # One red button: the drive with the most room. Without one that has room it stays "Choose folder…".
            best = max((space for _folder, space, enough in drives if enough), default=None)
            if best is not None:
                choice.confirm_button.setProperty("kind", "secondary")
                repolish(choice.confirm_button)
            for folder, space, enough in drives:
                pick = button(f"Use {drive_name(folder)} · {size_text(space)} free" + ("" if enough else
                                                                                       " (not enough)"),
                              lambda _=False, folder=folder: (chosen.update(folder=folder), choice.done(2)),
                              "primary" if enough and space == best else "secondary")
                if enough and space == best:
                    best = -1   # two drives with the same room: only the first is red
                pick.setEnabled(enough)
                pick.setAutoDefault(False)
                choice.body.addWidget(pick)
            if choice.isVisible():
                choice.fit()

        read_later(choice, "drives", lambda: self.drive_choices(needed, leave), arrived)
        result = choice.exec()
        folder = None
        if result == 2:
            folder = chosen["folder"]
        elif result == Dialog.DialogCode.Accepted:
            selected = QFileDialog.getExistingDirectory(parent, "Choose where server files are stored")
            folder = servers_folder(selected, self.default_root()) if selected else None
        note = getattr(self.jobs, "move_note", None)
        move = note.read() if note is not None and folder is not None else None
        if move is not None and folder == move.old != self.jobs.root:
            # The files moved away from there, and a file in use kept the rest: half a folder is no place for a server.
            dialog(parent, "The old copy is still there", "Connect couldn’t delete everything in that folder yet. "
                                                          "Restart this PC, then pick it again.")
            return None
        return folder

    def choose_drive(self, parent, free):
        """The chosen drive hasn't room: say exactly why, with numbers, and offer every drive here (not only
        in Settings). True when a folder with room was chosen."""
        needed = self.needed_bytes()
        drive = drive_name(self.jobs.root)
        log.warning("Server files: %s refused, %.1f GB free, needs %.1f GB (code P01)", drive, free / GIB,
                    needed / GIB)
        seed = seed_source(self.jobs.inventory)
        seed_drive = seed.anchor.rstrip("\\/") if seed is not None else ""
        found = (f" The files are already on {seed_drive}. Pick it to copy them quickly, or another drive to "
                 "download them again." if seed_drive else "")
        folder = self.pick_folder(parent, "Choose a drive for the ARK server files",
                                  f"The ARK server needs {need_text(needed, download=0 if seed else None)}. {drive} has "
                                  f"{size_text(free)} free.{found}", needed)
        if folder is None:
            return False
        self.jobs.root = folder
        log.info("Server files: the player chose %s (code P02)", self.jobs.root.anchor.rstrip("\\/"))
        self.save_settings(parent)
        self.changed.emit()
        free = self.free_bytes()
        return free is None or free >= needed or self.choose_drive(parent, free)

    def prepare(self, parent):
        if not self.can_prepare:
            return
        if self.installed:   # everything is here, only a check didn't finish: no 36 GB question, no other drive
            return self.start_download(check=True)
        free = self.free_bytes()
        if free is not None and free < self.needed_bytes() and not self.choose_drive(parent, free):
            return
        confirm = DownloadQuestion(parent, self, self.free_bytes())
        sharing = Toggle("Allow Steam Family Sharing")
        sharing.setChecked(self.jobs.allow_steam_family_sharing)
        sharing_text = label("Allow Steam Family Sharing", "row-title")
        sharing_text.setBuddy(sharing)
        confirm.body.addLayout(row(sharing_text, None, sharing))
        confirm.body.addWidget(label("If Windows asks about Microsoft installers, choose Yes. Your game and saves "
                                     "stay where they are.", "small", wrap=True))
        if confirm.exec() != Dialog.DialogCode.Accepted or not self.can_prepare:
            return
        if sharing.isChecked() != self.jobs.allow_steam_family_sharing:
            self.set_sharing(sharing.isChecked(), parent)
        if confirm.folder != self.jobs.root:
            self.jobs.root = confirm.folder
            log.info("Server files: the player chose %s (code P02)", drive_name(confirm.folder))
            self.save_settings(parent)
            if confirm.there:   # server files are in it already: look at them before anything is started
                self._start_when_found = confirm.there == "part"
                return self.scan()
        self.start_download()

    def start_download(self, check=False):
        self.result = ""
        self.failed = False
        self.checking, self.work = check, ""
        self._build_before = server_build(self.jobs.root) if check else None
        self.progress = Progress("Checking storage")
        if check:
            self.jobs.start(check=True)
        else:
            self.jobs.start()
        self.changed.emit()

    def cancel(self):
        if self.jobs.busy and (self.can_cancel or not self.work):
            self.progress = Progress("Cancelling, usually within a few seconds…")
            self.jobs.cancel.set()
            self.changed.emit()


class HostingView:
    """Turns HostingJobs evidence into words, tones and a lifecycle step."""

    def __init__(self, jobs, preparation):
        self.jobs = jobs
        self.preparation = preparation

    @property
    def evidence(self):
        return self.jobs.evidence

    @property
    def running(self):
        return self.evidence.process_running is True

    @property
    def unknown(self):
        return self.evidence.process_running is None

    def world(self, key=None):
        key = key or self.evidence.world
        return next((world for world in self.jobs.worlds if world.key == key), None)

    def world_title(self):
        world = self.world()
        if world is None and self.evidence.world:
            # Studio worlds aren't in the local start list but still have their own name.
            engine, named = getattr(self.jobs, "engine", None), getattr(self.jobs, "world_named", None)
            world = named(self.evidence.world) if callable(named) else (
                engine.worlds.get(self.evidence.world) if engine is not None else None)
        return world.title if world else ("Local world" if self.evidence.world else "")

    def world_map(self):
        """The map id to show for the world here: sharever.app's for one of its worlds."""
        maps = getattr(self.jobs, "site_maps", None)
        said = maps.get(self.evidence.world) if isinstance(maps, dict) and self.evidence.world else None
        return said or self.evidence.map

    def status(self):
        """(word, tone, step index or None)."""
        phase = self.evidence.phase
        if self.preparation.busy:
            return "Preparing", "warning", 0
        if self.unknown:
            return "Checking", "neutral", None
        if phase in (Phase.STARTING, Phase.RUNNING):
            return "Starting", "warning", 1
        if phase in (Phase.READY, Phase.PLAYING):
            return "Hosting", "success", 2
        if phase is Phase.SAVING:
            return "Saving", "warning", 3
        if phase is Phase.STOPPING:
            return "Stopping", "warning", 4
        if phase is Phase.ATTENTION and self.running and getattr(self.jobs, "web_kind", None) == "world.start":
            return "Starting", "warning", 1   # the start is still under way: Home, the menu and the page say the same
        if phase in (Phase.ATTENTION, Phase.CRASHED) and not self.cancelled():
            return "Needs attention", "error", None
        return "Stopped", "neutral", None

    def cancelled(self):
        """True when nothing runs because the player cancelled the start: no problem, unless the start ended for
        another reason too (hosting.start_failure)."""
        from .start_steps import cancelled_words
        failure = getattr(self.jobs, "start_failure", None)
        return bool(not self.running and cancelled_words(self.evidence.message) and (
            not isinstance(failure, dict) or cancelled_words(failure.get("reason"))))

    def can_control(self):
        return self.running and self.evidence.phase in (Phase.READY, Phase.PLAYING, Phase.ATTENTION)

    def sentence(self, now=None, beside_state=False):
        """The world running here in one line: "Running on this PC · 3 players · saved 2 min ago" ("" when
        nothing runs here). Players and the last save only when Connect knows them. ``beside_state``: the state
        stands beside it already ("Running"), so it starts with where: "This PC · 3 players · saved 2 min ago"."""
        if not self.running:
            return ""
        word, _, _ = self.status()
        parts = ["This PC" if beside_state else {"Hosting": "Running on this PC"}.get(word, f"{word} on this PC")]
        count = self.evidence.players
        if (word == "Hosting" or beside_state and word == "Saving") and count is not None:
            parts.append("nobody playing" if count == 0 else f"{count} player" + ("" if count == 1 else "s"))
        if beside_state and word == "Saving":
            return " · ".join([*parts, "saving now"])
        saved = getattr(self.evidence, "saved_at", None)
        if isinstance(saved, (int, float)) and saved > 0:
            parts.append(f"saved {ago(saved, now).lower()}")
        return " · ".join(parts)

    def players_text(self):
        count = self.evidence.players
        if not self.running:
            return "—"
        return "Checking…" if count is None else str(count)

    def message(self):
        evidence = self.evidence
        if evidence.message:
            return evidence.message
        word, _, _ = self.status()
        if word == "Hosting":
            return "Connect checked the server and it’s working. Friends can join now." if evidence.query_verified \
                else "The server is running. Connect is checking that it answers, usually within a minute."
        if word == "Starting":
            return "Loading the world. Large maps can take a few minutes."
        if word == "Saving":
            return "Saving the world to this PC."
        if word == "Stopping":
            return "Saving and shutting the server down safely, usually within a minute."
        if word == "Preparing":
            return {"Moving": "Moving the server files to another drive.",
                    "Deleting": "Deleting the ARK server files. Your worlds and saves stay.",
                    "Checking": "Checking the ARK server files."}.get(
                        self.preparation.doing(), "Downloading and checking the server files. The first download usually "
                                                  "takes 10–15 minutes.")
        return ""

    def cpu_text(self):
        value = getattr(self.evidence, "server_cpu_percent", None)
        return (f"{value:.0f}%", value / 100) if isinstance(value, (int, float)) else ("Not measured", None)

    def memory_text(self, total=None):
        value = getattr(self.evidence, "server_memory_bytes", None)
        if not isinstance(value, (int, float)):
            return "Not measured", None
        if total:
            return f"{value / GIB:.1f} / {total / GIB:.0f} GB", value / total
        return f"{value / GIB:.1f} GB", None


# Crew worlds and handoffs ----------------------------------------------------------------------
@dataclass(frozen=True)
class CrewWorld:
    """A friend's world this PC may join through Sharever Network. Plain values, safe to show."""

    world_id: str
    name: str
    host_name: str = ""
    running: bool = False
    map: str = ""
    ports: tuple | None = None    # the host's (game, query) ports; the join needs them
    running_name: str = ""        # what ARK lists it under now ("" from an older sharever.app): a rename counts later

    def target(self):
        """The remote JoinTarget for HostingJobs.request_join_friend(), or None while it can't be built."""
        if self.running is not True or not self.ports:
            return None
        try:
            game, query = self.ports[0], self.ports[-1]
            return JoinTarget(self.world_id, self.name, self.map or "Unknown", game, query, remote=True,
                              running_name=self.running_name)
        except (TypeError, ValueError, IndexError):
            return None


def _crew_world(item):
    """CrewWorld from a tuple (world_id, name, host_name, running, map[, ports]) or a backend dict."""
    if isinstance(item, CrewWorld):
        return item
    if isinstance(item, (tuple, list)) and len(item) >= 5:
        ports = tuple(item[5]) if len(item) > 5 and item[5] else None
        # Only a real True is running: bool("false") would be True and leave Join on for an offline world.
        return CrewWorld(str(item[0]), str(item[1])[:60], str(item[2] or "")[:40], item[3] is True,
                         str(item[4] or ""), ports)
    if isinstance(item, dict):
        world = item.get("worldId") or item.get("world_id")
        name = item.get("name")
        if not isinstance(world, str) or not isinstance(name, str):
            return None
        raw = item.get("ports")
        if isinstance(raw, dict):
            raw = (raw.get("game"), raw.get("query"))
        ports = tuple(raw) if isinstance(raw, (tuple, list)) and raw else None
        host = item.get("hostName") or item.get("host_name") or ""
        if item.get("canJoin") is False:   # 2.10: sharever.app says this player can't join it
            ports = None
        return CrewWorld(world, name[:60], str(host)[:40], item.get("running") is True,
                         str(item.get("map") or item.get("mapId") or ""), ports,
                         str(item.get("runningName") or "")[:80])
    return None


def unique_worlds(worlds):
    """One row per world id, in first-seen order. When a world is listed twice (a handover lists the old host
    and the new one), the entry you can join wins: running with ports, then running, then the first."""
    def rank(world):
        return (world.running is True and world.target() is not None, world.running is True)

    chosen = {}
    for world in worlds:
        kept = chosen.get(world.world_id)
        if kept is None or rank(world) > rank(kept):
            chosen[world.world_id] = world
    return list(chosen.values())


class CrewWorldsModel:
    """The one place the crew's joinable worlds come from: ``HostingJobs.crew_worlds``.

    ``source`` (a callable returning items) lets tests plug in their own list.
    """

    def __init__(self, hosting=None, source=None):
        self.hosting = hosting
        self.source = source

    def refresh(self):
        """Ask the engine for a fresh list. It runs on its own thread and is throttled there."""
        refresh = getattr(self.hosting, "refresh_crew_worlds", None)
        if callable(refresh):
            try:
                return bool(refresh())
            except Exception:
                return False
        return False

    def worlds(self):
        try:
            items = self.source() if self.source is not None else getattr(self.hosting, "crew_worlds", None)
            worlds = [_crew_world(item) for item in (items or ())]
        except Exception:
            return []
        return unique_worlds(world for world in worlds if world is not None)[:32]

    def error(self):
        """A short note when the last refresh failed ("" when it worked). The old list stays shown."""
        error = getattr(self.hosting, "crew_error", "")
        return error.strip()[:200] if isinstance(error, str) else ""


HANDOFF_STAGES = ("handing_off", "progress", "ready", "superseded", "failed")


@dataclass(frozen=True)
class Handoff:
    """A world handover between hosts, as one row on screen."""

    stage: str                    # one of HANDOFF_STAGES
    world: str = ""
    step: str = ""                # the engine's short message: "Sending your world to its new host…"
    done: float | None = None     # 0..1 while in progress
    seconds_left: float | None = None
    error: str = ""
    role: str = ""                # "source" (this PC hands the world off) | "target" (this PC takes it) | ""
    retrying: bool = False        # a failed step Connect tries again by itself
    handover: str = ""            # the handover id, so rows keep their place


def handoff_of(status, name="", seconds_left=None):
    """Handoff for one handover.HandoverStatus; ``seconds_left`` is the ETA of its file, when known."""
    state, message = status.state, status.message
    common = dict(world=name, step=message, role=status.role, handover=status.handover)
    if state == "failed":
        return Handoff("failed", error=status.error, retrying=bool(status.retrying), **common)
    if state in ("ready", "delivered"):
        return Handoff("ready", **common)
    if state == "superseded":
        return Handoff("superseded", **common)
    if isinstance(status.progress, (int, float)):
        left = seconds_left if isinstance(seconds_left, (int, float)) and seconds_left >= 0 else None
        return Handoff("progress", done=max(0.0, min(1.0, float(status.progress))), seconds_left=left, **common)
    return Handoff("handing_off", **common)


class HandoffModel:
    """This PC's world handovers from ``HostingJobs.evidence.handovers``, plus the copies kept by the crew."""

    def __init__(self, hosting=None, source=None):
        self.hosting = hosting
        self.source = source

    @property
    def evidence(self):
        return getattr(self.hosting, "evidence", None)

    def rows(self):
        """Every handover to show, oldest first (several can run at once)."""
        if self.source is not None:
            try:
                value = self.source()
            except Exception:
                return []
            values = value if isinstance(value, (list, tuple)) else [value]
            return [item for item in values if isinstance(item, Handoff) and item.stage in HANDOFF_STAGES]
        statuses = getattr(self.evidence, "handovers", None) or ()
        if not statuses:
            value = getattr(self.hosting, "handoff", None)
            return [value] if isinstance(value, Handoff) and value.stage in HANDOFF_STAGES else []
        rows = []
        for status in statuses:
            try:
                rows.append(handoff_of(status, self.world_name(status.world), self.seconds_left(status)))
            except Exception:
                continue
        return rows

    def seconds_left(self, status):
        """The ETA of the file a handover moves: its world's send (source) or receive (target) transfer."""
        direction = "send" if status.role == "source" else "receive"
        for item in getattr(self.evidence, "transfers", None) or ():
            if isinstance(item, dict) and item.get("world") == status.world and item.get("direction") == direction:
                return item.get("seconds_left")
        return None

    def active(self):
        """True while a handover is on screen: the HandoffCard then shows the world copies."""
        return bool(self.rows())

    def world_ids(self):
        """The world ids of the handovers the engine reports, or None when it doesn't say (all copies)."""
        if self.source is not None:
            return None
        statuses = getattr(self.evidence, "handovers", None) or ()
        return {status.world for status in statuses} or None

    def current(self):
        """The handover that matters most now: the newest one still going, else the newest."""
        rows = self.rows()
        return next((row for row in reversed(rows) if row.stage != "superseded"), rows[-1] if rows else None)

    def world_name(self, world_id):
        """A world's name: a local world's title, else the crew's name for it."""
        try:
            key = uuid.UUID(str(world_id)).hex
        except ValueError:
            return ""
        for world in (*(getattr(self.hosting, "worlds", None) or ()),
                      *(getattr(self.hosting, "web_worlds", None) or ())):
            if getattr(world, "key", None) == key:
                return world.title
        for item in getattr(self.hosting, "crew_worlds", None) or ():
            if isinstance(item, dict) and str(item.get("worldId")) == str(world_id):
                return str(item.get("name") or "")
        return ""

    def safe(self):
        """True once a world handed off from this PC is with its new host."""
        return getattr(self.evidence, "safe_to_shutdown", False) is True

    def replica(self):
        """(last copy sent as epoch seconds or None, number of crew PCs holding it)."""
        evidence = self.evidence
        sent = getattr(evidence, "replica_last_sent", None)
        targets = getattr(evidence, "replica_targets", None) or ()
        return (sent if isinstance(sent, (int, float)) else None), len(targets)

    def retry(self):
        retry = getattr(self.hosting, "retry_handoff", None)
        return bool(retry()) if callable(retry) else False


# World copies (Sharever Network file transfers) ---------------------------------------------------
TRANSFER_TITLES = {"send": "Sending world copy", "receive": "Receiving world copy"}
TRANSFER_WORDS = {
    "offered": ("Waiting…", "neutral"),
    "waiting": ("Waiting…", "neutral"),
    "running": ("Copying", "warning"),
    "verifying": ("Checking", "warning"),
    "done": ("Done", "success"),
    "failed": ("Failed", "error"),
    "cancelled": ("Cancelled", "neutral"),
}
TRANSFER_MOVING = ("waiting", "running", "verifying")
TRANSFER_FINISHED = ("done", "cancelled")      # hidden TRANSFER_LINGER seconds after they finish
TRANSFER_LINGER = 30
RELAY_COPY_NOTE = "World copies sent through the Sharever Relay go more slowly, so your game stays smooth."


def seconds_left_text(seconds):
    """"about 3 min left", "less than a minute left", or "" when the time left is unknown."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds < 0:
        return ""
    if seconds < 60:
        return "less than a minute left"
    return f"about {round(seconds / 60)} min left"


def amount_text(done, size):
    """"1.2 of 3.4 GB · 35%" or "120 of 800 MB · 15%"; "" when the size is unknown."""
    if type(size) is not int or size <= 0:
        return ""
    done = max(0, min(size, done if type(done) is int else 0))
    if size >= GIB:
        amount = f"{done / GIB:.1f} of {size / GIB:.1f} GB"
    else:
        amount = f"{done / 1024**2:.0f} of {size / 1024**2:.0f} MB"
    return f"{amount} · {100 * done // size}%"


def transfer_detail(item):
    """The line under a copy's meter: amount and percent, plus the time left while it moves."""
    parts = [amount_text(item["bytes"], item["size"])]
    if item["state"] in TRANSFER_MOVING:
        parts.append(seconds_left_text(item.get("seconds_left")))
    return " · ".join(part for part in parts if part)


def transfer_tip(item):
    """At most "copy" and the first six characters of the file's checksum."""
    return f"copy {item['transfer'][:6]}"


def _transfer(item):
    if not isinstance(item, dict):
        return None
    transfer, world = item.get("transfer"), item.get("world")
    if not isinstance(transfer, str) or not transfer or not isinstance(world, str):
        return None
    state = item.get("state") if item.get("state") in TRANSFER_WORDS else "running"
    left = item.get("seconds_left")
    return {
        "transfer": transfer, "world": world,
        "direction": "send" if item.get("direction") == "send" else "receive",
        "state": state,
        "bytes": item.get("bytes") if type(item.get("bytes")) is int else 0,
        "size": item.get("size") if type(item.get("size")) is int else 0,
        "error": item.get("error").strip()[:200] if isinstance(item.get("error"), str) else "",
        "seconds_left": left if isinstance(left, (int, float)) and not isinstance(left, bool) else None,
    }


class TransferModel:
    """World copies moving between this PC and the crew, from ``HostingJobs.evidence.transfers``.

    Finished copies (done, cancelled) stay on screen for TRANSFER_LINGER seconds after Connect first
    sees them finished, then drop out. Failed ones stay while the engine reports them.
    """

    def __init__(self, hosting=None, clock=time.monotonic):
        self.hosting = hosting
        self.clock = clock
        self.finished = {}        # (transfer, direction) -> when Connect first saw it finished

    @property
    def evidence(self):
        return getattr(self.hosting, "evidence", None)

    def all(self):
        items = getattr(self.evidence, "transfers", None) or ()
        return [item for item in (_transfer(raw) for raw in items) if item is not None]

    def rows(self, worlds=None):
        """The copies to show, in the engine's order; only those of ``worlds`` (ids) when given."""
        now = self.clock()
        finished, rows = {}, []
        for item in self.all():
            key = (item["transfer"], item["direction"])
            if item["state"] in TRANSFER_FINISHED:
                finished[key] = self.finished.get(key, now)
                if now - finished[key] >= TRANSFER_LINGER:
                    continue
            if worlds is not None and item["world"] not in worlds:
                continue
            rows.append(item)
        self.finished = finished
        return rows

    def next_hide(self):
        """Seconds until the next finished copy drops out, or None when none is waiting to."""
        now = self.clock()
        waits = [TRANSFER_LINGER - (now - at) for at in self.finished.values() if now - at < TRANSFER_LINGER]
        return max(0.0, min(waits)) if waits else None

    def moving(self):
        """The copies under way (waiting for a peer, copying or being checked)."""
        return [item for item in self.all() if item["state"] in TRANSFER_MOVING]

    def relay(self, rows):
        """True when a copy's world is linked through the Sharever Relay (relay copies are paced)."""
        network = getattr(self.evidence, "network", None)
        worlds = {item["world"] for item in rows}
        for world in getattr(network, "worlds", None) or ():
            if world.world not in worlds:
                continue
            if world.self_path == "relay":
                return True
            if any(member.state == "connected" and member.path == "relay" for member in world.members):
                return True
        return False


def running_transfers_text(items):
    """One line for the Hosting state card while copies move: "Sending world copy · 35% · about 3 min left"."""
    if not items:
        return ""
    if len(items) > 1:
        return f"{len(items)} world copies in progress"
    item = items[0]
    parts = [TRANSFER_TITLES[item["direction"]]]
    if item["size"] > 0:
        parts.append(f"{100 * max(0, min(item['size'], item['bytes'])) // item['size']}%")
    parts.append(seconds_left_text(item["seconds_left"]))
    return " · ".join(part for part in parts if part)


def replica_text(sent, count, now=None):
    """"Last copy sent 5 min ago to 2 crew PCs", or "" before a copy went out."""
    if sent is None or not count:
        return ""
    return f"Last copy sent {ago(sent, now).lower()} to {count} crew {'PC' if count == 1 else 'PCs'}"


# Appear offline --------------------------------------------------------------------------------
OFFLINE_HOST = "You’re offline. Go online to host."
OFFLINE_JOIN = "You’re offline. Go online to join your friends’ worlds."
OFFLINE_LIVE = "You’re offline, so friends can’t find this world. Go online so they can join."


def appearing_offline(ctx):
    """True while the player chose Offline on sharever.app: then the site refuses hosting and joining."""
    social = getattr(ctx, "social", None)
    return bool(social is not None and getattr(social, "available", False) and getattr(social, "requests", False)
                and getattr(getattr(social, "session", None), "appear_offline", None) is True)


FRIENDS_CAN_JOIN = "Friends can join."
LIVE_WAITING = "Friends can join as soon as Sharever sees the world running, usually within a moment."


def live_line(ctx):
    """What a live world means for friends right now: offline, still being announced, or joinable."""
    if appearing_offline(ctx):
        return OFFLINE_LIVE
    hosting = getattr(ctx, "hosting", None)
    network = getattr(getattr(hosting, "evidence", None), "network", None) if hosting is not None else None
    for world in getattr(network, "worlds", None) or ():
        if getattr(world, "role", None) == "host" and getattr(world, "backend_error", None) in ("not_running",
                                                                                               "forbidden"):
            return LIVE_WAITING
    return FRIENDS_CAN_JOIN
