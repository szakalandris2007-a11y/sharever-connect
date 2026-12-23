"""Own one local ARK run and recover it across Connect restarts."""

import logging
import re
import secrets
import shutil
import subprocess
import time
import uuid
from collections import deque
from base64 import b64decode, b64encode
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from pathlib import Path
from threading import Lock

import psutil

from . import ark_firewall as firewall
from . import world_handoff, world_saves
from .ark_join import JoinStage, JoinTarget
from .ark_network import reachability as probe_reachability
from .ark_local_protocol import (
    AdminCommand, GameQuery, LocalOperation, NoReply, ObservationError, execute_admin, execute_local, query_game, query_mod_rules,
)
from .ark_process import SERVER_PROCESS, hide_server_console, process_windows, unthrottle, owned_process, server_console, sockets_owned, take_ports, uses_executable, watch_exit
from .ark_studio import RuntimeMods, Start, StudioEngine, world_mods
from .ark_studio_config import Scope, _ids, launch
from .network_link import NetworkStatus
from .ark_worlds import (
    MAPS, World, build_note, check_disk, check_install, current_map_file, map_available, own_world_directory,
    read_record, save_stamp, server_build, session_name, valid_session_name, write_record,
)
from .device_store import CredentialStorageError, CurrentUserDPAPI
from .estimates import Estimate, StartupHistory
from .preparation_io import PrepareCancelled, PrepareError
from .server_preparation import edit_server_settings, install_lock, windows_supported
from .world_access import (Access, DEFAULT_LOCAL_PLAYERS, FILE_NAME as ACCESS_FILE, NEEDS_PASSWORD, NEW_LOCAL_WORLD,
                           WorldAccess, arrived, file_password, play_settings, secret, travelling, valid_password,
                           valid_players)
from .world_config import STUDIO, WorldConfigs, local_owner, restore_access, world_settings_text


class Phase(Enum):
    STOPPED = ("stopped", "Stopped")
    STARTING = ("starting", "Starting")
    RUNNING = ("process_running", "Starting")
    READY = ("ready", "Ready to play")
    PLAYING = ("playing", "Playing")
    SAVING = ("saving", "Saving")
    STOPPING = ("stopping", "Stopping")
    CRASHED = ("crashed", "Needs attention")
    ATTENTION = ("attention", "Needs attention")

    @property
    def label(self):
        return self.value[1]


@dataclass(frozen=True)
class Evidence:
    phase: Phase = Phase.STOPPED
    process_running: bool | None = False
    world: str | None = None
    map: str | None = None
    players: int | None = None
    query_verified: bool = False
    local_port: int | None = None
    observed_at: float | None = None
    saved_at: float | None = None
    message: str = ""
    studio_mods: RuntimeMods | None = None
    local_query_port: int | None = None
    join_target: JoinTarget | None = None
    server_cpu_percent: float | None = None  # share of the whole PC (0-100), None when unknown
    server_memory_bytes: int | None = None
    # {"loopback"|"lan"|"tailscale": "ok"|"unreachable"|"unknown"}; empty until the world answers.
    reachability: dict = field(default_factory=dict)
    # While the world is starting: when this run began (epoch seconds) and how long it usually takes here.
    started_at: float | None = None
    expected_start: Estimate | None = None
    # True while ARK runs but the world has never answered in this run: it is still loading, nobody has
    # played and nothing was saved, so the start can be stopped without Save and stop (0.4.8).
    loading: bool = False
    # Sharever Network for this PC (hosting or joining); None until Connect manages the network.
    # Filled in by HostingJobs, never by the engine.
    network: NetworkStatus | None = None
    # Host handovers this PC takes part in (handover.HandoverStatus), newest last. Filled in by
    # HostingJobs from the handover worker, never by the engine.
    handovers: tuple = ()
    # Crew replication of the running world (replication.ReplicaSender): when a copy was last offered
    # (epoch seconds) and to which crew PCs. Filled in by HostingJobs.
    replica_last_sent: float | None = None
    replica_targets: tuple = ()
    # True once a world handed over from this PC has reached its new host and nothing runs here:
    # the UI may say "Safe to turn off your PC". Filled in by HostingJobs.
    safe_to_shutdown: bool = False
    # Sharever Network file transfers (host handovers) on this PC, as dicts: transfer (sha256), world,
    # direction ("send" | "receive"), state, bytes, size, error, seconds_left (None when unknown).
    # Filled in by HostingJobs.
    transfers: tuple = ()
    # ARK's part of the newest confirmed save in seconds (SaveWorld sent → map file first changed), or None.
    save_seconds: float | None = None


@dataclass(frozen=True)
class Ports:
    game: int
    query: int
    rcon: int

    def __post_init__(self):
        if (not all(type(port) is int and 1024 <= port <= 65535 for port in (self.game, self.query, self.rcon))
                or self.game >= 65535 or len({self.game, self.game + 1, self.query, self.rcon}) != 4):
            raise ValueError("Invalid local server ports.")


@dataclass(frozen=True)
class Run:
    world: str
    nonce: str
    ports: Ports
    started: float
    protected_key: str
    pid: int | None = None
    created: float | None = None
    saved_at: float | None = None
    exit_requested: bool = False
    studio_scope: Scope | None = None
    flags: tuple[str, ...] = ()
    mods: tuple[str, ...] = ()
    session_name: str | None = None  # None only in records written before names were stable
    # Who may join (world_access): fixed for the whole run, since the command line identifies the process.
    server_key: str | None = None    # the server password, protected like protected_key
    max_players: int | None = None
    # A web world's limit is on its command line (0.3.9+). Records from older runs lack it: their
    # running server is still recognised by the command line it was started with.
    web_players: bool = False
    # ARK writes its own log (ShooterGame/Saved/Logs) for runs started by 0.4.8+; older runs logged to NUL
    # and are still recognised by that command line.
    log: bool = False
    # False from launch until the world first answers (ready); None for records written before 0.4.8,
    # whose world may well have loaded: only a run known to be loading may be stopped as "loading".
    ready: bool | None = None
    # 0.4.8-final4: started as by hand (-log, no -silent/-nowrite, which kept ARK's log file empty) in a
    # console of its own. Older records keep the command line they were started with.
    console: bool = False

    @classmethod
    def read(cls, record):
        scope = record.get("studio_scope")
        flags = launch({"flags": record.get("flags", [])})[1]
        mods = _ids(record.get("mods", []))
        run = cls(**(record | {"ports": Ports(**record["ports"]), "flags": flags, "mods": mods,
                               "studio_scope": Scope(**scope) if scope is not None else None}))
        if (uuid.UUID(hex=run.nonce).hex != run.nonce or uuid.UUID(hex=run.world).hex != run.world
                or type(run.started) not in (int, float)
                or (run.pid is not None and (type(run.pid) is not int or run.pid <= 0))
                or (run.created is not None and type(run.created) not in (int, float))
                or (run.pid is None) != (run.created is None)
                or type(run.exit_requested) is not bool or type(run.web_players) is not bool
                or type(run.log) is not bool or run.ready not in (None, True, False) or type(run.console) is not bool
                or (run.saved_at is not None and type(run.saved_at) not in (int, float))
                or (run.session_name is not None and not valid_session_name(run.session_name))):
            raise ValueError("Invalid local server record.")
        if not isinstance(run.protected_key, str) or not 1 <= len(run.protected_key) <= 1024:
            raise ValueError("Invalid local control credential record.")
        if (run.server_key is not None and (not isinstance(run.server_key, str) or not 1 <= len(run.server_key) <= 1024)
                or not valid_players(run.max_players)):
            raise ValueError("Invalid world access record.")
        if (run.studio_scope and uuid.UUID(run.studio_scope.world_id).hex != run.world
                or run.studio_scope is None and (run.flags or run.mods)):
            raise ValueError("Invalid Studio launch record.")
        return run

    @property
    def session(self):
        return self.session_name or "Sharever-" + self.nonce[:12]

    def arguments(self, world, password, server_password=""):
        # Web worlds take their player limit from sharever.app (read from their INI at launch, so the
        # command line, which ARK SE prefers over the INI, says the same); local worlds from this PC.
        if self.studio_scope:
            players = self.max_players if self.web_players else None
        else:
            players = self.max_players or DEFAULT_LOCAL_PLAYERS
        slots = f"?MaxPlayers={players}" if players else ""
        locked = f"?ServerPassword={server_password}" if server_password else ""
        return [
            f"{world.map}?listen?SessionName={self.session}?Port={self.ports.game}"
            f"?QueryPort={self.ports.query}?AltSaveDirectoryName={world.slot}"
            f"?RCONEnabled=True?RCONPort={self.ports.rcon}?ServerAdminPassword={password}{slots}{locked}",
            "-server",
            *(self.flags if self.studio_scope else ("-NoBattlEye",)),
            *(("-log",) if self.console else ("-silent", "-nowrite", *(() if self.log else ("-abslog=NUL",)))),
        ]


def web_max_players(world):
    """The player limit sharever.app set for a web world, from its applied INI; None leaves ARK's own."""
    from .world_access import MAX_PLAYERS, ini_max_players

    players = ini_max_players(world_settings_text(world))
    return players if players is not None and MAX_PLAYERS[0] <= players <= MAX_PLAYERS[1] else None


class _LocalDPAPI(CurrentUserDPAPI):
    entropy = b"Sharever Connect ARK local control credential v1"


# Connect asks ARK for a save this often while a world runs (ARK's own autosave also counts).
AUTO_SAVE_SECONDS = 10 * 60
# Crash protection (a switch per world, on by default; world_access.Access.crash_protection): while people play,
# a save this often, so a PC that crashes or freezes loses at most this much. Never less often than
# AUTO_SAVE_SECONDS while people play. With nobody playing nothing changes in the world: no timed saves, only
# one LEFT_SAVE_SECONDS after the last player left when they played since the last save.
PROTECTED_SAVE_SECONDS = 5 * 60
# ARK's part of a save: from sending SaveWorld until the map file first changed (the 3 s stability wait that
# proves the save is Connect's, not ARK's). Averaged over the last 3 saves; above this, AUTO_SAVE_SECONDS again
# until saves get fast, so a big world isn't held up every 5 minutes.
SLOW_SAVE_SECONDS = 5.0
LEFT_SAVE_SECONDS = 60
# A save counts only after the map file changed and then stayed unchanged this long.
SAVE_STABLE_SECONDS = 3.0
SAVE_TIMEOUT_SECONDS = 60
# How often LAN/Tailscale reachability is re-checked while a world is ready.
REACH_SECONDS = 15
EXIT_TIMEOUT_SECONDS = 60

LOADED = "Your world has already loaded. Use Save and stop so nothing is lost."
WORLD_SILENT = ("Your world has stopped answering. Give it a few minutes. If it doesn’t come back, try Save and stop. "
                "End server is the last resort: it doesn’t save.")
MODS_DIFFER = ("The world is running, but ARK names other mods than this world’s list. If friends can’t join, save and "
               "stop the world, then start it again.")
RCON_GRACE_S = 90
SERVER_LOG_BYTES = 256 * 1024
_SECRET_ARGUMENT = re.compile(r"((?:ServerAdminPassword|ServerPassword|SpectatorPassword)=)[^?\s\"]*",
                              re.IGNORECASE)


def redact_log(text):
    """ARK logs its command line, which holds the control and join passwords: never show them."""
    return _SECRET_ARGUMENT.sub(lambda match: match.group(1) + "••••", text)


