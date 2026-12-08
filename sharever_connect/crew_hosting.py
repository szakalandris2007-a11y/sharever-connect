"""Crew hosting (contract 2.7): continue a crew world on this PC from the copy kept here.

Every crew PC keeps copies of the crew's worlds (replication.ReplicaStore). "Start here" works in
two steps, in this order:

1. The newest kept copy is verified again (SHA-256 and every file) and made this PC's save of the
   world, like a handover target does (ArkHosting.import_handover; the save that was here before is
   kept as a backup). When this PC already holds the same or a newer save, it stays as it is.
2. Only then does Connect ask sharever.app to make this PC the host (worlds/claimHost). sharever.app
   checks that this PC's copy is the world's latest save, raises the host epoch (the previous host
   is fenced) and sends the usual prepare/applyConfig/start commands, which find the copy in place.

The other order could let a start command arrive before the copy, and start an empty world.

When sharever.app answers needs_latest_save, it names the world's latest save (SHA-256, size, host
epoch). Connect then gets that file from any crew PC that offers it through Sharever Network
("Getting the latest save… N%"), checks it, keeps it as the newest crew copy, brings it in and asks
once more. Only when nobody online has it does the player get the choice to continue from their own
copy (continueFromLastSave), which sharever.app allows once the host has been silent long enough.
"""

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import world_handoff
from .handover import transfer_progress
from .world_handoff import StaleHandoff

log = logging.getLogger("sharever_connect.crew_hosting")

NOT_READY = "Get this PC ready to host first: Connect needs the ARK server files."
NO_PEER = "None of your crew’s PCs with the newest save are online right now."
NEWER_AGAIN = "The world was saved again on another PC while Connect fetched it. Try again to get that save."
PULL_STALL = 3 * 60      # seconds without progress before Connect stops waiting for a crew PC
PULL_LIMIT = 4 * 60 * 60  # a whole pull never takes longer than this


class NoPeer(Exception):
    """Nobody online offered the latest save."""


@dataclass(frozen=True)
class CrewCopy:
    """A crew world this PC can continue. Plain values only."""

    world_id: str
    title: str
    map: str
    saved_at: str | None   # ISO time of the save, as the host packed it
    seq: int
    host_epoch: int

    @property
    def key(self):
        return uuid.UUID(self.world_id).hex


def saved_text(saved_at, now=None):
    """"from 14:05" today, "from Dec 7, 14:05" earlier; "" when unknown."""
    try:
        when = datetime.fromisoformat(saved_at).astimezone()
    except (TypeError, ValueError):
        return ""
    today = datetime.fromtimestamp(now if now is not None else time.time()).astimezone().date()
    clock = when.strftime("%H:%M")
    return f"from {clock}" if when.date() == today else f"from {when.strftime('%b')} {when.day}, {clock}"


