"""Execute only scoped, typed commands through the local ARK engine."""

import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile

from .ark_hosting import DELETED_ON_WEB, HOST_ERRORS, Phase
from .ark_process import uses_executable
from .ark_local_protocol import AdminAction, AdminCommand, chat_message, steam_id
from .ark_studio import Start, StudioEngine
from .ark_studio_config import Configuration, Preparation, _identity, _ids, _keys
from .ark_worlds import check_install
from .device_protocol import validate
from .game_discovery import discover
from .preparation_io import PrepareCancelled, PrepareError, check_cancel
from .server_preparation import Progress, RECEIPT, install_lock, prepare_server
from .world_backup import backup_world
from .world_config import ADMINS, STUDIO, WorldConfigs, id_lines


@dataclass(frozen=True)
class Outcome:
    state: str | None
    detail: str
    report: dict | None = None


START_WAIT = (900, 2700)  # seconds a web start waits for ARK: at least 15 min, at most 45 min


def start_wait(host, key):
    """How long a web start waits for the world to answer. A first start with mods often takes
    10-20 minutes; giving up earlier left a running world as "needs review"."""
    try:
        expected = host._expected_start(host.worlds[key]).high
    except Exception:
        expected = 0
    return min(START_WAIT[1], max(START_WAIT[0], 2 * expected))


class UncertainOperation(Exception):
    pass


class Lease:
    def __init__(self, now=time.monotonic):
        self._now = now
        self._lock = threading.Lock()
        self._deadline = 0
        self._cancelled = False
        self._progress = Progress("Checking authorization")

    def renew(self, deadline):
        with self._lock:
            self._deadline = deadline

    def cancel(self):
        with self._lock:
            self._cancelled = True

    def is_set(self):
        with self._lock:
            return self._cancelled or self._now() >= self._deadline

    def progress(self, update):
        with self._lock:
            self._progress = update if isinstance(update, Progress) else Progress(update)

    def detail(self):
        return self.snapshot().stage

    def snapshot(self):
        with self._lock:
            return self._progress


def parse_payload(claim):
    kind, scope, data = claim.kind, claim.scope, claim.payload
    if kind == "world.prepare":
        return Preparation.parse(scope, data)
    if kind == "world.applyConfig":
        return Configuration.parse(scope, data)
    if kind == "world.start":
        return Start.parse(scope, data)
    if kind == "world.stop":
        if not _keys(data, ("saveFirst", "hostEpoch")) or data["saveFirst"] is not True:
            raise PrepareError("The stop command must save first.")
    elif kind in ("world.save", "world.backup"):
        if not _keys(data, ("game", "mapId", "hostEpoch")):
            raise PrepareError("Invalid local world command.")
        _identity(scope, data)
    elif kind in ADMIN_KINDS:
        return _admin_payload(kind, scope, data)
    else:
        raise PrepareError("Unsupported command.")
    if type(data["hostEpoch"]) is not int or data["hostEpoch"] != scope.epoch:
        raise PrepareError("The command has an invalid host epoch.")
    return data


ADMIN_KINDS = ("world.players", "world.kick", "world.ban", "world.unban", "world.broadcast", "world.admins")
ADMIN_LIMIT = 50
_ADMIN_ARGUMENT = {"world.kick": "steamId", "world.ban": "steamId", "world.unban": "steamId",
                   "world.broadcast": "message", "world.admins": "steamIds"}


@dataclass(frozen=True)
class AdminRequest:
    """A validated admin payload. Its repr carries no Steam ID or message."""
    kind: str
    command: AdminCommand | None = None
    admins: tuple = ()

    def __repr__(self):
        return f"AdminRequest({self.kind})"