STALL_SECONDS = 15 * 60   # no progress at all this long while loading: the start is stuck
STALL_CPU = 0.05          # of one core, on average
STALL_MEMORY = 64 * 2 ** 20
STALL_DISK = 16 * 2 ** 20  # bytes read or written: a PC short of memory loads mostly from disk (0.4.9 laptop)
STALL_FAULTS = 10_000      # page faults: paging is slow progress, never "stuck"
STALLED = ("ARK stopped making progress loading your world for 15 minutes, so Connect ended this start. Nobody "
           "played and nothing was saved: your world’s last save is exactly as it was. Try again. If it happens "
           "again, open the server log in Hosting and close other programs to free memory.")
def stalled_text(windows=()):
    """Why the watchdog ended a start, naming any window ARK had open (a dialog waiting for a click)."""
    if not windows:
        return STALLED
    return (STALLED + " ARK had a window open that may have been waiting for an answer: “" + "”, “".join(windows[:3])
            + "”.")


SW_SHOWNOACTIVATE = 4      # shown as a normal window, without taking the focus
QUIET_START = 3 * 60        # a hidden start with no log line after this long is offered a shown window
LAUNCH_FLAGS = (getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200))
_KNOWN_SWITCHES = ("-server", "-log", "-silent", "-nowrite", "-NoBattlEye")


def launch_report(arguments, opted, raised, shown=False):
    """What the Connect log keeps about a launch: only known switches, never the map URL, names,
    ports or passwords."""
    from .ark_studio_config import FLAGS
    known = {flag.casefold() for flag in _KNOWN_SWITCHES} | set(FLAGS)
    switches = [argument for argument in arguments
                if isinstance(argument, str) and argument.startswith("-") and argument.casefold() in known]
    return {"switches": switches[:32], "battleye": "-nobattleye" not in {s.casefold() for s in switches},
            "window": "shown" if shown else "hidden", "unthrottled": bool(opted), "priority_normal": bool(raised)}


CLOSED_UNEXPECTEDLY = "ARK closed unexpectedly. Your saves are safe."


def ended_log(code, why, run=None):
    """Every way a server ends here leaves one warning line with its code (events.jsonl), so a start
    that ended is never a mystery (0.4.9 laptop): H01 no progress for 15 min, H02 stopped on this PC,
    H03 another start stop, H04 moved to another host, H05 closed on its own, H06 firewall, H07 emergency."""
    started = getattr(run, "started", None)
    minutes = f", {int((time.time() - started) / 60)} min after start" if isinstance(started, (int, float)) else ""
    logging.getLogger("sharever_connect.ark_hosting").warning("ARK ended (code %s): %s%s", code, why, minutes)


def passing_note(last):
    """True for a note that only says how a server that is gone ended (nothing to check or fix later)."""
    return last in (CLOSED_UNEXPECTEDLY, EMERGENCY_STOPPED, LOAD_STOPPED) or last.startswith(STALLED[:60])


LOAD_STOPPED = "You stopped this start. The world never finished loading, so its last save is exactly as it was."
SLOW_LOAD = "ARK is running, but your world hasn’t answered yet. Big maps can take a few minutes."
LOW_MEMORY_GIB = 12   # ARK SE's server needs about 6 GB free to load a world


NEEDS_FREE_GIB = 6     # free memory ARK SE's server usually needs to load a world


def memory_gib(memory=None):
    """(total, free) memory of this PC in GiB, or None when it can't be read."""
    try:
        memory = memory or psutil.virtual_memory()
        return memory.total / 2 ** 30, memory.available / 2 ** 30
    except (psutil.Error, OSError, AttributeError):
        return None


def memory_precheck(memory=None):
    """Before Start on this PC: (title, words) of a calm check when free memory is below what ARK needs,
    or None when there is enough (0.4.9: an 8 GB laptop with 1.2 GB free found out only while loading)."""
    known = memory_gib(memory)
    if known is None or known[1] >= NEEDS_FREE_GIB:
        return None
    total, free = known
    return ("Little free memory for ARK",
            f"This PC has {free:.1f} GB of memory free (of {total:.0f} GB). ARK usually needs about "
            f"{NEEDS_FREE_GIB} GB free to load a world, so loading may be slow or stop. Close other programs, like "
            f"browsers and games, then start, or start anyway.")


def low_memory_note(memory=None):
    """Before a start on a PC with little memory: what to expect, or "" when there is plenty."""
    try:
        memory = memory or psutil.virtual_memory()
        total, free = memory.total / 2 ** 30, memory.available / 2 ** 30
    except (psutil.Error, OSError, AttributeError):
        return ""
    if total >= LOW_MEMORY_GIB and free >= 6:
        return ""
    return (f"Low memory: {free:.1f} GB free of {total:.0f} GB. ARK usually needs about 6 GB free, so loading "
            f"can be slow or stop. Close other programs, like browsers and games.")


def slow_load_text(memory=None):
    """The long-load note, naming memory when this PC has little: the likeliest reason ARK loads slowly."""
    try:
        memory = memory or psutil.virtual_memory()
        total, free = memory.total / 2 ** 30, memory.available / 2 ** 30
    except (psutil.Error, OSError, AttributeError):
        return SLOW_LOAD
    if total >= LOW_MEMORY_GIB:
        return SLOW_LOAD
    return (f"{SLOW_LOAD} This PC has {total:.0f} GB of memory and {free:.1f} GB free; ARK usually needs about "
            f"6 GB free to load a world. Close other programs, like browsers and games, or host from a PC with "
            f"more memory. Open server log shows what ARK is doing.")


def _server_logs(server, started):
    folder = Path(server) / "ShooterGame" / "Saved" / "Logs"
    try:
        return [path for path in folder.glob("ShooterGame*.log") if path.stat().st_mtime >= started - 5]
    except OSError:
        return []


def server_log_size(server, started):
    """Bytes ARK has written to this run's log so far (0 when none): the watchdog's sign of progress."""
    total = 0
    for path in _server_logs(server, started):
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return total


def read_server_log(server, started, limit=SERVER_LOG_BYTES):
    """The newest ShooterGame*.log written since ``started`` (several worlds may share one server
    install, so ARK numbers them), its last ``limit`` bytes, redacted."""
    logs = _server_logs(server, started)
    if not logs:
        return ""
    newest = max(logs, key=lambda path: path.stat().st_mtime)
    with open(newest, "rb") as source:
        source.seek(0, 2)
        size = source.tell()
        source.seek(max(0, size - limit))
        data = source.read(limit)
    text = data.decode("utf-8", "replace")
    if size > limit:
        text = text.partition("\n")[2]    # start at a whole line
    return redact_log(text)


RCON_WAIT = "Almost ready: the world is up and Connect is connecting to it so it can save. Usually under a minute."
RCON_STUCK = ("Your world is running, but Connect can’t reach it yet, so Save now won’t work. If this lasts "
              "more than a few minutes, choose Save and stop, then start the world again.")

STOP_SAVED = "World saved and stopped."
SAVED_BY_ARK = "ARK saved the world and closed."   # closed from inside the game (DoExit), with a save at the end
DELETED_ON_WEB = "This world was deleted on sharever.app. Its saves stay on this PC, but the website can’t run it anymore."
STOP_UNCONFIRMED = "Stopped, but the last save couldn’t be confirmed. Your earlier saves are safe."
EMERGENCY_STOPPED = "Your world was stopped without saving. Anything since the last save may be lost."


HOST_ERRORS = (OSError, ValueError, TypeError, KeyError, psutil.Error, CredentialStorageError,
               PrepareError, ObservationError, subprocess.SubprocessError)


def deleted_note(world):
    return Path(world.install) / "worlds" / world.key / "deleted.json"


def utc_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def remove_world_folder(world):
    """Delete the world's own save folder (server/ShooterGame/Saved/Sharever-<key>) and nothing else.

    Refuses links and junctions anywhere inside. Returns False when some files could not be removed.
    """
    import os
    import shutil
    directory = world.directory
    if directory.name != world.slot or directory.parent != world.server / "ShooterGame/Saved":
        raise PrepareError("Refusing to delete a folder outside the world.")
    if not directory.exists():
        return True
    for base, folders, files in os.walk(directory):
        for name in folders + files:
            path = Path(base) / name
            if path.is_symlink() or os.path.isjunction(path):
                raise PrepareError("The world folder contains a link. Its files need to be reviewed first.")
    if directory.is_symlink() or os.path.isjunction(directory):
        raise PrepareError("The world folder is a link. Its files need to be reviewed first.")
    shutil.rmtree(directory, ignore_errors=True)
    return not directory.exists()


def mods_named(observed, expected):
    """True when the mods ARK names fit the world's list. With many mods ARK's answer holds only the first ones
    (4 of 16 on 23 Dec), so the start of the list is enough; none, another mod or another order is not."""
    if observed is None:
        return False
    observed, expected = tuple(observed), tuple(expected)
    return observed == expected or bool(observed) and observed == expected[:len(observed)]


