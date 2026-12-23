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

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import QFileDialog

from ..ark_hosting import Phase
from ..ark_join import JoinTarget
from ..ark_worlds import MAPS
from ..components import Dialog, Toggle, button, dialog, label, row
from ..device_session import ConnectionState
from ..estimates import StartupHistory, TransferRate, duration_text, first_start, hardware, span_text
from ..server_preparation import GIB, MIN_FREE, RECEIPT, Progress, need_text, seed_source, windows_supported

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


JOIN_TIP = ("Opens ARK with its server list already filtered, so you can pick this world. The first "
            "join can take a few minutes while ARK loads.")
FIRST_JOIN_NOTE = ("The first time you join a world, ARK can take several minutes to load its data. That’s "
                   "normal: ARK isn’t frozen.")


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
    return (f"A world usually starts in {span_text(estimate.low, estimate.high)} on this PC. The first start of a "
            "world takes longer while its mods download.")


def size_text(value):
    if value is None:
        return "Unknown"
    if value >= GIB:
        return f"{value / GIB:.1f} GB"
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
                    else f"This PC is linked as {self.device_name}", "success")
        if state is ConnectionState.WAITING:
            return "Waiting for approval", "Approve the code on sharever.app", "warning"
        if state is ConnectionState.LOST:
            return "Reconnecting", "Checking the connection to Sharever", "warning"
        if state is ConnectionState.RECONNECT:
            return "Sign in again", "This PC needs to sign in again", "error"
        return "Not signed in", "Sign in to your Sharever account", "neutral"