def _admin_payload(kind, scope, data):
    argument = _ADMIN_ARGUMENT.get(kind)
    if not _keys(data, ("game", "mapId", "hostEpoch", *((argument,) if argument else ()))):
        raise PrepareError("Invalid admin command.")
    _identity(scope, data)
    try:
        if kind == "world.admins":
            ids = data["steamIds"]
            if not isinstance(ids, list) or len(ids) > ADMIN_LIMIT or len(set(map(str, ids))) != len(ids):
                raise ValueError
            return AdminRequest(kind, admins=tuple(steam_id(value) for value in ids))
        action = {"world.players": AdminAction.PLAYERS, "world.kick": AdminAction.KICK,
                  "world.ban": AdminAction.BAN, "world.unban": AdminAction.UNBAN,
                  "world.broadcast": AdminAction.BROADCAST}[kind]
        value = None if argument is None else (
            chat_message(data[argument]) if kind == "world.broadcast" else steam_id(data[argument]))
        return AdminRequest(kind, AdminCommand(action, value))
    except (ValueError, TypeError):
        # The reason names no Steam ID and no message text.
        raise PrepareError("Invalid admin command.") from None


# Commands whose interruption leaves nothing half-done: preparation only verifies and downloads
# files and publishes its receipt last; a player list only reads. Reporting them as failed is
# exact and lets the website go on (an unknown outcome blocks the world until someone reviews it).
SAFE_TO_FAIL = ("world.prepare", "world.players")
INTERRUPTED = "The command was interrupted before it finished. Send it again."


_SUCCESS = {
    "world.prepare": "Server and required Workshop files verified.",
    "world.applyConfig": "The selected configuration was applied and verified.",
    "world.start": "ARK answered the local game and Workshop readiness checks.",
    "world.save": "World save verified.",
    "world.stop": "World save and server shutdown verified.",
    "world.backup": "Local world backup written and verified.",
    "world.players": "Player list sent.",
    "world.kick": "Player kicked.",
    "world.ban": "Player banned.",
    "world.unban": "Player unbanned.",
    "world.broadcast": "Message sent.",
    "world.admins": "Admin list saved.",
}


ALREADY_STOPPED = "Already stopped: no server for this world runs on this PC."