class CrewHosting:
    """``submit(work, done)`` runs a step as a hosting job (CommandJobs._handover_submit); ``social`` is
    the SocialModel (claim_host); ``install()`` the ARK server folder or None when not ready."""

    def __init__(self, engine, store, install, submit, social, *, transport=None, spawn=None, folder=None,
                 sleep=time.sleep, now=time.monotonic):
        self.engine, self.store, self.install, self.submit, self.social = engine, store, install, submit, social
        self.transport, self.spawn = transport, spawn
        self.folder = Path(folder) if folder is not None else None
        self.sleep, self.now = sleep, now
        self.starting = None   # world id while Start here runs
        self.pulling = None    # (world id, 0..1 or None) while the latest save comes from a crew PC
        self.sender = None     # replication.ReplicaSender: what this PC shared as host

    @property
    def can_pull(self):
        return self.transport is not None and self.spawn is not None and self.folder is not None

    def _pull(self, world_id, latest):
        """Get the latest save from any crew PC offering it, verify it and keep it as the newest copy.
        Blocking; runs through ``spawn``. Returns the kept path."""
        sha256, size, epoch = latest["sha256"], latest["sizeBytes"], latest["hostEpoch"]
        folder = self.folder / "pull"
        folder.mkdir(parents=True, exist_ok=True)
        transport = self.transport
        opened = getattr(transport, "open_world", None)
        joined = opened(world_id) if callable(opened) else True
        if joined is False:
            raise NoPeer
        self.pulling = (world_id, None)
        path = None
        try:
            try:
                path = Path(transport.fetch_file(world_id, None, sha256, size, str(folder)))
            except Exception as error:
                raise NoPeer from error
            started = last_change = self.now()
            seen = None
            while not (path.is_file() and path.stat().st_size == size):
                progress = transfer_progress(transport, world_id, "receive", sha256)
                self.pulling = (world_id, progress)
                if progress != seen:
                    seen, last_change = progress, self.now()
                if self.now() - last_change > PULL_STALL or self.now() - started > PULL_LIMIT:
                    raise NoPeer
                self.sleep(1)
            self.pulling = (world_id, 1.0)
            digest, length = world_handoff.file_digest(path)
            if digest != sha256 or length != size:
                raise world_handoff.HandoffError("The newest save didn’t arrive intact. Try again.")
            package = world_handoff.read_package(path, sha256=sha256, size=size)
            if package.world_id != str(uuid.UUID(world_id)) or package.host_epoch != epoch:
                raise world_handoff.HandoffError("The save your crew sent belongs to a different world or host.")
            try:
                return self.store.accept(world_id, path, sha256, size)
            except StaleHandoff:   # it is here already
                return None
        except NoPeer:
            cancel = getattr(transport, "cancel_transfer", None)
            if callable(cancel):
                try:
                    cancel(sha256)
                except Exception:
                    pass
            raise
        finally:
            if path is not None and path.exists():
                path.unlink(missing_ok=True)
            closed = getattr(transport, "close_world", None)
            if callable(closed):
                try:
                    closed(world_id)
                except Exception:
                    log.warning("Sharever Network kept a copy session open")

    @property
    def available(self):
        social = self.social
        return bool(social is not None and getattr(social, "available", False) and getattr(social, "crew", False))

    def hosts(self, world_id):
        """True when this PC is the world's current host as far as it knows (it shows under Worlds then)."""
        world = self.engine.worlds.get(uuid.UUID(world_id).hex)
        if world is None or not world.studio or not world.managed_epoch:
            return False
        return not self.engine._epoch_retired(world_id, world.managed_epoch)

    def copies(self):
        """Crew worlds kept here that this PC doesn't host now, newest save first."""
        out = []
        for world_id in self.store.worlds():
            item = self.store.newest(world_id)
            if item is None or self.hosts(world_id) or self.engine.web_deleted(world_id):
                continue
            out.append(CrewCopy(world_id, item.get("title") or "Crew world", item.get("map") or "",
                                item.get("savedAt"), item["seq"], item["hostEpoch"]))
        out.sort(key=lambda copy: copy.saved_at or "", reverse=True)
        return out

    def copy_for(self, world_id):
        """{"savedAt", "seq", "hostEpoch", ...} of the newest copy of ``world_id`` kept here, or None."""
        try:
            return self.store.newest(world_id)
        except (ValueError, TypeError):
            return None

    def status(self, world_id, now=None):
        """One line for the world's Details about crew copies, or "" when crew hosting isn't on."""
        if not self.available:
            return ""
        if self.hosts(world_id):
            latest = self.sender.latest.get(world_id) if self.sender is not None else None
            when = saved_text(latest["savedAt"], now) if latest else ""
            return f"Your crew gets a copy after every save ({when.replace('from', 'last')})" if when else (
                "Your crew gets a copy after every save")
        copy = self.copy_for(world_id)
        when = saved_text(copy.get("savedAt"), now) if copy else ""
        return f"Your copy is {when}" if when else "No copy on this PC yet"

    def start_here(self, world_id, callback, *, continue_from_last=False, need_copy=True):
        """Bring in the copy, then claim the host. ``callback(epoch, error text, error code)`` on the UI thread.
        Returns False when it can't start now (another one runs, a world runs here, no server files).

        Without ``need_copy`` (a world started from the sharever.app list) a PC with no copy claims right
        away: a world that never ran needs none, and for one that ran, sharever.app answers
        needs_latest_save with the save to fetch from the crew first."""
        if self.starting is not None or not self.available:
            return False
        engine = self.engine
        if engine.run is not None:
            callback(None, "Save and stop the world running on this PC first.", "busy")
            return False
        install = self.install()
        if install is None:
            callback(None, NOT_READY, "not_ready")
            return False
        if self.store.newest(world_id) is None and need_copy:
            callback(None, "There’s no copy of this world on this PC yet.", "no_copy")
            return False
        self.starting = world_id
        pulled = []

        def finish(epoch, error, code):
            self.starting = None
            self.pulling = None
            callback(epoch, error, code)

        def bring_in():
            item = self.store.newest(world_id)
            if item is None:
                raise world_handoff.HandoffError("There’s no copy of this world on this PC yet.")
            package = world_handoff.read_package(item["path"], sha256=item["sha256"], size=item["size"])
            if package.world_id != str(uuid.UUID(world_id)):
                raise world_handoff.HandoffError("This copy belongs to a different world.")
            try:
                engine.import_handover(install, package)
            except StaleHandoff:
                pass   # this PC already holds the same or a newer save of it
            return package

        def claimed(epoch, error, code, latest=None):
            if (code == "needs_latest_save" and not continue_from_last and not pulled and latest is not None
                    and self.can_pull):
                pulled.append(latest)

                def got(_, failure):
                    if failure is None:
                        start()
                    elif isinstance(failure, NoPeer):
                        finish(None, NO_PEER, "needs_latest_save")
                    elif isinstance(failure, world_handoff.HandoffError):
                        finish(None, str(failure), "copy")
                    else:
                        log.warning("The latest crew save couldn’t be fetched (%s)", type(failure).__name__)
                        finish(None, "Connect couldn’t get the newest save. Check free space and try again.", "copy")

                self.pulling = (world_id, None)
                self.spawn(lambda: self._pull(world_id, latest), got)
                return
            if code == "needs_latest_save" and latest is not None and not continue_from_last:
                # Don't promise a fetch that isn't coming: say what actually happened.
                error = (NEWER_AGAIN if pulled else
                         "Your copy isn’t the world’s newest save, and Connect can’t fetch saves from your crew on "
                         "this PC right now. Start it on the PC that hosted it last, or try again after "
                         "restarting Connect.")
            finish(epoch, error, code)

        def brought_in(_, error):
            if error is not None:
                text = str(error) if isinstance(error, world_handoff.HandoffError) else (
                    "Connect couldn’t use your copy of this world. Check free space and try again.")
                finish(None, text, "copy")
                return
            if not self.social.claim_host(world_id, continue_from_last, claimed):
                finish(None, "Link this PC to your Sharever account first.", "unlinked")

        def start():
            if engine.run is not None:
                finish(None, "Save and stop the world running on this PC first.", "busy")
            elif self.store.newest(world_id) is None:   # nothing to bring in: claim (need_copy=False only)
                brought_in(None, None)
            elif not self.submit(bring_in, brought_in):
                finish(None, "Connect is busy with another step. Try again in a moment.", "busy")
                return False
            return True

        return start()