SPACE_FRESH_S = 15   # how old a shown free-space reading may get before it is read again (off the UI thread)
PROGRESS_EVERY_MS = 250   # how often the pages hear of server-file progress at most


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
        self.scanning = False
        jobs.discovered.connect(self._found, Qt.ConnectionType.QueuedConnection)
        jobs.updated.connect(self._update, Qt.ConnectionType.QueuedConnection)
        jobs.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        jobs.availability_changed.connect(self._availability)
        self._available = None
        QTimer.singleShot(0, self, self.scan)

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
        try:
            value = (root / RECEIPT).is_file()
        except OSError:
            value = False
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
            text += (f" ARK server files found on {seed}: Connect copies them instead of downloading everything "
                     "again.")
        return text

    def free_bytes(self):
        root = self.jobs.root
        for candidate in (root, *root.parents):
            try:
                if candidate.is_dir():
                    return shutil.disk_usage(candidate).free
            except OSError:
                return None
        return None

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
        suffix = f" · {size_text(free)} free" if free is not None else ""
        return f"{self.jobs.root}{suffix}"

    # Runtime callbacks -----------------------------------------------------------------------
    def _found(self, request, inventory):
        if request != self.jobs.generation:
            return
        self.jobs.inventory = inventory
        self.scanning = False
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
        self.progress = None
        self.transfer = None
        self.failed = not prepared
        self.result = "Server files verified." if prepared else error
        self.jobs.availability_changed.emit()
        if prepared:
            self.scan()
        self.changed.emit()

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
                   "Connect uses them until it closes, but they won’t be kept. Check that Connect can write to your Windows user folder.", warning=True)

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

    def choose_storage(self, parent):
        if self.jobs.busy:
            return
        selected = QFileDialog.getExistingDirectory(parent, "Choose where server files are stored")
        if selected:
            self.jobs.root = Path(selected) / "Sharever Connect Servers"
            self.save_settings(parent)
            self.scan()

    def needed_bytes(self):
        """Free space the first preparation needs on the chosen drive: less when server files on this PC are
        copied (only what Steam changed since is downloaded)."""
        from ..server_preparation import ROOM_GIB, SERVER_GIB
        return (SERVER_GIB + ROOM_GIB) * GIB if seed_source(self.jobs.inventory) is not None else MIN_FREE

    def drive_choices(self, needed=None):
        """[(folder for the server files, free bytes, enough room)] for every local drive (0.4.9 laptop)."""
        from ..game_discovery import local_drives
        needed = self.needed_bytes() if needed is None else needed
        choices = []
        for drive in local_drives():
            try:
                free = shutil.disk_usage(drive).free
            except OSError:
                continue
            choices.append((drive / "Sharever Connect Servers", free, free >= needed))
        return choices

    def choose_drive(self, parent, free):
        """The chosen drive hasn't room: say exactly why, with numbers, and offer every drive here (not only
        in Settings). True when a folder with room was chosen."""
        needed = self.needed_bytes()
        drive = self.jobs.root.anchor.rstrip("\\/") or str(self.jobs.root)
        log.warning("Server files: %s refused, %.1f GB free, needs %.1f GB (code P01)", drive, free / GIB,
                    needed / GIB)
        seed = seed_source(self.jobs.inventory)
        seed_drive = seed.anchor.rstrip("\\/") if seed is not None else ""
        found = (f" ARK server files are already on {seed_drive}: pick {seed_drive} to copy them there quickly, or "
                 "another drive to download them fresh." if seed_drive else "")
        choice = Dialog(parent, "Choose a drive for the ARK server files",
                        f"The ARK server needs {need_text(needed, download=0 if seed else None)}. {drive} has "
                        f"{size_text(free)} free.{found}", confirm="Choose folder…")
        chosen = {}
        for folder, space, enough in self.drive_choices(needed):
            name = folder.anchor.rstrip("\\/")
            pick = button(f"Use {name} · {size_text(space)} free" + ("" if enough else " (not enough)"),
                          lambda _=False, folder=folder: (chosen.update(folder=folder), choice.done(2)),
                          "primary" if enough else "secondary")
            pick.setEnabled(enough)
            choice.body.addWidget(pick)
        result = choice.exec()
        if result == 2:
            self.jobs.root = chosen["folder"]
        elif result == Dialog.DialogCode.Accepted:
            selected = QFileDialog.getExistingDirectory(parent, "Choose where server files are stored")
            if not selected:
                return False
            self.jobs.root = Path(selected) / "Sharever Connect Servers"
        else:
            return False
        log.info("Server files: the player chose %s (code P02)", self.jobs.root.anchor.rstrip("\\/"))
        self.save_settings(parent)
        self.changed.emit()
        free = self.free_bytes()
        return free is None or free >= needed or self.choose_drive(parent, free)

    def prepare(self, parent):
        if not self.can_prepare:
            return
        free = self.free_bytes()
        if free is not None and free < self.needed_bytes() and not self.choose_drive(parent, free):
            return
        free = self.free_bytes()
        space = f"{size_text(free)} free on that drive." if free is not None else "Free space couldn’t be checked."
        confirm = Dialog(
            parent, "Download ARK server files?",
            f"Connect downloads the official ARK: Survival Evolved dedicated server from Steam. "
            f"It needs {need_text(self.needed_bytes())} and usually takes 10–15 minutes. {space}",
            confirm="Download",
        )
        where = label(f"Folder: {self.jobs.root}", "small", wrap=True)
        confirm.body.addWidget(where)
        sharing = Toggle("Allow Steam Family Sharing")
        sharing.setChecked(self.jobs.allow_steam_family_sharing)
        sharing_text = label("Allow Steam Family Sharing", "row-title")
        sharing_text.setBuddy(sharing)
        confirm.body.addLayout(row(sharing_text, None, sharing))
        confirm.body.addWidget(label("Windows may ask you to approve Microsoft runtime installers. "
                                     "Your game and saves stay where they are.", "small", wrap=True))
        if confirm.exec() != Dialog.DialogCode.Accepted or not self.can_prepare:
            return
        if sharing.isChecked() != self.jobs.allow_steam_family_sharing:
            self.set_sharing(sharing.isChecked(), parent)
        self.result = ""
        self.failed = False
        self.progress = Progress("Checking storage")
        self.jobs.start()
        self.changed.emit()

    def cancel(self):
        if self.jobs.busy:
            self.progress = Progress("Cancelling after the current step, usually within a few seconds…")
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
            engine = getattr(self.jobs, "engine", None)
            world = engine.worlds.get(self.evidence.world) if engine is not None else None
        return world.title if world else ("Local world" if self.evidence.world else "")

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
        if phase in (Phase.ATTENTION, Phase.CRASHED):
            return "Needs attention", "error", None
        return "Stopped", "neutral", None

    def can_control(self):
        return self.running and self.evidence.phase in (Phase.READY, Phase.PLAYING, Phase.ATTENTION)

    def sentence(self, now=None):
        """The world running here in one line: "Running on this PC · 3 players · saved 2 min ago" ("" when
        nothing runs here). Players and the last save only when Connect knows them."""
        if not self.running:
            return ""
        word, _, _ = self.status()
        parts = [{"Hosting": "Running on this PC"}.get(word, f"{word} on this PC")]
        count = self.evidence.players
        if word == "Hosting" and count is not None:
            parts.append("nobody playing" if count == 0 else f"{count} player" + ("" if count == 1 else "s"))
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
            return "Downloading and checking the server files. The first download usually takes 10–15 minutes."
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

    def target(self):
        """The remote JoinTarget for HostingJobs.request_join_friend(), or None while it can't be built."""
        if self.running is not True or not self.ports:
            return None
        try:
            game, query = self.ports[0], self.ports[-1]
            return JoinTarget(self.world_id, self.name, self.map or "Unknown", game, query, remote=True)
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
                         str(item.get("map") or item.get("mapId") or ""), ports)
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
        for world in getattr(self.hosting, "worlds", None) or ():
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
OFFLINE_HOST = "You appear offline. Go online to host."
OFFLINE_JOIN = "You appear offline. Go online to join your friends’ worlds."
OFFLINE_LIVE = "You appear offline, so friends can’t find this world. Go online so they can join."


def appearing_offline(ctx):
    """True while the player chose Offline on sharever.app: then the site refuses hosting and joining."""
    social = getattr(ctx, "social", None)
    return bool(social is not None and getattr(social, "available", False) and getattr(social, "requests", False)
                and getattr(getattr(social, "session", None), "appear_offline", None) is True)


LIVE_WAITING = "Friends can join as soon as sharever.app sees the world running, usually within a moment."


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
    return "Friends can join."
