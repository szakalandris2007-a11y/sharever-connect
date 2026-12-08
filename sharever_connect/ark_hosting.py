"""Own one local ARK run and recover it across Connect restarts."""

import secrets
import subprocess
import time
import uuid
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
    AdminCommand, LocalOperation, ObservationError, execute_admin, execute_local, query_game, query_mod_rules,
)
from .ark_process import SERVER_PROCESS, hide_server_console, owned_process, server_console, sockets_owned, take_ports, uses_executable, watch_exit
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
                           WorldAccess, arrived, play_settings, secret, travelling, valid_password, valid_players)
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
            "-silent", "-nowrite", "-abslog=NUL",
        ]


def web_max_players(world):
    """The player limit sharever.app set for a web world, from its applied INI; None leaves ARK's own."""
    from .world_access import MAX_PLAYERS, ini_max_players

    players = ini_max_players(world_settings_text(world))
    return players if players is not None and MAX_PLAYERS[0] <= players <= MAX_PLAYERS[1] else None


class _LocalDPAPI(CurrentUserDPAPI):
    entropy = b"Sharever Connect ARK local control credential v1"


# Connect asks ARK for a save this often while a world runs (ARK's own autosave also counts).
AUTO_SAVE_SECONDS = 15 * 60
# A save counts only after the map file changed and then stayed unchanged this long.
SAVE_STABLE_SECONDS = 3.0
SAVE_TIMEOUT_SECONDS = 60
# How often LAN/Tailscale reachability is re-checked while a world is ready.
REACH_SECONDS = 15
EXIT_TIMEOUT_SECONDS = 60

RCON_GRACE_S = 90
RCON_WAIT = "Almost ready: the world is up and Connect is connecting to it so it can save. Usually under a minute."
RCON_STUCK = ("Your world is running, but Connect can’t reach it yet, so Save now won’t work. If this lasts "
              "more than a few minutes, choose Save and stop, then start the world again.")

