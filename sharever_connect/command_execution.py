"""Execute only scoped, typed commands through the local ARK engine."""

import logging
import threading
import time
import uuid
from collections.abc import Mapping
from types import SimpleNamespace
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile

from .ark_hosting import DELETED_ON_WEB, HOST_ERRORS, SAVE_NOT_BROUGHT, Phase, low_memory_note
from .ark_process import uses_executable
from .ark_local_protocol import AdminAction, AdminCommand, Unanswered, chat_message, steam_id
from .ark_studio import Start, StudioEngine
from .ark_studio_config import Configuration, Preparation, _identity, _ids, _keys
from . import travel
from .ark_worlds import check_install, server_build
from .client_mods import fetch_details
from .device_protocol import validate
from .game_discovery import discover
from .preparation_io import PrepareCancelled, PrepareError, check_cancel, trouble
from .server_preparation import Progress, RECEIPT, seed_source, install_lock, lock_policy, prepare_server
from .world_backup import backup_world


@dataclass(frozen=True)
class Outcome:
    state: str | None
    detail: str
    report: dict | None = None


OFFLINE_AUTHORITY_SECONDS = 180   # command_worker.OFFLINE_AUTHORITY
log = logging.getLogger("sharever_connect.commands")
SLEEP_GAP = 30            # seconds between two checks that mean the PC was asleep
START_WAIT = (900, 2700)  # seconds a web start waits for ARK: at least 15 min, at most 45 min
START_MORE = 5 * 60       # then 5 more minutes at a time while ARK still makes progress loading (0.4.9 laptop)
START_CAP = 2 * 60 * 60   # never longer than this in all


def start_wait(host, key):
    """How long a web start waits for the world to answer. A first start with mods often takes
    10-20 minutes; giving up earlier left a running world as "needs review"."""
    try:
        expected = host._expected_start(host.worlds[key]).high
    except Exception:
        expected = 0
    return min(START_WAIT[1], max(START_WAIT[0], 2 * expected))


def previous_world(host, scope):
    """This web world's record on this PC, or None."""
    try:
        return host.worlds.get(uuid.UUID(scope.world_id).hex)
    except (AttributeError, ValueError, TypeError):
        return None


OTHER_FOLDER = ("This world’s saves are in another server folder on this PC. Set Server storage back to that folder "
                "in Settings, then start the world again.")


def saves_folder(host, world_id):
    """The server folder this PC's copy of a web world has to stay in, or None (see ArkHosting.web_world_folder)."""
    find = getattr(host, "web_world_folder", None)
    try:
        folder = find(world_id) if callable(find) else None
    except (AttributeError, TypeError, ValueError):
        return None
    return folder if isinstance(folder, Path) else None


def loading_progress(host, now=None):
    """True while ARK is alive and made progress loading within the stall window (ark_hosting._stalled
    tracks CPU, memory, disk, page faults and the server log)."""
    from .ark_hosting import STALL_SECONDS
    stall = getattr(host, "_stall", None)
    run = getattr(host, "run", None)
    if run is None or not isinstance(stall, dict) or stall.get("nonce") != getattr(run, "nonce", None):
        return False
    now = time.monotonic() if now is None else now
    return now - stall.get("since", 0) < STALL_SECONDS


class UncertainOperation(Exception):
    pass


class Lease:
    def __init__(self, now=time.monotonic):
        self._now = now
        self._lock = threading.Lock()
        self._deadline = 0
        self._cancelled = False
        self._progress = Progress("Checking permission")

    def renew(self, deadline):
        with self._lock:
            self._deadline = deadline

    def cancel(self):
        with self._lock:
            self._cancelled = True

    def stop_by_user(self):
        """The player chose Stop starting on this PC: end the work, as a clean failure."""
        self.user_stop = True
        self.cancel()

    user_stop = False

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
        raise PrepareError("This request is for an older host of the world. Nothing was changed.")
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
    if kind == "world.admins" and data.get("beforeStart") is True:   # queued ahead of a start: the same list
        data = {key: value for key, value in data.items() if key != "beforeStart"}
    if not _keys(data, ("game", "mapId", "hostEpoch", *((argument,) if argument else ()))):
        raise PrepareError("Invalid admin command.")
    _identity(scope, data)
    try:
        if kind == "world.admins":
            ids = data["steamIds"]
            if not isinstance(ids, list) or len(ids) > ADMIN_LIMIT:
                raise ValueError
            # Two members may have set the same Steam account: it counts once, and nobody loses the whole list.
            return AdminRequest(kind, admins=tuple(dict.fromkeys(steam_id(value) for value in ids)))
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
# files and publishes its receipt last; a player list only reads; an admin list is written in one step, whole or
# not at all. Reporting them as failed is exact and lets the website go on (an unknown outcome blocks the world
# until someone reviews it, and would hold up the start an admin list was sent ahead of).
SAFE_TO_FAIL = ("world.prepare", "world.players", "world.admins")
INTERRUPTED = "The request was interrupted before it finished. Try again."
USER_STOPPABLE = ("world.prepare", "world.start")
USER_STOPPED = "The start was stopped on the host PC. The last save is as it was."
# What USER_STOPPED said before 0.5.6 shortened it. sharever.app keeps the words of a world's last start until its
# next one, so they also come from a start cancelled before this PC's update, or on a PC with an older Connect.
USER_STOPPED_EARLIER = ("The start was stopped on the host PC. The world’s last save wasn’t changed. Start it again any "
                        "time.",)