class ArkHosting:
    """Single worker-owned state machine. Closing it never kills the game."""

    def __init__(self, path, publish, *, protection=None):
        self.path = path
        self.publish = publish
        self.protection = protection or _LocalDPAPI()
        self.access = WorldAccess(Path(path).parent / ACCESS_FILE, self.protection)
        self.worlds = {}
        self.run = None
        self.child = None
        self.last = ""
        self.saved_stop = False
        self.storage_available = True
        self.protection_ok = False
        self.protection_checked = -60.0
        self.evidence = Evidence()
        self.build_note = ""
        self._observed_process = None
        self._sampled_process = None
        self._fence_lock = Lock()
        self._retired_epochs = {}
        self._web_deleted = {}        # world id -> when sharever.app deleted it; saves stay, commands don't
        self.next_auto_save = None
        self._autosave_seen = None   # (stamp, monotonic) of a save ARK wrote on its own
        self._snapshot_stamp = None  # stamp of the newest snapshot taken by this process
        # Crash protection (see PROTECTED_SAVE_SECONDS): ARK's part of the last 3 confirmed saves, whether anyone
        # played since the last one, when the world last became empty, the switch as last read, the logged interval.
        self._save_times = deque(maxlen=3)
        self._played = False
        self._empty = None           # (monotonic since, the one save after leaving was tried)
        self._protection = None      # (world key, on, monotonic read)
        self._interval = ()
        # (run nonce, names) from the latest player list the world's watch asked ARK for: who was online at a
        # timed or manual save, for its copy's "players". Names never go to the log.
        self._online = None
        self.save_notice = ""
        self.console_visible = False  # the player asked to see ARK's own server console
        self._reach = {}
        self._reach_checked = None
        self.startup = StartupHistory(Path(path).parent / "startup-times.json")
        self._expected = {}        # install -> Estimate, cached until the next measured start
        self._timed_nonce = None   # the run this process launched and has not timed yet
        self._stall = None         # the loading watchdog's last sign of progress (see _stalled)
        self._unthrottled = None   # the run nonce whose process was opted out of power throttling
        self.on_launch = None      # gets launch_report(...) after each ARK launch, for the Connect log
        self.window_shown = lambda: False   # this PC's choice: ARK's window shown instead of hidden
        self._window = (None, False)        # (run nonce, shown) as that run was started
        self._silent = None        # (run nonce, since) a pre-0.4.8 run hasn't answered (see _silent_since)
        self._list_logged = None
        self._other_map = False   # the server list port names another map: never this world
        self._mods_logged = None   # (run nonce, the mods ARK named, whether they fit): logged once per answer
        self._rcon_wait = None     # (run nonce, since) while ARK is up but its save controls don't answer yet
        # The last start refused because ARK's save looked damaged (world_saves.SuspectSave), for the UI to ask
        # whether to start from the newest good copy. HostingJobs takes it (take_suspect_save).
        self.suspect_save = None

    def mark_web_deleted(self, worlds):
        """Note worlds deleted on sharever.app. Returns True when one is new."""
        with self._fence_lock:
            new = set(worlds) - set(self._web_deleted)
            self._web_deleted.update(worlds)
            return bool(new)

    def web_deleted(self, world_id):
        with self._fence_lock:
            return world_id in self._web_deleted

    def mark_superseded(self, worlds):
        with self._fence_lock:
            for world, epoch in worlds.items():
                self._retired_epochs[world] = max(epoch, self._retired_epochs.get(world, 0))

    def _superseded(self, scope):
        with self._fence_lock:
            return scope is not None and scope.epoch <= self._retired_epochs.get(scope.world_id, 0)

    def _epoch_retired(self, world_id, epoch):
        """True when ``world_id`` was superseded at ``epoch`` or later (it moved to another host)."""
        with self._fence_lock:
            return epoch <= self._retired_epochs.get(world_id, 0)

    def _resources(self, running):
        """CPU share and resident memory of the owned server process, or (None, None)."""
        process = self._observed_process if running else None
        if process is None:
            self._sampled_process = None
            return None, None
        try:
            # psutil measures CPU between two calls on the same Process object;
            # the first sample after a (re)start is therefore unknown.
            if self._sampled_process is None or self._sampled_process.pid != process.pid:
                self._sampled_process = process
                process.cpu_percent(None)
                cpu = None
            else:
                cpu = self._sampled_process.cpu_percent(None)
                cpu = round(cpu / (psutil.cpu_count() or 1), 1) if isinstance(cpu, (int, float)) else None
            memory = process.memory_info().rss
            return cpu, memory if type(memory) is int else None
        except (psutil.Error, OSError, AttributeError, TypeError, ValueError):
            # Resource figures are informational; they never affect readiness.
            return None, None

    def _emit(self, phase, running=False, *, query=None, message="", studio_mods=None, reachability=None):
        run = self.run
        current = self.worlds.get(run.world) if run is not None else None
        cpu, memory = self._resources(running is True)
        self.evidence = Evidence(
            phase=phase, process_running=running, world=current.key if current else None,
            # The map ARK was started with until ARK names it itself (0.4.8: "Unknown map" while loading).
            map=query.map if query else (current.map if current else None),
            players=query.players if query else None,
            query_verified=query is not None, local_port=run.ports.game if run and query else None,
            observed_at=time.time(), saved_at=run.saved_at if run else None, message=message,
            studio_mods=studio_mods, local_query_port=run.ports.query if run and query else None,
            join_target=(JoinTarget(run.world, run.session, current.map, run.ports.game, run.ports.query,
                                    note=self.build_note)
                         if run and current and query and phase in (Phase.READY, Phase.PLAYING) else None),
            server_cpu_percent=cpu, server_memory_bytes=memory,
            reachability=dict(reachability or {}),
            started_at=run.started if run else None,
            expected_start=(self._expected_start(current)
                            if current and phase in (Phase.STARTING, Phase.RUNNING) else None),
            loading=bool(run is not None and run.ready is False and phase not in (Phase.READY, Phase.PLAYING)),
            save_seconds=self._save_times[-1] if self._save_times else None,
        )
        self.publish(self.evidence)

    def _expected_start(self, world):
        if world.install not in self._expected:
            self._expected[world.install] = self.startup.expected(world.install)
        estimate = self._expected[world.install]
        if world.studio:
            estimate = estimate.with_mods(len(world_mods(world.install, str(uuid.UUID(hex=world.key)))))
        return estimate

    def note_web_world(self, install, scope, map_id, title):
        """List a world sharever.app is preparing on this PC before its first start ("Not started yet").

        Adds nothing when the world is already here, the map is unknown or the record can't be written.
        """
        key = uuid.UUID(scope.world_id).hex
        if (not self.storage_available or key in self.worlds or map_id not in MAPS or len(self.worlds) >= 64
                or self._superseded(scope) or self.web_deleted(scope.world_id)):
            return False
        title = title if isinstance(title, str) and 1 <= len(title) <= 64 else "Sharever world"
        self.worlds[key] = World(key, map_id, title, str(Path(install).absolute()), studio=True)
        try:
            self._write(run=self.run, last=self.last)
        except BaseException:
            self.worlds.pop(key, None)
            raise
        return True

    def _write(self, *, run, last=""):
        write_record(self.path, {"version": 1, "worlds": [asdict(world) for world in self.worlds.values()],
                                 "run": asdict(run) if run else None, "last": last})
        self.run, self.last = run, last

    def restore(self):
        try:
            document = read_record(self.path, {"version": 1, "worlds": [], "run": None, "last": ""})
            if document["version"] != 1 or not isinstance(document["worlds"], list) or len(document["worlds"]) > 64:
                raise ValueError
            worlds = [World.read(record) for record in document["worlds"]]
            self.worlds = {world.key: world for world in worlds}
            run = Run.read(document["run"]) if document["run"] is not None else None
            if (len(worlds) != len(self.worlds) or run is not None and (
                    run.world not in self.worlds or self.worlds[run.world].studio != (run.studio_scope is not None)
                    or (run.studio_scope is not None
                        and self.worlds[run.world].managed_epoch not in (None, run.studio_scope.epoch)))):
                raise ValueError
            last = document["last"]
            if type(last) is not str:
                raise ValueError
            last = last[:600]   # a long note is only a note: it once made the whole record unreadable
            if run is None and passing_note(last):
                # A note about a server that is gone (it closed, was ended or stopped starting) is for the
                # session it happened in, never a "Needs attention" that outlives a restart (0.4.8).
                last = ""
            self.run, self.last = run, last
        except HOST_ERRORS:
            self.storage_available = False
            self._emit(Phase.ATTENTION, None, message="Couldn’t read your hosting info. Check that Connect can use your user folder, then start again.")
            return
        self.observe()

    def _need_idle(self):
        if not self.storage_available or self.run is not None:
            raise PrepareError("Your world is busy saving, starting or stopping. Try again in a moment.")

    def _process(self, run, world):
        try:
            return owned_process(world.executable, run.arguments(world, self._password(run), self._server_password(run)),
                                 run.pid, run.created)
        except psutil.NoSuchProcess:
            return None

    def _safe_firewall(self, world, ports, force=False):
        now = time.monotonic()
        if force or now - self.protection_checked >= 15:
            self.protection_ok = firewall.protected(world.executable, ports)
            self.protection_checked = now
        return self.protection_ok

    def start(self, install, world_key=None, map_name="TheIsland", *, manual=(), allow_steam_family_sharing=None):
        self._need_idle()
        if not windows_supported():
            raise PrepareError("Hosting needs Windows 10 or 11, 64-bit.")
        if world_key is None:
            if map_name not in MAPS or len(self.worlds) >= 64:
                raise PrepareError("Pick one of the built-in ARK maps to start a world.")
            install = Path(install).absolute()
            label = MAPS[map_name][0]
            taken = {world.title for world in self.worlds.values()}
            title = label
            index = 2
            while title in taken:
                title = f"{label} {index}"
                index += 1
            world = World(uuid.uuid4().hex, map_name, title, str(install),
                          allow_steam_family_sharing=allow_steam_family_sharing is not False)
            self.access.set(world.key, NEW_LOCAL_WORLD)   # co-op defaults; the player can change them
        else:
            world = self.worlds.get(world_key)
            if world is None or world.studio:
                raise PrepareError("Couldn’t find that world on this PC.")
            if allow_steam_family_sharing is not None:
                world = replace(world, allow_steam_family_sharing=allow_steam_family_sharing is not False)
        self._emit(Phase.STARTING, message="Checking the game files and firewall…")
        self.saved_stop = False
        # Check ownership before creating even the per-install lock file.
        install = Path(world.install)
        executable = check_install(install, world.map, manual=manual)
        with install_lock(install):
            executable = check_install(install, world.map, manual=manual)
            if uses_executable(executable):
                raise PrepareError("An ARK server is already running from these server files. Stop it first, then "
                                   "start this world.")
            if world_key is not None:
                self._check_save(world)
            # Finish an interrupted Studio apply, then put this world's own INIs on disk.
            StudioEngine(install)._recover_config()
            WorldConfigs(install).activate(local_owner(world.key))
            self.build_note = build_note(install, manual=manual)
            self._launch(world, executable)
        self.observe()

    def start_studio(self, install, scope, payload, title, *, guard=lambda: None):
        """Start only from the caller's authorized, current Studio command scope."""
        self._need_idle()
        if self._superseded(scope):
            raise PrepareError("This PC’s copy of your Studio world is out of date.")
        if self.web_deleted(scope.world_id):
            raise PrepareError(DELETED_ON_WEB)
        request = Start.parse(scope, payload)
        if not windows_supported() or not isinstance(title, str) or not 1 <= len(title) <= 64:
            raise PrepareError("To start a Studio world, this PC must pass the hosting checks and the world needs a name.")
        install = Path(install)
        check_install(install, request.preparation.map_id)
        key = uuid.UUID(scope.world_id).hex
        world = self.worlds.get(key)
        if world is None:
            if len(self.worlds) >= 64:
                raise PrepareError("This PC already holds as many worlds as it can. Delete a world you don’t need, "
                                   "then try again.")
            world = World(key, request.preparation.map_id, title, str(install), studio=True, managed_epoch=scope.epoch)
        elif (not world.studio or world.map != request.preparation.map_id or Path(world.install) != install
              or world.managed_epoch not in (None, scope.epoch)):
            raise PrepareError("This save belongs to a different world, map or install.")
        elif world.managed_epoch is None:
            # Received through a host handover: its first start here sets the new host epoch.
            world = replace(world, managed_epoch=scope.epoch)
        if title != "Sharever world" and world.title != title:
            world = replace(world, title=title)  # the site's current name for this world
        with install_lock(install):
            executable = check_install(install, world.map)
            if uses_executable(executable):
                raise PrepareError("An ARK server is already running from these server files. Stop it first, then "
                                   "try again.")
            self._check_save(world)
            from . import travel
            if travel.prove(self.worlds.get(key) or world):   # the first start after a takeover: files are the save
                travel.ini_check(install, scope.world_id)      # and the settings match the last host's (Diagnostics)
            WorldConfigs(install).activate(STUDIO)
            engine = StudioEngine(install)
            engine.restore_applied(request, locked=True)   # ARK's own rewrite never fails a start (code S10)
            engine.require_start(request)
            self.build_note = build_note(install)
            guard()
            from . import mod_saves
            try:
                mod_saves.put_back(self.worlds.get(key) or world)   # its mods' own settings saves (SpyGlass)
            except OSError:
                logging.getLogger("sharever_connect.ark_hosting").warning("A mod settings save wasn't put back")
            self._emit(Phase.STARTING, message="Checking your world’s settings…")
            self._launch(world, executable, studio=request, guard=guard)
        self.observe()

    def _check_save(self, world):
        """Before a start: refuse (world_saves.SuspectSave) when ARK's live save looks damaged next to the
        world's newest good copy. A world with no copies never waits here."""
        self.suspect_save = None
        found = world_saves.check_live(world)
        if found is None:
            return
        code, good = found
        logging.getLogger("sharever_connect.ark_hosting").warning("Start: the save looks damaged (code %s)", code)
        error = world_saves.SuspectSave(world.key, good.seq, good.created_at, code, studio=world.studio)
        self.suspect_save = error
        raise error

    def _launch(self, world, executable, *, studio=None, guard=lambda: None):
        self.console_visible = False
        self.next_auto_save, self._autosave_seen, self.save_notice = None, None, ""
        self._reach, self._reach_checked = {}, None
        if studio is not None:
            if self._superseded(studio.preparation.scope):
                raise PrepareError("This PC’s copy of your Studio world is out of date.")
            StudioEngine(Path(world.install)).require_applied(studio)
        previous = self.worlds.get(world.key)
        # A web world listed before its first start ("Not started yet") has no folder yet either.
        new = previous is None or (previous.studio and previous.managed_epoch is None
                                   and not previous.has_verified_save and not world.directory.exists())
        if world.session_name is None:
            world = replace(world, session_name=session_name(world.title, world.key))
        if new:
            own_world_directory(world, allow_create=True)
        existing = save_stamp(world)
        if world.has_verified_save and current_map_file(world, existing) is None:
            raise PrepareError("Your world’s last save is missing. Restore it before starting.")
        check_disk(world, existing)
        # Who may join, read before any port or firewall rule is touched.
        try:
            access = self.access.get(world.key)
        except ValueError as error:
            raise PrepareError(str(error)) from None
        if access.needs_password and not access.password:
            raise PrepareError(NEEDS_PASSWORD)
        reserve, game, query, rcon = take_ports()
        with reserve:
            # One Windows prompt at most: allow this run's UDP game/query ports,
            # block the control port from other machines, drop legacy rules.
            firewall.ensure_rules(executable, Ports(game, query, rcon))
            guard()
            self.protection_checked, self.protection_ok = time.monotonic(), True
            password = secrets.token_hex(24)
            protected_key = b64encode(self.protection.protect(password.encode("ascii"))).decode("ascii")
            server_key = (b64encode(self.protection.protect(access.password.encode("ascii"))).decode("ascii")
                          if access.password else None)
            run = Run(world.key, uuid.uuid4().hex, Ports(game, query, rcon), time.time(), protected_key,
                      studio_scope=studio.preparation.scope if studio else None,
                      flags=studio.flags if studio else (), mods=studio.preparation.active_mods if studio else (),
                      session_name=world.session_name, server_key=server_key,
                      max_players=web_max_players(world) if studio else access.max_players,
                      web_players=studio is not None, log=True, ready=False, console=True)
            if studio is None:
                edit_server_settings(world.server, {
                    "ServerAdminPassword": None,
                    "AllowSharedConnections": "True" if world.allow_steam_family_sharing else None,
                    # Local worlds run without Workshop mods; Studio worlds keep theirs in their own INIs.
                    "ActiveMods": None,
                    **play_settings(access),
                }, settings_version=5 if world.allow_steam_family_sharing else None)
            if not access.password:
                # ARK writes the password of a run into the settings file all worlds here share, and uses it for
                # the next world that has none: "Password: Off", and ARK asked for one (23 Dec).
                self._drop_old_password(world)
            self.worlds[world.key] = world
            try:
                self._write(run=run)
                self._timed_nonce = run.nonce
            except BaseException:
                if new:
                    self.worlds.pop(world.key)
                else:
                    self.worlds[world.key] = previous
                raise
        # The intent is durable before execution. If Connect exits here, only
        # a process with exactly these per-run arguments can be recovered.
        try:
            # ARK gets a console of its own (as when started by hand), hidden; or, on a PC set to show it
            # (Settings, or the stuck start's offer), a normal visible window that doesn't take the focus.
            # 0.4.9: minimized was easy to miss on the taskbar ("the setting doesn't work").
            shown = self._shown_now(run)
            window_mode = subprocess.STARTUPINFO()
            window_mode.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            window_mode.wShowWindow = SW_SHOWNOACTIVATE if shown else subprocess.SW_HIDE
            guard()
            # Shown: ARK keeps its console's own input and output, so its window prints the log as when started
            # by hand (0.4.9: DEVNULL handles left the shown window empty). Connect reads the server log file,
            # never the console. Hidden: nothing to show, so no handles at all.
            quiet = {} if shown else {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                                      "stderr": subprocess.DEVNULL}
            self.child = subprocess.Popen([str(executable), *run.arguments(world, password, access.password)],
                                          cwd=executable.parent, creationflags=LAUNCH_FLAGS, startupinfo=window_mode,
                                          **quiet)
        except (OSError, PrepareError):
            self._write(run=None, last="Windows couldn’t start the ARK server. Restart your PC and try again. If it "
                                       "keeps happening, open "
                                       "Help & more → Diagnostics.")
            raise
        opted, raised = unthrottle(self.child.pid)   # before ARK starts loading, not only at the first check
        self._report_launch(run.arguments(world, password, access.password), opted, raised, shown)
        try:
            actual = psutil.Process(self.child.pid)
            self._write(run=replace(run, pid=actual.pid, created=actual.create_time()))
        except (psutil.Error, OSError):
            # Keep the durable intent. Reattachment will look for the exact command.
            pass

    def _drop_old_password(self, world):
        settings = world.server / "ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini"
        found = file_password(settings)
        if not found:
            return
        log = logging.getLogger("sharever_connect.ark_hosting")
        if self.access.knows(found):
            log.info("Another world's password was still in the server's settings file: removed before the start")
        else:
            # Not one of Connect's: maybe written by hand, so the file is kept as it was.
            shutil.copyfile(settings, settings.with_name("GameUserSettings.before-password-removed.ini"))
            log.warning("A server password Connect didn't set was in the server's settings file: removed before the "
                        "start, a copy of the file is next to it")
        edit_server_settings(world.server, {"ServerPassword": None})

    def _query(self, world, run, process):
        self._other_map = False
        if not sockets_owned(process, run.ports):
            return None
        try:
            result = query_game(run.ports.query)
        except (OSError, ObservationError):
            return None
        expected_session = result.session.partition(" - (v")[0]
        self._other_map = result.map.casefold() != world.map.casefold()
        if self._other_map or expected_session != run.session:
            return None
        if self._process(run, world) is None:
            return None
        return result

    def check_join_target(self, target):
        run = self.run
        if (run is None or run.world != target.world or run.session != target.session
                or run.exit_requested or self._superseded(run.studio_scope)):
            return JoinStage.WORLD_CHANGED
        if (self.evidence.join_target != target or self.evidence.observed_at is None
                or not 0 <= time.time() - self.evidence.observed_at <= 12):
            return JoinStage.SERVER_NOT_READY
        world = self.worlds[run.world]
        if not self._safe_firewall(world, run.ports, force=True):
            return JoinStage.FIREWALL_UNVERIFIED
        process = self._process(run, world)
        if process is None or self._superseded(run.studio_scope):
            return JoinStage.WORLD_CHANGED
        if not sockets_owned(process, run.ports):
            return JoinStage.SOCKETS_UNVERIFIED
        if self._controls(run, world) is None:   # they answer only for this run's own password
            return JoinStage.SERVER_NOT_READY if self._query(world, run, process) else JoinStage.QUERY_UNVERIFIED
        return None   # which mods ARK names is a note on the page (observe), never a reason to refuse a join

    def joined_account(self, target, steam_account):
        if (steam_account is None or self.evidence.join_target != target or not self.evidence.players
                or self.run is None or self._superseded(self.run.studio_scope)):
            return False
        return self._command(self.run, self.worlds[target.world], LocalOperation.PLAYERS,
                             refresh_firewall=False, steam_account=steam_account)

    def observe(self):
        if not self.storage_available:
            return
        run = self.run
        if run is None:
            self._emit(Phase.CRASHED if self.last else Phase.STOPPED,
                       message=self.last or (STOP_SAVED if self.saved_stop else ""))
            return
        world = self.worlds[run.world]
        try:
            if self._superseded(run.studio_scope):
                self._retire(world, run)
                return
            process = self._process(run, world)
            self._observed_process = process
            if process is None:
                code = self.child.poll() if self.child is not None else None
                if code is not None:
                    self.child = None
                if run.pid is None and 0 <= time.time() - run.started < 12:
                    self._emit(Phase.STARTING, None, message="Waiting for the server to start…")
                    return
                saved = self._saved_on_exit(world, run) if code == 0 and not run.exit_requested else None
                if saved is not None:
                    # Closed from inside the game with a save at the end (exit 0, a complete save written
                    # after the last copy): a clean stop, kept as the final save like Save and stop's.
                    ended_log("H05", "ARK saved and closed on its own", run)
                    self._write(run=None)
                    self.saved_stop = True
                    self._snapshot(self.worlds[world.key], "pre-stop", saved)
                    self._emit(Phase.STOPPED, message=SAVED_BY_ARK + (" " + self.save_notice if self.save_notice
                                                                      else ""))
                    return
                late = self._saved_on_exit(world, run) if run.exit_requested and code in (0, None) else None
                if late is not None:
                    # Save and stop, and ARK needed longer to close than Connect waited: the final save counts.
                    ended_log("H05", "ARK closed after a long Save and stop", run)
                    self._write(run=None)
                    self.saved_stop = True
                    self._snapshot(self.worlds[world.key], "pre-stop", late)
                    self._emit(Phase.STOPPED, message=STOP_SAVED + (" " + self.save_notice if self.save_notice else ""))
                    return
                message = ("Your last save was confirmed, but the server didn’t close cleanly."
                           if run.exit_requested else CLOSED_UNEXPECTEDLY)
                ended_log("H05", "ARK closed on its own" + ("" if run.exit_requested else
                          f" (it had {'answered' if run.ready else 'not answered yet'})"), run)
                self._write(run=None, last=message)
                self._emit(Phase.CRASHED, message=message)
                return
            if run.pid is None:
                run = replace(run, pid=process.pid, created=process.create_time())
                self._write(run=run)
            if self._unthrottled != run.nonce:
                # Once per run, also for a run found after Connect restarted (0.4.8: a laptop on battery
                # with its screen off loaded a world at ~1% CPU).
                self._unthrottled = run.nonce
                unthrottle(process.pid)
            if not self.console_visible and not self._shown(run):
                hide_server_console(process, world.slot)
            if not self._safe_firewall(world, run.ports):
                # Windows can refresh firewall policy while a world is running.
                # Never leave a process with RCON enabled on an unprotected host.
                if not self._safe_firewall(world, run.ports, force=True):
                    self._containment_lost(world, run)
                return
            if run.exit_requested:
                self._emit(Phase.ATTENTION, True, message="Your world is taking a while to stop. You can try Save and stop again.")
                return
            query, playing = self._query(world, run, process), None
            if query is None and not self._other_map:
                # No usable answer on the server list port, but the save controls answer, and those only do once
                # the world has loaded: it is running. Without this it stayed "loading" until it was ended.
                playing = self._controls(run, world)
                if playing is not None:
                    query = GameQuery(run.session, world.map, int(playing))
                    self._log_silent_list(run)
            if query is not None:
                self._silent = None
                try:
                    if playing is None:
                        playing = self._command(run, world, LocalOperation.PLAYERS, refresh_firewall=False)
                except HOST_ERRORS:
                    # ARK answers the server list some seconds before its save controls (RCON): a normal
                    # wait right after starting. Only a wait past RCON_GRACE_S is worth the user's attention.
                    waiting = self._rcon_wait if self._rcon_wait and self._rcon_wait[0] == run.nonce else None
                    if waiting is None:
                        waiting = self._rcon_wait = (run.nonce, time.monotonic())
                    if time.monotonic() - waiting[1] < RCON_GRACE_S:
                        if self._pausing(run):
                            return
                        self._emit(Phase.RUNNING, True, message=RCON_WAIT)
                    else:
                        if run.ready is not True:   # None: started by 0.4.6, which didn't note it
                            # The world is loaded and people may be playing: from now on Save and stop, never
                            # Cancel start, which ends the server without a save.
                            self._write(run=replace(run, ready=True), last=self.last)
                        self._emit(Phase.ATTENTION, True, query=replace(query, players=None), message=RCON_STUCK)
                    return
                self._rcon_wait = None
                names = getattr(playing, "names", None)
                self._online = (run.nonce, tuple(names)) if isinstance(names, tuple) else None
                playing = int(playing) if isinstance(playing, int) else playing   # the count only from here
                query = replace(query, players=min(query.players, playing))
                observation, note = None, ""
                if run.studio_scope is not None:
                    try:
                        observed = query_mod_rules(run.ports.query)
                    except (OSError, ObservationError):
                        observed = None
                    known = mods_named(observed, run.mods)
                    self._log_mods(run, observed, known)
                    # 23 Dec: this was "Needs attention" for good, with no Save and stop, because ARK named 4 of
                    # 16 mods. The server and its save controls answer, so the world is up either way.
                    observation = RuntimeMods(run.studio_scope, True, run.mods if known else observed or ())
                    note = "" if known or observed is None else MODS_DIFFER
                if run.ready is not True:   # None: started by 0.4.6, and from here on it never counts as loading
                    run = replace(run, ready=True)
                    self._write(run=run, last=self.last)
                self._stall = self._silent = None
                if self._timed_nonce == run.nonce:
                    # Only runs started by this process are timed; recovered runs began earlier.
                    self._timed_nonce = None
                    self.startup.record(world.install, time.time() - run.started)
                    self._expected.pop(world.install, None)
                self._emit(Phase.PLAYING if query.players else Phase.READY, True, query=query, studio_mods=observation,
                           message=self.save_notice or note, reachability=self._reachability(run))
                self._automatic(run, world, query.players)
            elif run.ready is True and self._silent_since(run) < RCON_GRACE_S and self._pausing(run):
                return
            elif run.ready is True and self._silent_since(run) >= RCON_GRACE_S:
                self._emit(Phase.ATTENTION, True, message=WORLD_SILENT)   # with Save and stop and End server
                return
            elif run.ready is False and self._stalled(run, world, process):
                self._stop_loading(world, run, process, stalled_text(process_windows(process.pid)))
            elif run.ready is None and self._silent_since(run) >= STALL_SECONDS:
                # A server started before 0.4.8 that hasn't answered since Connect started: it never loaded
                # (a stuck start survives a Connect update). From now on it is "loading": the watchdog and
                # Stop starting apply, never to a world that answers.
                self._write(run=replace(run, ready=False), last=self.last)
                self._emit(Phase.RUNNING, True, message=slow_load_text())
            elif time.time() - run.started >= max(240, 1.5 * self._expected_start(world).high):
                # A slow load is still a start under way, not a problem: the step stays "Starting", no red
                # "Needs attention" (0.4.9 laptop, 8 GB). The note says why and what helps; a load that
                # really stalls is stopped by _stalled with its own words.
                self._emit(Phase.RUNNING, True, message=slow_load_text())
            else:
                self._emit(Phase.RUNNING, True, message="ARK is loading your world…")
            if run.ready is not True:
                self._log_memory(run)
        except HOST_ERRORS:
            self._emit(Phase.ATTENTION, None, message="Couldn’t check the server. Your world files are safe and can be recovered.")

    def _pausing(self, run):
        """A world that was up doesn't answer for a moment (ARK stands still while it saves): it stays as it was,
        never back to "Starting". False when this Connect hasn't seen it up yet."""
        seen = self.evidence
        if seen.phase not in (Phase.READY, Phase.PLAYING) or seen.join_target is None:
            return False
        self._emit(seen.phase, True, query=GameQuery(run.session, self.worlds[run.world].map, seen.players or 0),
                   studio_mods=seen.studio_mods, message=seen.message, reachability=seen.reachability)
        return True

    def _controls(self, run, world):
        """The players the save controls name, None while they don't answer (the world still loads)."""
        try:
            playing = self._command(run, world, LocalOperation.PLAYERS, refresh_firewall=False)
        except HOST_ERRORS:
            return None
        return playing if isinstance(playing, int) else None

    def _listed(self, world, run, process):
        try:
            return self._query(world, run, process) is not None
        except HOST_ERRORS:
            return False

    def _log_silent_list(self, run):
        if self._list_logged != run.nonce:
            self._list_logged = run.nonce
            logging.getLogger("sharever_connect.ark_hosting").warning(
                "The server list port gives no usable answer, but the save controls do: the world is running")

    def _log_mods(self, run, observed, known):
        """Once per run and answer: how many of the world's mods ARK named (counts only)."""
        seen = (run.nonce, observed, known)
        if self._mods_logged != seen:
            self._mods_logged = seen
            logging.getLogger("sharever_connect.ark_hosting").info(
                "Mods: ARK named %s of %d (%s)", "none" if observed is None else len(observed), len(run.mods),
                "matches" if known else "no answer" if observed is None else "differs")

    def _log_memory(self, run, every=60):
        """While a world loads: this PC's free memory at the start and every minute (events.jsonl)."""
        now = time.monotonic()
        last = getattr(self, "_memory_logged", None)
        if last is not None and last[0] == run.started and now - last[1] < every:
            return
        self._memory_logged = (run.started, now)
        known = memory_gib()
        if known is not None:
            logging.getLogger("sharever_connect.ark_hosting").info("Loading the world: %.1f GB of %.0f GB memory free, %d s since start", known[1], known[0],
                     int(time.time() - run.started))

    def _reachability(self, run):
        """LAN/Tailscale A2S answers, refreshed at most every REACH_SECONDS (loopback already answered)."""
        now = time.monotonic()
        if self._reach_checked is None or now - self._reach_checked >= REACH_SECONDS:
            self._reach_checked = now
            try:
                self._reach = probe_reachability(run.ports.query, run.session, loopback_ok=True)
            except (OSError, ValueError):
                self._reach = {"loopback": "ok", "lan": "unknown", "tailscale": "unknown"}
        return self._reach

    def _retire(self, world, run):
        process = self._process(run, world)
        if process is None and run.pid is None and 0 <= time.time() - run.started < 12:
            return False
        forked = False
        if process is not None:
            # What was played here since the last save isn't lost: it is saved and kept as a "fork" on this PC
            # only (never shared or started), then the server stops (0.4.8).
            try:
                _, stamp = self._save(run, world, lambda: None)
                self._snapshot(self.worlds.get(world.key, world), "fork", stamp)
                forked = True
            except Exception:   # noqa: BLE001  the old server must stop whatever happens
                logging.getLogger("sharever_connect.ark_hosting").warning("A fork save couldn’t be kept")
            ended_log("H04", "sharever.app moved this world to another host (it was released here), so Connect "
                             "stopped the copy here", run)
            process.kill()
            process.wait(15)
        self._write(run=None)
        if self.child is not None:
            self.child.poll()
            self.child = None
        self._emit(Phase.STOPPED, message="Your world moved to another PC. " + (
            "What was played here since is kept on this PC as a separate save (Details)." if forked
            else "The old copy here was stopped without a new save."))
        return True

    def confirm_superseded_stopped(self, worlds):
        if not self.storage_available:
            return ()
        keys = []
        for world, epoch in worlds.items():
            active = self.run
            if active and active.studio_scope and active.studio_scope.world_id == world:
                if active.studio_scope.epoch > epoch:
                    continue
                if not self._retire(self.worlds[active.world], active):
                    continue
            keys.append(world)
        return tuple(keys)

    def _containment_lost(self, world, run):
        process = self._process(run, world)
        if process is not None:
            ended_log("H06", "Windows Firewall settings for this world changed", run)
            process.kill()
            process.wait(15)
        self._write(run=None, last="Windows Firewall settings for this world changed, so Connect stopped the server. Check your firewall and your last save before starting again.")
        self._emit(Phase.CRASHED, message=self.last)

    def _command(self, run, world, operation, *, refresh_firewall=True, steam_account=None):
        if not self._safe_firewall(world, run.ports, force=refresh_firewall):
            raise PrepareError("Windows Firewall is off for this world. Turn it back on, then try again.")
        process = self._process(run, world)
        if process is None or not sockets_owned(process, run.ports, require_rcon=True):
            raise PrepareError("The server isn’t answering Connect yet. Try again in a minute.")
        password = self._password(run)
        if isinstance(operation, AdminCommand):
            return execute_admin(run.ports.rcon, password, operation)
        if steam_account is not None:
            return execute_local(run.ports.rcon, password, operation, steam_account=steam_account)
        return execute_local(run.ports.rcon, password, operation)

    def admin(self, scope, command):
        """Run one web admin command (ark_local_protocol.AdminCommand) on the running Studio world of
        ``scope``. The caller has checked the claim. Returns the player list for PLAYERS."""
        run = self.run
        world = self.worlds.get(run.world) if run is not None else None
        active = run.studio_scope if run is not None else None
        if (world is None or active is None or active.world_id != scope.world_id or active.epoch != scope.epoch
                or run.exit_requested or self._superseded(active)):
            raise PrepareError("This world is not running on this PC.")
        return self._command(run, world, command)

    def local_admin(self, command):
        """Run one admin command (AdminCommand) from Connect's own Players card on the world running
        here, web world or not. Returns the player list for PLAYERS."""
        run = self.run
        world = self.worlds.get(run.world) if run is not None else None
        if world is None or run.exit_requested or (run.studio_scope is not None and self._superseded(run.studio_scope)):
            raise PrepareError("No world is running on this PC.")
        return self._command(run, world, command)

    def _server_password(self, run):
        if run.server_key is None:
            return ""
        password = self.protection.unprotect(b64decode(run.server_key, validate=True)).decode("ascii")
        if not valid_password(password):
            raise CredentialStorageError
        return password

    def _password(self, run):
        password = self.protection.unprotect(b64decode(run.protected_key, validate=True)).decode("ascii")
        if len(password) != 48 or any(key not in "0123456789abcdef" for key in password):
            raise CredentialStorageError
        return password

    def _save(self, run, world, guard=lambda: None):
        """Ask ARK to save and return (run, stamp) only once the save is proven on disk.

        Proof: ARK acknowledged SaveWorld over the local control channel, the
        map file then changed, every earlier save file is still present, and
        the files stayed unchanged for SAVE_STABLE_SECONDS.
        """
        self._emit(Phase.SAVING, True)
        before = save_stamp(world)
        check_disk(world, before)
        retained = {name.casefold() for name, *_ in before}
        guard()
        if self._superseded(run.studio_scope):
            raise PrepareError("This PC’s copy of your Studio world is out of date.")
        sent = time.monotonic()   # SaveWorld goes out: ARK's part of the save is from here to the first change
        try:
            self._command(run, world, LocalOperation.SAVE)
        except NoReply:
            # Sent, but no answer: the files say whether it was saved.
            logging.getLogger("sharever_connect.ark_hosting").warning("ARK gave no answer to a save: checking the files")
        last, since, changed = None, 0.0, None
        deadline = time.monotonic() + SAVE_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self._process(run, world) is None:
                raise PrepareError("The server closed before the save could be checked.")
            try:
                current = save_stamp(world)
            except (OSError, PrepareError):
                current = None
            if current is None or current == before:
                last = None
            elif current != last:
                last, since = current, time.monotonic()
                changed = since if changed is None else changed
            elif time.monotonic() - since >= SAVE_STABLE_SECONDS:
                old_map = current_map_file(world, before)
                new_map = current_map_file(world, current)
                if new_map is not None and new_map != old_map and retained.issubset(
                        name.casefold() for name, *_ in current):
                    run = replace(run, saved_at=time.time())
                    self.worlds[world.key] = replace(world, has_verified_save=True)
                    try:
                        self._write(run=run)
                    except BaseException:
                        self.worlds[world.key] = world
                        raise
                    self.next_auto_save = time.monotonic() + AUTO_SAVE_SECONDS
                    # Measured to the map's first change, not to the proof: the 3 s stability wait is Connect's.
                    self._save_times.append(max(0.0, changed - sent))
                    self._played = False
                    return run, current
            time.sleep(0.35)
        raise PrepareError("ARK didn’t confirm a full save. Your world is still running. Check free space and try Save again.")

    def _saved_on_exit(self, world, run):
        """The save stamp ARK wrote as it closed by itself, or None: a complete save written after the run
        began and after the newest copy Connect kept (no save at the end means play since then is lost)."""
        try:
            stamp = save_stamp(world)
            entry = current_map_file(world, stamp)
            newest = world_saves.snapshots(world)
        except (OSError, PrepareError):
            return None
        # The world file decides: ARK writes players' own files all the time, that is no save of the world.
        if entry is None or entry[2] / 1e9 < run.started or (newest and newest[-1].same_map(entry)):
            return None
        return stamp

    def _players_now(self, run):
        """The names of the players online in ``run`` from the latest player list (no new question to ARK), or
        None when unknown."""
        online = self._online
        return online[1] if online is not None and run is not None and online[0] == run.nonce else None

    def _snapshot(self, world, reason, stamp):
        """Keep a verified copy of a confirmed save. A failure never undoes the save itself. A timed or manual
        save notes who was online then (the latest player list, see _players_now)."""
        players = self._players_now(self.run) if reason in ("automatic", "manual") else None
        try:
            snapshot, created = world_saves.take(world, reason, server_build=server_build(world.install),
                                                 stamp=stamp, players=players)
            if reason == "pre-stop" and not created and snapshot.reason != reason:
                # These very files were copied already (e.g. as an automatic save): that copy is the save the
                # world stopped with, so it says so (replication sends finalSave only for "pre-stop").
                world_saves.relabel(world, snapshot, reason)
        except (*HOST_ERRORS, PrepareError) as error:
            self.save_notice = ("Your world was saved, but Connect couldn’t keep a backup copy. "
                                + (str(error) if isinstance(error, PrepareError) else "Check free space."))
            return False
        self._snapshot_stamp, self.save_notice = stamp, ""
        from . import mod_saves
        mod_saves.keep(world)   # mods' own settings saves go with the world (never fails the save)
        return True

    def crash_protection(self, key, now=None):
        """The world's Crash protection switch (world_access), read at most once a minute: on when unreadable."""
        now = time.monotonic() if now is None else now
        cached = self._protection
        if cached is None or cached[0] != key or not 0 <= now - cached[2] < 60:
            try:
                on = self.access.get(key).crash_protection is not False
            except ValueError:
                on = True
            self._protection = cached = (key, on, now)
        return cached[1]

    def _timed_save_due(self, world, players, now):
        """True when a timed save is due. ``players``: who is online, None when unknown (counted as playing).

        Crash protection off: every AUTO_SAVE_SECONDS, as always. On: every PROTECTED_SAVE_SECONDS while people
        play (AUTO_SAVE_SECONDS while saves are slow); with nobody playing only one save, LEFT_SAVE_SECONDS after
        the last player left, when they played since the last save."""
        protected = self.crash_protection(world.key, now)
        if protected and players == 0:
            if self._empty is None:
                self._empty = (now, False)
            self._log_interval(None)
            if not self._played:
                self.next_auto_save = now + AUTO_SAVE_SECONDS   # nothing changed: the next one counts from now
                return False
            if self._empty[1] or now - self._empty[0] < LEFT_SAVE_SECONDS:
                return False
            self._empty = (self._empty[0], True)   # tried once; ARK's own autosave still runs
            return True
        self._empty = None
        if players != 0:
            self._played = True
        slow = bool(self._save_times) and sum(self._save_times) / len(self._save_times) > SLOW_SAVE_SECONDS
        interval = min(AUTO_SAVE_SECONDS, PROTECTED_SAVE_SECONDS if protected and not slow else AUTO_SAVE_SECONDS)
        self._log_interval(interval)
        return now >= self.next_auto_save - AUTO_SAVE_SECONDS + interval

    def _log_interval(self, interval):
        if interval != self._interval:
            self._interval = interval
            log = logging.getLogger("sharever_connect.ark_hosting")
            if interval is None:
                log.info("Crash protection: no timed saves while nobody plays")
            else:
                log.info("Timed saves every %d s", interval)

    def _automatic(self, run, world, players=None):
        """Timed SaveWorld (see _timed_save_due), and a copy of each save ARK makes on its own."""
        now = time.monotonic()
        if self.next_auto_save is None:
            self.next_auto_save = now + AUTO_SAVE_SECONDS
        if self._timed_save_due(world, players, now):
            self.next_auto_save = now + AUTO_SAVE_SECONDS
            log, began = logging.getLogger("sharever_connect.ark_hosting"), time.perf_counter()
            try:
                _, stamp = self._save(run, world)
            except HOST_ERRORS as error:
                self.save_notice = "An automatic save couldn’t be confirmed. Press Save to try again."
                log.warning("Timed save not confirmed after %.0f s (%s)", time.perf_counter() - began,
                            type(error).__name__)
            else:
                kept = self._snapshot(world, "automatic", stamp)
                log.info("Timed save done in %.0f s, %s", time.perf_counter() - began,
                         "copy kept" if kept else "but no copy could be kept")
            return
        try:
            stamp = save_stamp(world)
        except (OSError, PrepareError):
            self._autosave_seen = None
            return
        entry = current_map_file(world, stamp)
        if stamp == self._snapshot_stamp or entry is None:
            return
        # ARK writes a player's own file every minute or so. A copy holds the whole world, so only a new world
        # file makes one; player files are in every timed save and in the final one.
        if self._snapshot_stamp is not None and entry == current_map_file(world, self._snapshot_stamp):
            self._autosave_seen = None
            return
        seen = self._autosave_seen
        if seen is None or seen[0] != stamp:
            self._autosave_seen = (stamp, now)
        elif now - seen[1] >= SAVE_STABLE_SECONDS:
            self._autosave_seen = None
            if self._snapshot(world, "autosave", stamp) and not world.has_verified_save:
                self.worlds[world.key] = replace(world, has_verified_save=True)
                self._write(run=self.run)

    def save(self, *, stop=False, guard=lambda: None):
        run = self.run
        if run is None:
            raise PrepareError("No world is running here to save.")
        world = self.worlds[run.world]
        run, stamp = self._save(run, world, guard)
        if stop:
            self._exit(run, world, stamp, guard)
        else:
            self._snapshot(self.worlds[world.key], "manual", stamp)
            self.observe()

    def _exit(self, run, world, confirmed, guard=lambda: None):
        process = self._process(run, world)
        if process is None:
            raise PrepareError("The server closed after saving, but Connect couldn’t confirm it shut down cleanly.")
        guard()
        run = replace(run, exit_requested=True)
        self._write(run=run)
        self._emit(Phase.STOPPING, True)
        try:
            with watch_exit(process) as wait:
                guard()
                self._command(run, world, LocalOperation.EXIT)
                code = wait(EXIT_TIMEOUT_SECONDS)
        except PrepareCancelled:
            self._write(run=replace(run, exit_requested=False))
            self.observe()
            raise
        except psutil.TimeoutExpired as error:
            raise PrepareError("ARK hasn’t stopped yet. Your save is safe. Try Save and stop again.") from error
        if self.child is not None:
            self.child.poll()
            self.child = None
        if code != 0:
            # The save was confirmed before ARK was asked to close: when the files still hold it, it is the
            # world's final save all the same (finalSave), only the close wasn't clean.
            try:
                final = save_stamp(world)
            except (OSError, PrepareError):
                final = None
            if final is not None and current_map_file(world, final) == current_map_file(world, confirmed):
                self._snapshot(self.worlds[world.key], "pre-stop", final)
            self._write(run=None, last="Your save is safe, but ARK didn’t close cleanly.")
            self._emit(Phase.CRASHED, message=self.last)
            return
        # The process is gone, so the files are final. They must still hold the
        # confirmed save (or a newer complete one ARK wrote while exiting).
        try:
            final = save_stamp(world)
        except (OSError, PrepareError):
            final = None
        final_map = current_map_file(world, final) if final is not None else None
        confirmed_map = current_map_file(world, confirmed)
        if final_map is None or (final_map != confirmed_map and final_map[2] < confirmed_map[2]):
            self._write(run=None, last=STOP_UNCONFIRMED)
            self._emit(Phase.CRASHED, message=STOP_UNCONFIRMED)
            return
        self._write(run=None)
        self.saved_stop = True
        self._snapshot(self.worlds[world.key], "pre-stop", final)
        self._emit(Phase.STOPPED, message=STOP_SAVED + (" " + self.save_notice if self.save_notice else ""))

    def show_console(self, show=True):
        """Bring the running server's own console window forward, or hide it again."""
        run = self.run
        world = self.worlds.get(run.world) if run is not None else None
        process = self._process(run, world) if world is not None else None
        if process is None:
            raise PrepareError("No world is running here.")
        found = server_console(process, world.slot, show)
        self.console_visible = bool(show and found)
        if show and not found:
            raise PrepareError(f"This server has no console window. It runs in the background: Task Manager "
                               f"shows it as {SERVER_PROCESS}.")
        return found

    def server_log(self, limit=SERVER_LOG_BYTES):
        """The end of ARK's own log for the world running (or last run) here, passwords hidden.
        "" when ARK hasn't written one yet."""
        run = self.run
        world = self.worlds.get(run.world) if run is not None else None
        if world is None:
            raise PrepareError("No world is running here.")
        if not run.log:
            raise PrepareError("This server was started by an older Connect, without a log. The next start "
                               "writes one.")
        return read_server_log(Path(world.server), run.started, limit)

    def _stalled(self, run, world, process, now=None):
        """True when ARK has made no progress loading for STALL_SECONDS: its log didn't grow, it used
        under STALL_CPU of one core, its memory didn't grow by STALL_MEMORY, it read or wrote under STALL_DISK
        and it caused under STALL_FAULTS page faults. A PC short of memory loads slowly, mostly from disk and
        the page file: that is progress, and such a load is never ended (0.4.9)."""
        now = time.monotonic() if now is None else now
        try:
            cpu = sum(process.cpu_times()[:2])
            info = process.memory_info()
            memory = info.rss
        except (psutil.Error, OSError, AttributeError, TypeError):
            return False
        faults = getattr(info, "num_page_faults", 0)
        faults = faults if type(faults) is int else 0
        try:
            io = process.io_counters()
            disk = sum(value for value in (getattr(io, "read_bytes", 0), getattr(io, "write_bytes", 0),
                                           getattr(io, "other_bytes", 0)) if type(value) is int)
        except (psutil.Error, OSError, AttributeError, TypeError):
            disk = 0
        log = server_log_size(Path(world.server), run.started) if run.log else 0
        stall = self._stall
        if stall is None or stall["nonce"] != run.nonce:
            self._stall = {"nonce": run.nonce, "since": now, "cpu": cpu, "memory": memory, "log": log,
                           "disk": disk, "faults": faults}
            return False
        if (log != stall["log"] or memory > stall["memory"] + STALL_MEMORY
                or cpu - stall["cpu"] > STALL_CPU * (now - stall["since"])
                or disk - stall.get("disk", 0) > STALL_DISK or faults - stall.get("faults", 0) > STALL_FAULTS):
            self._stall = {"nonce": run.nonce, "since": now, "cpu": cpu, "memory": max(memory, stall["memory"]),
                           "log": log, "disk": disk, "faults": faults}
            return False
        return now - stall["since"] >= STALL_SECONDS

    def _silent_since(self, run, now=None):
        """Seconds since this Connect first saw ``run`` without an answer (reset by any answer)."""
        now = time.monotonic() if now is None else now
        if self._silent is None or self._silent[0] != run.nonce:
            self._silent = (run.nonce, now)
        return now - self._silent[1]

    def _stop_loading(self, world, run, process, message):
        """End a start that never loaded the world: nobody played and ARK saved nothing, so its last save
        stays exactly as it was. Never for a world that answered once (that one gets Save and stop).

        ARK can't save or quit by RCON before the world has loaded, and there is nothing loaded to save, so
        ending the process is the safe stop here."""
        ended_log("H01" if message.startswith(STALLED[:40]) else "H02" if message == LOAD_STOPPED else "H03",
                  "start ended before the world loaded: " + message[:120], run)
        process.kill()
        try:
            process.wait(15)
        except (psutil.Error, OSError):
            pass
        self._stall = None
        self._write(run=None, last=message)
        self._emit(Phase.CRASHED, message=message)

    def stop_loading(self):
        """Stop starting: the player's own stop while the world still loads."""
        run = self.run
        if run is None:
            return
        world = self.worlds[run.world]
        if run.ready is not False:
            raise PrepareError(LOADED)
        process = self._process(run, world)
        if process is None:
            self._write(run=None, last=LOAD_STOPPED)
            self._emit(Phase.STOPPED, message=LOAD_STOPPED)
            return
        # Any answer means it finished loading since the last look, and people may be playing.
        if self._controls(run, world) is not None or self._listed(world, run, process):
            self._write(run=replace(run, ready=True), last=self.last)
            raise PrepareError(LOADED)
        self._stop_loading(world, run, process, LOAD_STOPPED)

    def cancel_start(self):
        """The player cancelled a start: end it while the world loads, but save and stop a world that finished
        loading in the meantime. A loaded world never ends without a save here. True when it was saved."""
        try:
            self.stop_loading()
        except PrepareError:
            if self.run is None or self.run.ready is not True:
                raise
            self.save(stop=True)
            return True
        return False

    def _shown_now(self, run):
        try:
            shown = bool(self.window_shown())
        except Exception:   # noqa: BLE001 - unreadable preferences: hidden
            shown = False
        self._window = (run.nonce, shown)
        return shown

    def _shown(self, run):
        """True when this run's ARK window is to stay as started (shown), not hidden."""
        nonce, shown = self._window
        return shown if nonce == run.nonce else self._shown_now(run)

    def quiet_start(self, now=None):
        """True when a hidden start has made no progress (log, CPU, memory: see _stalled) for QUIET_START:
        the stuck card then offers to start again with the server window shown (0.4.8 laptop)."""
        run, stall = self.run, self._stall
        if run is None or run.ready is not False or self._shown(run) or stall is None or stall["nonce"] != run.nonce:
            return False
        return (now if now is not None else time.monotonic()) - stall["since"] >= QUIET_START

    def _report_launch(self, arguments, opted, raised, shown=False):
        if self.on_launch is None:
            return
        try:
            self.on_launch(launch_report(arguments, opted, raised, shown))
        except Exception:   # noqa: BLE001 - the log never stops a start
            logging.getLogger("sharever_connect.ark_hosting").warning("The launch couldn’t be logged")

    def dismiss_note(self):
        """Dismiss: the player has read why the last server ended; nothing runs, so back to Stopped."""
        if self.run is not None or not self.last:
            return
        self._write(run=None, last="")
        self._emit(Phase.STOPPED)

    def emergency_stop(self):
        run = self.run
        if run is None:
            raise PrepareError("No world is running here to stop.")
        process = self._process(run, self.worlds[run.world])
        if process is None:
            self.observe()
            return
        ended_log("H07", "emergency stop pressed on this PC", run)
        process.kill()
        process.wait(15)
        self._write(run=None, last=EMERGENCY_STOPPED)
        self._emit(Phase.CRASHED, message=self.last)

    def snapshots(self, world_key):
        """Verified saved copies of a local world, newest first."""
        world = self.worlds.get(world_key)
        if world is None:
            raise PrepareError("Couldn’t find that world on this PC.")
        return list(reversed(world_saves.snapshots(world)))

    def tidy_backups(self, world_key):
        """Clean up old backups of one world: keeps the newest copy, the newest of each kind and the newest few
        automatic ones. Returns the bytes freed. Safe while the world runs (the save folder isn't touched)."""
        world = self.worlds.get(world_key)
        if world is None:
            raise PrepareError("Couldn’t find that world on this PC.")
        with install_lock(Path(world.install)):
            freed = world_saves.tidy(world)
        logging.getLogger("sharever_connect.ark_hosting").info("Clean up old backups: %d MB freed (code B10)", freed // 1024**2)
        return freed

    def restore_snapshot(self, world_key, seq):
        """Put a saved copy back. Only while no world runs; the current save is kept first."""
        self._need_idle()
        world = self.worlds.get(world_key)
        if world is None or world.studio:
            raise PrepareError("Couldn’t find that world on this PC.")
        install = Path(world.install)
        with install_lock(install):
            if uses_executable(world.executable):
                raise PrepareError("Stop your world before restoring a backup.")
            own_world_directory(world, allow_create=False)
            world_saves.restore(world, seq, server_build=server_build(install))
            self.worlds[world.key] = replace(world, has_verified_save=True)
            self._write(run=None, last="")
        self.saved_stop = False
        self._emit(Phase.STOPPED, message=f"Restored backup #{seq}. Start your world to play it.")

    def restore_damaged(self, world_key, seq):
        """Start from the newest good copy: put copy ``seq`` back over a save that looks damaged (local and web
        worlds). Only while no world runs. The damaged files are kept first as a held "pre-restore" copy, so
        they are never shared."""
        self._need_idle()
        world = self.worlds.get(world_key)
        if world is None:
            raise PrepareError("Couldn’t find that world on this PC.")
        chosen = next((item for item in world_saves.snapshots(world) if item.seq == seq), None)
        if chosen is None or chosen.held:
            raise PrepareError("That saved copy could not be found.")
        install = Path(world.install)
        with install_lock(install):
            if uses_executable(world.executable):
                raise PrepareError("Stop your world before restoring a backup.")
            own_world_directory(world, allow_create=False)
            world_saves.restore(world, seq, server_build=server_build(install), hold_before=True)
            self.worlds[world.key] = replace(world, has_verified_save=True)
            self._write(run=None, last="")
        self.suspect_save = None
        self.saved_stop = False
        logging.getLogger("sharever_connect.ark_hosting").info("Start: the newest good copy was put back (code D0)")
        self._emit(Phase.STOPPED, message="")

    def go_back(self, world_key, seq):
        """Go back to an earlier save (Backups' "Go back to this save"): put copy ``seq`` back, local and web
        worlds (the UI offers it to a web world's owner only). Only while no world runs here. The current save is
        kept first as a "pre-restore" copy; then the save gone back to is kept again as the newest copy
        ("go-back"), so its seq is above every copy and it, not the undone save, is what is shared next."""
        self._need_idle()
        world = self.worlds.get(world_key)
        if world is None:
            raise PrepareError("Couldn’t find that world on this PC.")
        chosen = next((item for item in world_saves.snapshots(world) if item.seq == seq), None)
        if chosen is None or chosen.held:
            raise PrepareError("That saved copy could not be found.")
        install = Path(world.install)
        with install_lock(install):
            if uses_executable(world.executable):
                raise PrepareError("Stop your world before going back to an earlier save.")
            own_world_directory(world, allow_create=False)
            world_saves.restore(world, seq, server_build=server_build(install))
            notice = ""
            try:
                world_saves.take(world, "go-back", server_build=server_build(install), held=False)
            except (OSError, PrepareError):
                logging.getLogger("sharever_connect.ark_hosting").warning(
                    "Go back: the save gone back to couldn't be kept again as the newest copy (code B14)",
                    exc_info=True)
                notice = " Press Save once it runs, so this save is the newest copy."
            self.worlds[world.key] = replace(world, has_verified_save=True)
            self._write(run=None, last="")
        self.suspect_save = None
        self.saved_stop = False
        logging.getLogger("sharever_connect.ark_hosting").info("Go back: an earlier save was put back (code B13)")
        self._emit(Phase.STOPPED, message="Went back to an earlier save. Start your world to play it." + notice)

    def set_held(self, world_key, seq, held):
        """Hold a copy, or clear its hold ("It's fine, share it"): only its manifest's flag changes."""
        world = self.worlds.get(world_key)
        if world is None:
            raise PrepareError("Couldn’t find that world on this PC.")
        with install_lock(Path(world.install)):
            changed = world_saves.set_held(world, seq, held)
        logging.getLogger("sharever_connect.ark_hosting").info("World saves: a copy was %s (code D%d)",
                                                               "held" if held else "cleared", 6 if held else 7)
        return changed

    def delete_world(self, world_key):
        """Remove a stopped world from this PC. Its saves are first kept as a verified "pre-delete"
        snapshot, and a deleted.json note beside the snapshots lets restore_deleted bring it back."""
        self._need_idle()
        world = self.worlds.get(world_key)
        if world is None:
            raise PrepareError("Couldn’t find that world on this PC.")
        install = Path(world.install)
        with install_lock(install):
            if uses_executable(world.executable):
                raise PrepareError("Stop your world before deleting it.")
            kept = None
            directory = world.directory
            if directory.exists():
                own_world_directory(world, allow_create=False)
                stamp = save_stamp(world)
                if current_map_file(world, stamp) is not None:
                    kept, _ = world_saves.take(world, "pre-delete", server_build=server_build(install),
                                               stamp=stamp, thin=False)
            note = deleted_note(world)
            note.parent.mkdir(parents=True, exist_ok=True)
            write_record(note, {"version": 1, "world": asdict(world), "deleted_at": utc_now(),
                                "seq": kept.seq if kept else None})
            self.worlds.pop(world.key)
            try:
                self._write(run=None, last="")
            except BaseException:
                self.worlds[world.key] = world
                note.unlink(missing_ok=True)
                raise
            removed = remove_world_folder(world)
            if world.studio:   # its last known good mod versions are ordinary old versions now
                from .host_updates import forget_world
                forget_world(install, str(uuid.UUID(hex=world.key)))
        self.saved_stop = False
        self._emit(Phase.STOPPED, message=f"Deleted {world.title}. Its backup is kept on this PC."
                   + ("" if removed else " Some of its files were in use and stay until Connect starts again."))

    def deleted_worlds(self, installs):
        """Worlds deleted from this PC that can still come back, newest first: (World, deleted_at, seq)."""
        import os
        from .server_preparation import _check_path, _plain
        found = []
        for install in {str(Path(item)) for item in installs if item}:
            folder = Path(install) / "worlds"
            try:
                # The folder and everything above it are checked once here, not again for every world in it
                # (this runs on the UI thread: that was 30-50 ms of stat calls in the middle of a motion).
                _check_path(folder)
                with os.scandir(folder) as listing:
                    entries = [entry for entry in listing][:256] if folder.is_dir() else []
            except (OSError, PrepareError):
                continue
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False) or not _plain(entry.stat(follow_symlinks=False)):
                        continue
                    record = Path(entry.path) / "deleted.json"
                    try:
                        info = record.lstat()
                    except FileNotFoundError:
                        continue   # most worlds: not deleted
                    if not _plain(info):
                        raise PrepareError("A deleted world's note is a shortcut.")
                    note = read_record(record, checked=True)
                    if not isinstance(note, dict) or note.get("version") != 1:
                        continue
                    world = World.read(note["world"])
                    seq, at = note.get("seq"), note.get("deleted_at")
                    if (world.key != entry.name or Path(world.install) != Path(install) or world.key in self.worlds
                            or seq is not None and type(seq) is not int or not isinstance(at, str) or len(at) > 40):
                        continue
                    found.append((world, at, seq))
                except (OSError, ValueError, TypeError, KeyError, PrepareError):
                    continue
        return sorted(found, key=lambda item: item[1], reverse=True)

    def restore_deleted(self, install, world_key):
        """Bring a deleted world back from its pre-delete snapshot. Only while no world runs."""
        self._need_idle()
        if world_key in self.worlds:
            raise PrepareError("That world is already on this PC.")
        if len(self.worlds) >= 64:
            raise PrepareError("This PC already holds as many worlds as it can. Delete a world you don’t need, then "
                               "try again.")
        match = [item for item in self.deleted_worlds([install]) if item[0].key == world_key]
        if not match:
            raise PrepareError("Couldn’t find that deleted world on this PC.")
        world, _, seq = match[0]
        with install_lock(Path(world.install)):
            own_world_directory(world, allow_create=True)
            restored = False
            if seq is not None and any(item.seq == seq for item in world_saves.snapshots(world)):
                world_saves.restore(world, seq, server_build=server_build(Path(world.install)), kept=None)
                restored = True
            self.worlds[world.key] = replace(world, has_verified_save=restored)
            try:
                self._write(run=self.run, last=self.last)
            except BaseException:
                self.worlds.pop(world.key)
                raise
            deleted_note(world).unlink(missing_ok=True)
        self._emit(Phase.STOPPED, message=f"{world.title} is back. Start it to play.")

    def purge_deleted(self, install, world_key):
        """Delete a deleted world's backups from this PC for good: its whole worlds/<key> folder.
        Only for a world on the Recently deleted list, and never through a link."""
        import os
        import shutil
        self._need_idle()
        match = [item for item in self.deleted_worlds([install]) if item[0].key == world_key]
        if not match or world_key in self.worlds:
            raise PrepareError("Couldn’t find that deleted world on this PC.")
        world = match[0][0]
        folder = deleted_note(world).parent
        if folder.parent != Path(world.install) / "worlds" or folder.name != world.key:
            raise PrepareError("Refusing to delete a folder outside the world.")
        with install_lock(Path(world.install)):
            for base, folders, files in os.walk(folder):
                for name in folders + files:
                    path = Path(base) / name
                    if path.is_symlink() or os.path.isjunction(path):
                        raise PrepareError("The world’s backups contain a link. Its files need to be reviewed first.")
            if folder.is_symlink() or os.path.isjunction(folder):
                raise PrepareError("The world’s backups folder is a link. Its files need to be reviewed first.")
            shutil.rmtree(folder, ignore_errors=True)
            if folder.exists():
                raise PrepareError("Some of its backup files are in use. Try again after restarting Connect.")
        self._emit(Phase.STOPPED, message=f"Deleted {world.title} and its backups from this PC for good.")

    # Host handover -------------------------------------------------------------------------------
    def export_handover(self, world_key, folder, *, world_id, host_epoch):
        """Pack the world's newest verified save into one handover package (world_handoff).

        The world must not be running and its host epoch must not have been superseded. When the
        files on disk are newer than the newest snapshot (it was never copied), a copy is taken first.
        Returns the verified world_handoff.Package.
        """
        world = self.worlds.get(world_key)
        if world is None:
            raise PrepareError("Couldn’t find that world on this PC.")
        if self.run is not None and self.run.world == world_key:
            raise PrepareError("Stop your world with Save and stop before it moves to another PC.")
        if self._epoch_retired(str(uuid.UUID(hex=world_key)), host_epoch):
            raise PrepareError("This world already moved to another PC.")
        if world.studio and world.managed_epoch not in (None, host_epoch):
            raise PrepareError("This PC isn’t the current host of that world.")
        own_world_directory(world, allow_create=False)
        stamp = save_stamp(world)
        if current_map_file(world, stamp) is None:
            raise PrepareError("This world has no save yet.")
        snapshot, _ = world_saves.take(world, "manual", server_build=server_build(world.install), stamp=stamp)
        if save_stamp(world) != stamp:
            raise PrepareError("The world changed while Connect packed it. Stop it and try again.")
        return world_handoff.export_package(world, snapshot, folder, world_id=world_id, host_epoch=host_epoch,
                                            play=self.travelling(world_key), secret=self.travelling_secret(world_key),
                                            mods=self.travelling_mods(world_key),
                                            ini_lines=self.travelling_ini(world_key))

    def travelling(self, key):
        """The world's settings for a package. Unreadable: say it has a password, so the next host asks."""
        try:
            return travelling(self.access.get(key))
        except ValueError:
            return {"maxPlayers": None, "pve": None, "gamma": None, "damage": None, "passwordProtected": True}

    def travelling_mods(self, key):
        """The mods (Workshop id, version) this PC last prepared for the world, for its package, or None."""
        world = self.worlds.get(key)
        if world is None or not world.studio:
            return None
        from . import travel
        return travel.world_mods(world.install, str(uuid.UUID(hex=key)))

    def travelling_ini(self, key):
        """The mod sections and per-class rows last applied for the world, for its package (a cross-check the
        next host compares; sharever.app stays the source), or None. Lines sharever.app never sent are logged:
        they stay on this PC."""
        world = self.worlds.get(key)
        if world is None or not world.studio:
            return None
        from . import travel
        world_id = str(uuid.UUID(hex=key))
        lines, _owned = travel.applied_lines(world.install, world_id)
        kept = travel.local_only(world.install, world_id)
        if kept:
            logging.getLogger("sharever_connect.ark_hosting").warning(
                "%d INI line(s) on this PC aren't from sharever.app and won't move with the world", len(kept))
        return lines

    def travelling_secret(self, key):
        """The server password for a package (world_access.secret), or None (none set, or unreadable)."""
        try:
            return secret(self.access.get(key))
        except ValueError:
            return None

    def import_handover(self, install, package, *, key=None, latest=False):
        """Make a verified handover package this PC's copy of the world (world_handoff.install_package).

        ``package`` comes from world_handoff.read_package. ``key`` imports it as another world (a
        copy on the same PC, used by the end-to-end check); normally the package's own world.
        A Studio world keeps no host epoch until its first start here (start_studio sets it).
        Returns the World.

        ``latest``: sharever.app names this package the world's latest save. Then it is never refused as
        stale: when this PC's files already are exactly that save (e.g. this PC made it as host), they
        are adopted as they are; otherwise the package goes in and the files here stay as a backup.
        """
        if not self.storage_available:
            raise PrepareError("Connect couldn’t read its hosting records on this PC. Restart Connect and try "
                               "again.")
        key = key or package.key
        if self.run is not None and self.run.world == key:
            raise PrepareError("That world is running on this PC.")
        if not latest and self._epoch_retired(package.world_id, package.host_epoch) and key == package.key:
            raise world_handoff.HandoffError("This PC already has a newer version of that world.")
        previous = self.worlds.get(key)
        if previous is not None:
            if previous.studio != package.studio or previous.map != package.map:
                raise world_handoff.HandoffError("This PC already has a different world with the same ID. Nothing "
                                                 "was changed.")
            if latest and previous.studio:
                adopted = self._adopt(previous, package)
                if adopted is not None:
                    return adopted
            if (not latest and previous.studio and previous.managed_epoch is not None
                    and previous.managed_epoch >= package.host_epoch):
                raise world_handoff.StaleHandoff("This PC already has the same or a newer save of this world.")
            world = replace(previous, managed_epoch=None if previous.studio else previous.managed_epoch,
                            session_name=package.session_name or previous.session_name,
                            allow_steam_family_sharing=package.allow_shared_connections)
        else:
            if len(self.worlds) >= 64:
                raise PrepareError("This PC already holds as many worlds as it can. Delete a world you don’t need, "
                                   "then try again.")
            world = World(key, package.map, package.title, str(Path(install).absolute()),
                          allow_steam_family_sharing=package.allow_shared_connections, studio=package.studio,
                          session_name=package.session_name)
        install = Path(world.install)
        with install_lock(install):
            if self.run is not None and self.run.world == key:
                raise PrepareError("That world is running on this PC.")
            own_world_directory(world, allow_create=previous is None)
            world_handoff.install_package(world, package, server_build=server_build(install), latest=latest)
            from . import travel
            travel.arrived(install, package, local_build=server_build(install))   # mods and build that came with it
            if package.access is not None:
                restore_access(world, package.access)
            if package.play is not None:
                try:
                    mine = self.access.get(key)
                except ValueError:
                    mine = Access()        # unreadable here: a protected world waits for its password
                self.access.set(key, arrived(mine, package.play, getattr(package, "secret", None)))
            self.worlds[key] = replace(world, has_verified_save=True)
            try:
                self._write(run=self.run, last=self.last)
            except BaseException:
                if previous is None:
                    self.worlds.pop(key)
                else:
                    self.worlds[key] = previous
                raise
        return self.worlds[key]

    def _adopt(self, previous, package):
        """Make this PC's own files of a Studio world (exactly ``package``) ready for a new host epoch.
        Returns the World, or None when the files differ from the package."""
        with install_lock(Path(previous.install)):
            if self.run is not None and self.run.world == previous.key:
                raise PrepareError("That world is running on this PC.")
            if not previous.directory.is_dir() or not world_handoff.holds(previous, package):
                return None
            world_handoff.log_adopt(previous, package)
            from . import travel
            travel.arrived(previous.install, package, local_build=server_build(previous.install))
            world = replace(previous, managed_epoch=None, has_verified_save=True,
                            session_name=package.session_name or previous.session_name)
            self.worlds[previous.key] = world
            try:
                self._write(run=self.run, last=self.last)
            except BaseException:
                self.worlds[previous.key] = previous
                raise
        return world

    def available_maps(self, install):
        server = Path(install) / "server"
        return tuple(key for key in MAPS if map_available(server, key))