STOP_SAVED = "World saved and stopped."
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
        self.save_notice = ""
        self.console_visible = False  # the player asked to see ARK's own server console
        self._reach = {}
        self._reach_checked = None
        self.startup = StartupHistory(Path(path).parent / "startup-times.json")
        self._expected = {}        # install -> Estimate, cached until the next measured start
        self._timed_nonce = None   # the run this process launched and has not timed yet
        self._rcon_wait = None     # (run nonce, since) while ARK is up but its save controls don't answer yet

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
            map=query.map if query else None, players=query.players if query else None,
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
            if type(last) is not str or len(last) > 250:
                raise ValueError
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
            WorldConfigs(install).activate(STUDIO)
            StudioEngine(install).require_start(request)
            self.build_note = build_note(install)
            guard()
            self._emit(Phase.STARTING, message="Checking your world’s settings…")
            self._launch(world, executable, studio=request, guard=guard)
        self.observe()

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
                      web_players=studio is not None)
            if studio is None:
                edit_server_settings(world.server, {
                    "ServerAdminPassword": None,
                    "AllowSharedConnections": "True" if world.allow_steam_family_sharing else None,
                    # Local worlds run without Workshop mods; Studio worlds keep theirs in their own INIs.
                    "ActiveMods": None,
                    **play_settings(access),
                }, settings_version=5 if world.allow_steam_family_sharing else None)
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
            window_mode = subprocess.STARTUPINFO()
            window_mode.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            window_mode.wShowWindow = subprocess.SW_HIDE
            guard()
            self.child = subprocess.Popen([str(executable), *run.arguments(world, password, access.password)],
                                          cwd=executable.parent,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                                          startupinfo=window_mode)
        except (OSError, PrepareError):
            self._write(run=None, last="Windows couldn’t start the ARK server. Restart your PC and try again. If it "
                                       "keeps happening, open "
                                       "Help & more → Diagnostics.")
            raise
        try:
            actual = psutil.Process(self.child.pid)
            self._write(run=replace(run, pid=actual.pid, created=actual.create_time()))
        except (psutil.Error, OSError):
            # Keep the durable intent. Reattachment will look for the exact command.
            pass

    def _query(self, world, run, process):
        if not sockets_owned(process, run.ports):
            return None
        try:
            result = query_game(run.ports.query)
        except (OSError, ObservationError):
            return None
        expected_session = result.session.partition(" - (v")[0]
        if result.map.casefold() != world.map.casefold() or expected_session != run.session:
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
        if self._query(world, run, process) is None:
            return (JoinStage.QUERY_UNVERIFIED if sockets_owned(process, run.ports)
                    else JoinStage.SOCKETS_UNVERIFIED)
        try:
            self._command(run, world, LocalOperation.PLAYERS, refresh_firewall=False)
        except HOST_ERRORS:
            return JoinStage.SERVER_NOT_READY
        if run.studio_scope is not None:
            try:
                if query_mod_rules(run.ports.query) != run.mods:
                    return JoinStage.CONTENT_UNVERIFIED
            except (OSError, ObservationError):
                return JoinStage.CONTENT_UNVERIFIED
        return None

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
                if self.child is not None and self.child.poll() is not None:
                    self.child = None
                if run.pid is None and 0 <= time.time() - run.started < 12:
                    self._emit(Phase.STARTING, None, message="Waiting for the server to start…")
                    return
                message = ("Your last save was confirmed, but the server didn’t close cleanly."
                           if run.exit_requested else "ARK closed unexpectedly. Your saves are safe.")
                self._write(run=None, last=message)
                self._emit(Phase.CRASHED, message=message)
                return
            if run.pid is None:
                run = replace(run, pid=process.pid, created=process.create_time())
                self._write(run=run)
            if not self.console_visible:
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
            query = self._query(world, run, process)
            if query is not None:
                try:
                    playing = self._command(run, world, LocalOperation.PLAYERS, refresh_firewall=False)
                except HOST_ERRORS:
                    # ARK answers the server list some seconds before its save controls (RCON): a normal
                    # wait right after starting. Only a wait past RCON_GRACE_S is worth the user's attention.
                    waiting = self._rcon_wait if self._rcon_wait and self._rcon_wait[0] == run.nonce else None
                    if waiting is None:
                        waiting = self._rcon_wait = (run.nonce, time.monotonic())
                    if time.monotonic() - waiting[1] < RCON_GRACE_S:
                        self._emit(Phase.RUNNING, True, message=RCON_WAIT)
                    else:
                        self._emit(Phase.ATTENTION, True, query=replace(query, players=None), message=RCON_STUCK)
                    return
                self._rcon_wait = None
                query = replace(query, players=min(query.players, playing))
                observation = None
                if run.studio_scope is not None:
                    try:
                        observed = query_mod_rules(run.ports.query)
                    except (OSError, ObservationError):
                        observed = None
                    if observed != run.mods:
                        self._emit(Phase.ATTENTION, True, query=query,
                                   message=("ARK is running, but Connect couldn’t check which mods it loaded. If "
                                            "friends can’t join, save and stop the world, then start it again."))
                        return
                    observation = RuntimeMods(run.studio_scope, True, observed)
                if self._timed_nonce == run.nonce:
                    # Only runs started by this process are timed; recovered runs began earlier.
                    self._timed_nonce = None
                    self.startup.record(world.install, time.time() - run.started)
                    self._expected.pop(world.install, None)
                self._emit(Phase.PLAYING if query.players else Phase.READY, True, query=query, studio_mods=observation,
                           message=self.save_notice, reachability=self._reachability(run))
                self._automatic(run, world)
            elif time.time() - run.started >= max(240, 1.5 * self._expected_start(world).high):
                self._emit(Phase.ATTENTION, True, message="ARK is running, but your world hasn’t answered yet. Big "
                                                          "maps can take a few minutes.")
            else:
                self._emit(Phase.RUNNING, True, message="ARK is loading your world…")
        except HOST_ERRORS:
            self._emit(Phase.ATTENTION, None, message="Couldn’t check the server. Your world files are safe and can be recovered.")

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
        if process is not None:
            process.kill()
            process.wait(15)
        self._write(run=None)
        if self.child is not None:
            self.child.poll()
            self.child = None
        self._emit(Phase.STOPPED, message="Your world moved to another PC. The old copy here was stopped without a new save.")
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
        self._command(run, world, LocalOperation.SAVE)
        last, since = None, 0.0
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
                    return run, current
            time.sleep(0.35)
        raise PrepareError("ARK didn’t confirm a full save. Your world is still running. Check free space and try Save again.")

    def _snapshot(self, world, reason, stamp):
        """Keep a verified copy of a confirmed save. A failure never undoes the save itself."""
        try:
            world_saves.take(world, reason, server_build=server_build(world.install), stamp=stamp)
        except (*HOST_ERRORS, PrepareError) as error:
            self.save_notice = ("Your world was saved, but Connect couldn’t keep a backup copy. "
                                + (str(error) if isinstance(error, PrepareError) else "Check free space."))
            return False
        self._snapshot_stamp, self.save_notice = stamp, ""
        return True

    def _automatic(self, run, world):
        """Timed SaveWorld every AUTO_SAVE_SECONDS, and a copy of each save ARK makes on its own."""
        now = time.monotonic()
        if self.next_auto_save is None:
            self.next_auto_save = now + AUTO_SAVE_SECONDS
        if now >= self.next_auto_save:
            self.next_auto_save = now + AUTO_SAVE_SECONDS
            try:
                _, stamp = self._save(run, world)
            except HOST_ERRORS:
                self.save_notice = "An automatic save couldn’t be confirmed. Press Save to try again."
            else:
                self._snapshot(world, "automatic", stamp)
            return
        try:
            stamp = save_stamp(world)
        except (OSError, PrepareError):
            self._autosave_seen = None
            return
        if stamp == self._snapshot_stamp or current_map_file(world, stamp) is None:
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

    def emergency_stop(self):
        run = self.run
        if run is None:
            raise PrepareError("No world is running here to stop.")
        process = self._process(run, self.worlds[run.world])
        if process is None:
            self.observe()
            return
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
        self.saved_stop = False
        self._emit(Phase.STOPPED, message=f"Deleted {world.title}. Its backup is kept on this PC."
                   + ("" if removed else " Some of its files were in use and stay until Connect starts again."))

    def deleted_worlds(self, installs):
        """Worlds deleted from this PC that can still come back, newest first: (World, deleted_at, seq)."""
        found = []
        for install in {str(Path(item)) for item in installs if item}:
            folder = Path(install) / "worlds"
            try:
                entries = list(folder.iterdir()) if folder.is_dir() else []
            except OSError:
                continue
            for entry in entries[:256]:
                try:
                    note = read_record(entry / "deleted.json")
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
                                            play=self.travelling(world_key), secret=self.travelling_secret(world_key))

    def travelling(self, key):
        """The world's settings for a package. Unreadable: say it has a password, so the next host asks."""
        try:
            return travelling(self.access.get(key))
        except ValueError:
            return {"maxPlayers": None, "pve": None, "gamma": None, "damage": None, "passwordProtected": True}

    def travelling_secret(self, key):
        """The server password for a package (world_access.secret), or None (none set, or unreadable)."""
        try:
            return secret(self.access.get(key))
        except ValueError:
            return None

    def import_handover(self, install, package, *, key=None):
        """Make a verified handover package this PC's copy of the world (world_handoff.install_package).

        ``package`` comes from world_handoff.read_package. ``key`` imports it as another world (a
        copy on the same PC, used by the end-to-end check); normally the package's own world.
        A Studio world keeps no host epoch until its first start here (start_studio sets it).
        Returns the World.
        """
        if not self.storage_available:
            raise PrepareError("Connect couldn’t read its hosting records on this PC. Restart Connect and try "
                               "again.")
        key = key or package.key
        if self.run is not None and self.run.world == key:
            raise PrepareError("That world is running on this PC.")
        if self._epoch_retired(package.world_id, package.host_epoch) and key == package.key:
            raise world_handoff.HandoffError("This PC already has a newer version of that world.")
        previous = self.worlds.get(key)
        if previous is not None:
            if previous.studio != package.studio or previous.map != package.map:
                raise world_handoff.HandoffError("This PC already has a different world with the same ID. Nothing "
                                                 "was changed.")
            if previous.studio and previous.managed_epoch is not None and previous.managed_epoch >= package.host_epoch:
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
            world_handoff.install_package(world, package, server_build=server_build(install))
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

    def available_maps(self, install):
        server = Path(install) / "server"
        return tuple(key for key in MAPS if map_available(server, key))