USER_STOPPED_LOADED = "The world had just finished loading, so Connect saved it before stopping it."
STILL_RUNNING = "The world had already loaded and couldn’t be saved, so it is still running. Use Save and stop."
# A start ends on sharever.app as soon as the world's name, mods or settings change (its commands/progress says
# conflict from then on). Before 0.5.3 this read as a lost connection, or the start just never went on.
WORLD_CHANGED = ("The world was changed or stopped while it was starting. The last save is as it was. Press Start "
                 "again.")
WORLD_CHANGED_SAVED = ("The world was changed or stopped while it was starting. Connect saved it before stopping. "
                       "Press Start again.")
AUTHORITY_LOST_SAVED = ("Connect lost touch with Sharever while starting. It saved the world before stopping. Start "
                        "it again once you’re online.")
AUTHORITY_LOST = ("Connect lost touch with Sharever while starting, so it stopped the start. The last save is as it "
                  "was. Start again once you’re online.")


_SUCCESS = {
    "world.prepare": "Server files and mods checked.",
    "world.applyConfig": "World settings applied and checked.",
    "world.start": "The world is running and ready to join.",
    "world.save": "World saved and checked.",
    "world.stop": "World saved and stopped.",
    "world.backup": "Backup made and checked.",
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
    if not isinstance(error, (PrepareError, UncertainOperation)) or isinstance(error, PrepareCancelled):
        return None
    from .assistant import scrub

    text = " ".join(scrub(str(error)).split())
    return text[:300] if text else None


# A mod download in the background gives way to these; anything else waits for it (server_preparation.lock_policy).
START_KINDS = ("world.prepare", "world.applyConfig", "world.start")


def for_start(claim):
    """True for a step of a world's start: also the admin list sharever.app sends just ahead of one."""
    payload = getattr(claim, "payload", None)
    return claim.kind in START_KINDS or claim.kind == "world.admins" and isinstance(payload, Mapping) \
        and payload.get("beforeStart") is True


LOCK_WHAT = {"world.admins": "saving the admin list",
             "world.prepare": "the world’s preparation", "world.applyConfig": "applying the world’s settings",
             "world.start": "the world’s start", "world.save": "a save", "world.stop": "Save and stop",
             "world.backup": "a backup"}


def newest_versions(numbers):
    """{mod id: its newest version on the Workshop}, for StudioEngine: a start waits a few seconds for it at most."""
    return {number: info.version for number, info in fetch_details(numbers, timeout=6).items()}


class Execution:
    def __init__(self, hosting, root, manual=(), newest=newest_versions):
        self.host = hosting
        self.root = root
        self.manual = manual
        self.newest = newest
        self.studio = StudioEngine(root, newest)

    def _in_its_own_folder(self, claim):
        """A world that is on this PC is saved, stopped and looked after in its own server folder, whichever folder
        Settings names now. Another one chosen while the world ran, or with worlds left in the old one ("Nothing
        moves"), had every such request refused as "This PC doesn’t have this world yet". A start is not for here: it
        asks which folder to use."""
        try:
            world = previous_world(self.host, claim.scope) if claim.kind not in START_KINDS else None
            folder = Path(world.install) if world is not None else None
        except (AttributeError, TypeError):
            return
        if folder is not None and folder != self.root:
            self.root = folder
            self.studio = StudioEngine(folder, getattr(self, "newest", newest_versions))

    def perform(self, claim, payload, lease, *, allow_install=False):
        try:
            check_cancel(lease)
        except PrepareCancelled:
            return Outcome("rejected", "The request timed out. Try again.")
        self._in_its_own_folder(claim)
        try:
            if claim.kind in ADMIN_KINDS:
                detail, report = self._admin(claim, payload, lease)
                return Outcome("succeeded", detail, report)
            try:
                # A busy server folder (a background mod download, a copy coming in) is waited for, said
                # on the start card and asked to step aside, never a failed start (0.4.8).
                with lock_policy(LOCK_WHAT.get(claim.kind, "another step"), wait=True, start=for_start(claim),
                                 cancel=lambda: check_cancel(lease),
                                 report=lambda text: getattr(lease, "progress", lambda _: None)(text)):
                    report = self._perform(claim, payload, lease, allow_install=allow_install)
            except _AlreadyStopped:
                return Outcome("succeeded", ALREADY_STOPPED, None)
            return Outcome("succeeded", _SUCCESS[claim.kind], report)
        except (PrepareCancelled, UncertainOperation) as stopped:
            if getattr(lease, "authority_lost", False) and claim.kind == "world.start":
                log.warning("Start stopped (code S30): no answer from sharever.app for %d s, a world never runs on "
                            "two PCs at once", OFFLINE_AUTHORITY_SECONDS)
                try:
                    saved = self.host.cancel_start()
                except HOST_ERRORS as error:
                    if self.host.run is not None:
                        # Never "stopped" while it runs: sharever.app could let another PC start the world.
                        log.warning("The start is offline and the loaded world couldn’t be saved: it keeps running")
                        return Outcome(None, failure_detail(error) or STILL_RUNNING)
                    saved = False
                if getattr(lease, "changed", False):
                    return Outcome("failed", WORLD_CHANGED_SAVED if saved is True else WORLD_CHANGED)
                return Outcome("failed", AUTHORITY_LOST_SAVED if saved is True else AUTHORITY_LOST)
            if getattr(lease, "user_stop", False) and claim.kind in USER_STOPPABLE:
                if claim.kind == "world.start":
                    try:
                        saved = self.host.cancel_start()
                    except HOST_ERRORS as error:
                        log.warning("Cancel start: the loaded world couldn’t be saved and stopped")
                        return Outcome(None, failure_detail(error) or STILL_RUNNING)
                    if saved is True:
                        return Outcome("failed", USER_STOPPED_LOADED)
                return Outcome("failed", USER_STOPPED)
            if claim.kind in SAFE_TO_FAIL:
                return Outcome("failed", INTERRUPTED)
            return Outcome(None, failure_detail(stopped) or
                           "The request was interrupted. Check the world’s status, then try again.")
        except Unanswered as error:   # a kick, ban, unban or message went out: say that it may have worked
            return Outcome("failed", str(error))
        except (BadZipFile, *HOST_ERRORS) as error:
            if isinstance(payload, (Preparation, Configuration)):
                configuration = payload if isinstance(payload, Configuration) else Configuration(
                    payload, payload.active_mods, (), ("", ""))
                report = self._report(self.studio, configuration)
            else:
                report = None
            return Outcome("failed", failure_detail(error) or {
                "world.prepare": trouble(error, "Connect couldn’t check the server files or mods."),
                "world.applyConfig": "Connect couldn’t check the world’s settings. Check them on the "
                                     "world’s Settings tab, then try again.",
                "world.backup": trouble(error, "Connect couldn’t check the backup."),
                "world.start": "Connect couldn’t check the world, its settings or its mods on this PC. Start "
                               "the world again.",
                "world.save": "Connect couldn’t find a running server for this world on this PC.",
                "world.stop": "Connect couldn’t find a running server for this world on this PC.",
                **dict.fromkeys(ADMIN_KINDS, "The world’s server isn’t answering. Try again in a moment."),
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
            raise PrepareError("Connect couldn’t read its hosting records on this PC. Restart Connect and try "
                               "again.")
        if host._superseded(scope):
            raise PrepareError("This PC’s copy of the world is out of date: a newer one exists.")
        if host.web_deleted(scope.world_id):
            raise PrepareError(DELETED_ON_WEB)
        if kind in ("world.prepare", "world.applyConfig", "world.start"):
            bring = getattr(host, "bring_expected", None)
            if callable(bring) and bring(root, scope):   # before the settings: they are checked against these files
                log.info("The save this start goes on from came in first")
            back = getattr(host, "put_back_expected", None)
            if callable(back) and back(scope):
                log.info("The world was put back to the save the player chose for this start")
        if kind == "world.prepare":
            host._need_idle()
            follow = getattr(host, "follow_folder", None)
            if callable(follow):
                follow(root)   # a server folder moved by hand: the world's own folder in it is the world
            if saves_folder(host, scope.world_id) not in (None, root):   # said before 36 GB come down, not after
                raise PrepareError(OTHER_FOLDER)
            self._note_web_world(claim, scope, payload.map_id)
            lease.progress("Checking the server files")
            if not (root / RECEIPT).is_file():
                if not allow_install:
                    raise PrepareError("Approve the ARK server download in Connect on this PC first.")
                inventory = discover(managed=root, manual=self.manual)
                owned = {root / "server", root / "steamcmd"}
                protected = (*inventory.steam_roots, *inventory.libraries,
                             *(installation.root for installation in inventory.installations
                               if installation.root not in owned))
                prepare_server(root, protected=protected, cancel=lease, report=lease.progress,
                               seed=seed_source(inventory))
            elif travel.update_wanted(root, current=server_build(root)):
                # The save came from a PC with newer ARK server files: update these first (0.4.8).
                lease.progress("Updating the ARK server files to the build this save was made with")
                inventory = discover(managed=root, manual=self.manual)
                owned = {root / "server", root / "steamcmd"}
                protected = (*inventory.steam_roots, *inventory.libraries,
                             *(installation.root for installation in inventory.installations
                               if installation.root not in owned))
                prepare_server(root, protected=protected, cancel=lease, report=lease.progress)
                travel.update_wanted(root, current=server_build(root))
            check_install(root, payload.map_id, manual=self.manual)
            receipt = self.studio.prepare(payload, lease, lease.progress, reuse_verified=True)
            changed = travel.changed_mods(root, scope.world_id, (receipt or {}).get("mods")
                                          if isinstance(receipt, dict) else None)
            if changed:
                # Never silent: the start card says which mods differ from the ones the save was made with.
                lease.progress(travel.changed_words(changed))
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
            lease.progress("Your world is already running here" if adopt else "Starting the world")
            # Preflight while the world is still idle, including the exact revision and fingerprints.
            if not adopt:
                host._need_idle()
            check_install(root, payload.preparation.map_id, manual=self.manual)
            studio = self.studio
            if not adopt:
                server = (previous_world(host, scope) or SimpleNamespace(executable=None)).executable
                if studio.restore_applied(payload, server_running=lambda: server is not None and
                                          uses_executable(server)):
                    lease.progress("World settings put back (ARK had rewritten them when it closed)")
            studio.require_start(payload)
            desired = _ids(list(studio.require_applied(payload)))
            key = uuid.UUID(scope.world_id).hex
            previous = host.worlds.get(key)
            if previous and (not previous.studio or previous.managed_epoch not in (None, scope.epoch)
                             or previous.map != payload.preparation.map_id):
                raise PrepareError("This save belongs to a different world, map or host.")
            if previous and Path(previous.install) != root:   # its saves are there, or its folder is gone
                raise PrepareError(SAVE_NOT_BROUGHT if saves_folder(host, scope.world_id) is None else OTHER_FOLDER)
            learned = getattr(host, "world_memory", None)
            note = "" if adopt else low_memory_note(world=learned.known(key) if learned is not None else None)
            if note:
                lease.progress(note)
            if not adopt:
                try:
                    host.start_studio(root, scope, claim.payload, claim.world_name or "Sharever world",
                                      guard=lambda: check_cancel(lease))
                except HOST_ERRORS as error:
                    if host.run is not None:
                        raise UncertainOperation from error
                    raise
            lease.progress("Waiting for ARK to be ready" + (". " + note if note else ""))
            began = time.monotonic()
            deadline = began + start_wait(host, key)
            cap = began + START_CAP
            last = time.monotonic()
            while time.monotonic() < deadline:
                now = time.monotonic()
                if now - last > SLEEP_GAP:
                    # The PC slept (the clock runs on through sleep, ARK doesn't): the wait starts its
                    # count again from the wake-up instead of giving up on a world that is still loading.
                    deadline += now - last
                    lease.progress("Waiting for ARK to be ready (this PC was asleep)")
                last = now
                check_cancel(lease)
                if host.run is None:
                    raise PrepareError(getattr(host, "last", "") or
                                       "ARK closed before the world was ready. Start it again. If it keeps "
                                       "happening, open ☰ → Diagnostics on the host PC.")
                if host.run.studio_scope != scope:
                    break
                host.observe()
                if host.evidence.phase in (Phase.READY, Phase.PLAYING):
                    # Up is up, whichever mods ARK names (23 Dec): the report says which are active.
                    mods = host.evidence.studio_mods
                    if mods and mods.scope == scope:
                        configuration = Configuration(payload.preparation, desired, payload.flags, ("", ""))
                        return self._report(studio, configuration, mods)
                elif host.evidence.phase is Phase.ATTENTION and getattr(host.run, "ready", None) is True:
                    # Loaded, but its save controls don't answer: waiting on would only keep every button off.
                    raise UncertainOperation(host.evidence.message)
                time.sleep(1)
                if time.monotonic() >= deadline and loading_progress(host) and time.monotonic() < cap:
                    # ARK is alive and still loading (CPU, memory, disk or its log moved lately): a slow PC
                    # gets more time, never a give-up (0.4.9: an 8 GB laptop was cut off at 21 minutes).
                    deadline = time.monotonic() + START_MORE
                    log.info("Start: ARK still loading after %d min, waiting %d min more (code S21)",
                             int((time.monotonic() - began) / 60), START_MORE // 60)
                    lease.progress("ARK is still loading the world. This PC is slow to load it; Connect waits")
            alive = host.run is not None and getattr(getattr(host, "evidence", None), "process_running", False)
            log.warning("Start: ARK didn’t answer within %d min (code S20); ARK is %s", int((time.monotonic() - began) / 60),
                        "still running" if alive else "not running")
            raise UncertainOperation("The world didn’t become ready in time. Try starting it again. (code S20)")
        key = uuid.UUID(scope.world_id).hex
        world = host.worlds.get(key)
        if (world is None or not world.studio or world.managed_epoch != scope.epoch or root != Path(world.install)
                or "mapId" in payload and world.map != payload["mapId"]):
            raise PrepareError("This PC doesn’t have this world yet. Start the world to set it up here.")
        run = host.run
        if run is not None:
            active = run.studio_scope
            if (active is None or active.world_id != scope.world_id or active.epoch != scope.epoch
                    or active.revision > scope.revision):
                raise PrepareError("Another world is running on this PC.")
        elif kind == "world.stop" and not uses_executable(world.executable):
            # Nothing to stop, and no ARK runs from this install: the site's "stop" is already true.
            raise _AlreadyStopped
        elif kind != "world.backup":
            raise PrepareError("This world is not running on this PC.")
        check_cancel(lease)
        if kind == "world.backup":
            if run:
                lease.progress("Saving the world before the backup")
                self._save(lease)
            lease.progress("Backing up the world")
            backup_world(root, world, scope, claim.command_id, lease, lease.progress)
        else:
            lease.progress("Saving and stopping the world" if kind == "world.stop" else "Saving the world")
            stop = kind == "world.stop"
            self._save(lease, stop=stop)
            if stop and host.evidence.phase is not Phase.STOPPED:
                raise UncertainOperation("Connect couldn’t confirm the server shut down cleanly. Check the world on "
                                         "the host PC.")
            if stop and run.studio_scope == scope:
                return self._stopped_report(world, run)
        return None

    def _admin(self, claim, request, lease):
        """Run one admin command. Returns (detail, report); the report is a players list or None."""
        kind, scope, host, root = claim.kind, claim.scope, self.host, self.root
        if not host.storage_available:
            raise PrepareError("Connect couldn’t read its hosting records on this PC. Restart Connect and try "
                               "again.")
        if host._superseded(scope):
            raise PrepareError("This PC’s copy of the world is out of date: a newer one exists.")
        if host.web_deleted(scope.world_id):
            raise PrepareError(DELETED_ON_WEB)
        world = host.worlds.get(uuid.UUID(scope.world_id).hex)
        # The admin list may come before the world's first start under this host epoch, so that very start uses it.
        epochs = (scope.epoch, None) if kind == "world.admins" else (scope.epoch,)
        if (world is None or not world.studio or world.managed_epoch not in epochs or root != Path(world.install)
                or world.map != claim.payload["mapId"]):
            raise PrepareError("This PC doesn’t have this world yet. Start the world to set it up here.")
        check_cancel(lease)
        run = host.run
        running = run is not None and run.studio_scope is not None and run.studio_scope.world_id == scope.world_id
        if kind == "world.admins":
            lease.progress("Saving the admin list")
            # A busy server folder is waited for. A list sent just ahead of a start is part of that start.
            with lock_policy(LOCK_WHAT[kind], wait=True, cancel=lambda: check_cancel(lease), report=lease.progress,
                             start=for_start(claim)), install_lock(root):
                from . import admin_sources
                folder = getattr(host, "path", None)
                mine = folder is not None and admin_sources.is_owner(Path(folder).parent, scope.world_id)
                if mine:
                    admin_sources.keep_creator(world, Path(folder).parent)
                admin_sources.take(world, request.admins, mine=mine)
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