class _AlreadyStopped(Exception):
    """world.stop for a world whose server isn't running here (closed, crashed, stopped in Connect)."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def failure_detail(error):
    """The reason to show on sharever.app for a failed command: a PrepareError's own user-facing
    sentence, scrubbed of paths, IDs and addresses; None for anything else (the generic text)."""
    if not isinstance(error, PrepareError) or isinstance(error, PrepareCancelled):
        return None
    from .assistant import scrub

    text = " ".join(scrub(str(error)).split())
    return text[:300] if text else None


class Execution:
    def __init__(self, hosting, root, manual=()):
        self.host = hosting
        self.root = root
        self.manual = manual
        self.studio = StudioEngine(root)

    def perform(self, claim, payload, lease, *, allow_install=False):
        try:
            check_cancel(lease)
        except PrepareCancelled:
            return Outcome("rejected", "Authorization or lease ended before execution.")
        try:
            if claim.kind in ADMIN_KINDS:
                detail, report = self._admin(claim, payload, lease)
                return Outcome("succeeded", detail, report)
            try:
                report = self._perform(claim, payload, lease, allow_install=allow_install)
            except _AlreadyStopped:
                return Outcome("succeeded", ALREADY_STOPPED, None)
            return Outcome("succeeded", _SUCCESS[claim.kind], report)
        except (PrepareCancelled, UncertainOperation):
            if claim.kind in SAFE_TO_FAIL:
                return Outcome("failed", INTERRUPTED)
            return Outcome(None, "The command was interrupted while executing.")
        except (BadZipFile, *HOST_ERRORS) as error:
            if isinstance(payload, (Preparation, Configuration)):
                configuration = payload if isinstance(payload, Configuration) else Configuration(
                    payload, payload.active_mods, (), ("", ""))
                report = self._report(self.studio, configuration)
            else:
                report = None
            return Outcome("failed", failure_detail(error) or {
                "world.prepare": "Could not verify the required server files or Workshop items. Check storage and retry.",
                "world.applyConfig": "The configuration could not be verified. Review Game Studio and retry.",
                "world.backup": "Could not verify the local backup. Check storage and save the world again.",
                "world.start": "The exact preparation, applied configuration or local world could not verify.",
                "world.save": "No current local server could be verified for this world.",
                "world.stop": "No current local server could be verified for this world.",
                **dict.fromkeys(ADMIN_KINDS, "The world's server didn't answer. Check that it is running and try again."),
            }[claim.kind], report)

    def _note_web_world(self, claim, scope, map_id):
        """Show the world in Worlds as soon as the site sets it up here; never fails the command."""
        try:
            self.host.note_web_world(self.root, scope, map_id, claim.world_name)
        except (*HOST_ERRORS, AttributeError):
            pass

    @staticmethod
    def _report(studio, configuration, runtime=None):
        try:
            return studio.world_report(configuration, runtime)
        except (PrepareError, OSError, KeyError, ValueError):
            return None

    def _perform(self, claim, payload, lease, *, allow_install):
        kind, scope = claim.kind, claim.scope
        host, root = self.host, self.root
        if not host.storage_available:
            raise PrepareError("The local hosting journal is unavailable.")
        if host._superseded(scope):
            raise PrepareError("This host’s copy of the Studio world was superseded.")
        if host.web_deleted(scope.world_id):
            raise PrepareError(DELETED_ON_WEB)
        if kind == "world.prepare":
            host._need_idle()
            self._note_web_world(claim, scope, payload.map_id)
            lease.progress("Checking the server installation")
            if not (root / RECEIPT).is_file():
                if not allow_install:
                    raise PrepareError("The PC must approve the initial dedicated server installation.")
                inventory = discover(managed=root, manual=self.manual)
                owned = {root / "server", root / "steamcmd"}
                protected = (*inventory.steam_roots, *inventory.libraries,
                             *(installation.root for installation in inventory.installations
                               if installation.root not in owned))
                prepare_server(root, protected=protected, cancel=lease, report=lease.progress)
            check_install(root, payload.map_id, manual=self.manual)
            self.studio.prepare(payload, lease, lease.progress, reuse_verified=True)
            return self._report(self.studio, Configuration(payload, payload.active_mods, (), ("", "")))
        if kind == "world.applyConfig":
            host._need_idle()
            self._note_web_world(claim, scope, payload.preparation.map_id)
            check_install(root, payload.preparation.map_id, manual=self.manual)
            self.studio.apply(payload, lease, lease.progress)
            return self._report(self.studio, payload)
        if kind == "world.start":
            # The same world, host epoch and revision already running here (a start that outlived its
            # command, or a repeated start): adopt it and report it once ready. Never launch a second copy.
            active = host.run.studio_scope if host.run is not None else None
            adopt = active == scope
            lease.progress("Your world is already running here" if adopt else "Starting the selected ARK world")
            # Preflight while the world is still idle, including the exact revision and fingerprints.
            if not adopt:
                host._need_idle()
            check_install(root, payload.preparation.map_id, manual=self.manual)
            studio = self.studio
            studio.require_start(payload)
            desired = _ids(list(studio.require_applied(payload)))
            key = uuid.UUID(scope.world_id).hex
            previous = host.worlds.get(key)
            if previous and (not previous.studio or previous.managed_epoch not in (None, scope.epoch)
                             or previous.map != payload.preparation.map_id or Path(previous.install) != root):
                raise PrepareError("The saved world belongs to another installation, map or host epoch.")
            if not adopt:
                try:
                    host.start_studio(root, scope, claim.payload, claim.world_name or "Sharever world",
                                      guard=lambda: check_cancel(lease))
                except HOST_ERRORS as error:
                    if host.run is not None:
                        raise UncertainOperation from error
                    raise
            lease.progress("Waiting for ARK to be ready")
            deadline = time.monotonic() + start_wait(host, key)
            while time.monotonic() < deadline:
                check_cancel(lease)
                if host.run is None:
                    raise PrepareError("ARK closed before the world was ready. Check the server log on the host PC.")
                if host.run.studio_scope != scope:
                    break
                host.observe()
                if host.evidence.phase in (Phase.READY, Phase.PLAYING):
                    mods = host.evidence.studio_mods
                    if mods and mods.scope == scope and mods.mods == payload.preparation.active_mods:
                        configuration = Configuration(payload.preparation, desired, payload.flags, ("", ""))
                        return self._report(studio, configuration, mods)
                time.sleep(1)
            raise UncertainOperation("The expected ARK world did not verify as ready.")
        key = uuid.UUID(scope.world_id).hex
        world = host.worlds.get(key)
        if (world is None or not world.studio or world.managed_epoch != scope.epoch or root != Path(world.install)
                or "mapId" in payload and world.map != payload["mapId"]):
            raise PrepareError("This PC has no matching Studio world.")
        run = host.run
        if run is not None:
            active = run.studio_scope
            if (active is None or active.world_id != scope.world_id or active.epoch != scope.epoch
                    or active.revision > scope.revision):
                raise PrepareError("The active server belongs to a different world or host epoch.")
        elif kind == "world.stop" and not uses_executable(world.executable):
            # Nothing to stop, and no ARK runs from this install: the site's "stop" is already true.
            raise _AlreadyStopped
        elif kind != "world.backup":
            raise PrepareError("This world is not running on this PC.")
        check_cancel(lease)
        if kind == "world.backup":
            if run:
                lease.progress("Saving the live world before backup")
                self._save(lease)
            lease.progress("Backing up the world")
            backup_world(root, world, scope, claim.command_id, lease, lease.progress)
        else:
            lease.progress("Saving and stopping ARK" if kind == "world.stop" else "Saving the world")
            stop = kind == "world.stop"
            self._save(lease, stop=stop)
            if stop and host.evidence.phase is not Phase.STOPPED:
                raise UncertainOperation("A clean shutdown could not be established.")
            if stop and run.studio_scope == scope:
                return self._stopped_report(world, run)
        return None

    def _admin(self, claim, request, lease):
        """Run one admin command. Returns (detail, report); the report is a players list or None."""
        kind, scope, host, root = claim.kind, claim.scope, self.host, self.root
        if not host.storage_available:
            raise PrepareError("The local hosting journal is unavailable.")
        if host._superseded(scope):
            raise PrepareError("This host’s copy of the Studio world was superseded.")
        if host.web_deleted(scope.world_id):
            raise PrepareError(DELETED_ON_WEB)
        world = host.worlds.get(uuid.UUID(scope.world_id).hex)
        if (world is None or not world.studio or world.managed_epoch != scope.epoch or root != Path(world.install)
                or world.map != claim.payload["mapId"]):
            raise PrepareError("This PC has no matching Studio world.")
        check_cancel(lease)
        run = host.run
        running = run is not None and run.studio_scope is not None and run.studio_scope.world_id == scope.world_id
        if kind == "world.admins":
            lease.progress("Saving the admin list")
            with install_lock(root):
                WorldConfigs(root).write_access(STUDIO, ADMINS, id_lines(request.admins))
            return ("Admin list saved. It takes effect at the next start." if running else _SUCCESS[kind]), None
        lease.progress("Sending the command to the world's server")
        if request.command.action in (AdminAction.KICK,):
            online = host.admin(scope, AdminCommand(AdminAction.PLAYERS))
            if not any(player["steamId"] == request.command.argument for player in online):
                raise PrepareError("That player isn’t online.")
        result = host.admin(scope, request.command)
        if request.command.action is AdminAction.PLAYERS:
            report = {"contract": 2, "worldId": scope.world_id, "hostEpoch": scope.epoch,
                      "observedAt": _now(), "players": result}
            return _SUCCESS[kind], validate("PlayersReport", report)
        return _SUCCESS[kind], None

    def _stopped_report(self, world, run):
        preparation = Preparation(run.studio_scope, world.map, "public", run.mods)
        try:
            configuration = self.studio.stored_configuration(preparation, run.flags)
        except (OSError, ValueError, PrepareError, KeyError):
            return None
        return self._report(self.studio, configuration) if configuration is not None else None

    def _save(self, lease, *, stop=False):
        try:
            self.host.save(stop=stop, guard=lambda: check_cancel(lease))
        except HOST_ERRORS as error:
            raise UncertainOperation from error
