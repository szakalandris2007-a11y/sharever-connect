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
from .handover import _transfers, transfer_progress
from .handover_log import live_text, size_words
from .world_handoff import StaleHandoff

log = logging.getLogger("sharever_connect.crew_hosting")

NOT_READY = "Get this PC ready to host first: Connect needs the ARK server files."
NO_PEER = "None of your crew’s PCs with the newest save are online right now."
NEWER_AGAIN = "The world was saved again on another PC while Connect fetched it. Try again to get that save."
NO_CREW_COPY = "no copy for your crew yet"
NO_CREW_COPY_TIP = ("The PC that hosted this world has saved it, but it hasn’t sent a copy to your crew yet. The "
                    "copy comes after that PC’s next save or Save and stop, once it runs Sharever Connect 0.4.5 "
                    "or later. Until then, start the world on that PC.")
PULL_STALL = 3 * 60      # seconds without progress before Connect stops waiting for a crew PC
PULL_LIMIT = 4 * 60 * 60  # a whole pull never takes longer than this


class NoPeer(Exception):
    """Nobody online offered the latest save."""


class Interrupted(NoPeer):
    """The latest save started to arrive, then stopped coming. ``progress`` is 0..1 or None."""

    def __init__(self, progress=None):
        super().__init__(progress)
        self.progress = progress


def offline_text(host):
    where = f"{host}’s PC" if host else "the PC that hosted it last"
    return (f"The newest save is on {where}, which isn’t online right now. Start Connect on that PC, and the "
            "save comes over by itself.")


def interrupted_text(host, progress):
    where = f"{host}’s PC" if host else "your crew"
    done = f" at {int(progress * 100)}%" if progress else ""
    return (f"The copy from {where} stopped{done}. Press Start again: it continues where it stopped once that PC "
            "is reachable.")


def saved_ago(saved_at, now=None):
    """"3 min ago", "2 h ago", "Yesterday"; "" when unknown."""
    try:
        when = datetime.fromisoformat(str(saved_at).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return ""
    seconds = max(0, int((now if now is not None else time.time()) - when))
    if seconds < 45:
        return "just now"
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    days = seconds // 86400
    return "yesterday" if days == 1 else f"{days} days ago"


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
        self.known = {}        # world id -> {"latest": newest save sharever.app lists or None, "host": name}
        self.failed = {}       # world id -> the last pull's error text, until the next try
        self.reports = None    # save_reports.SaveReports: tells sharever.app this PC has a verified copy
        self.log = None        # handover_log.HandoverLog: each step of a pull, for the Save handover panel

    @property
    def can_pull(self):
        return self.transport is not None and self.spawn is not None and self.folder is not None

    def _note(self, world_id, step, detail="", **extra):
        log_ = self.log
        if log_ is not None:
            try:
                log_.note(world_id, step, detail, side="crew", **extra)
            except Exception:   # noqa: BLE001  the panel never stops a pull
                log.exception("A handover step couldn’t be noted")

    def _pull(self, world_id, latest):
        """Get the latest save from any crew PC offering it, verify it and keep it as the newest copy.
        Blocking; runs through ``spawn``. Returns the kept path. Each step goes to the handover log."""
        host = (self.known.get(str(world_id).lower()) or {}).get("host")
        sha256 = latest["sha256"]
        last = self.log.last(world_id) if self.log is not None else None
        if last is not None and last["step"] == "failed" and (self.log.worlds.get(str(world_id).lower()) or {}).get(
                "sha256") == sha256:
            self._note(world_id, "retry", "Continuing where it stopped", sha256=sha256)
        self._note(world_id, "receiving", f"From {host}’s PC" if host else "From your crew", sha256=sha256)
        try:
            path = self._pull_steps(world_id, latest, host)
        except Interrupted as failure:
            self._note(world_id, "failed", interrupted_text(host, failure.progress))
            raise
        except NoPeer:
            self._note(world_id, "failed", offline_text(host))
            raise
        except world_handoff.HandoffError as failure:
            self._note(world_id, "failed", str(failure))
            raise
        except Exception:
            self._note(world_id, "failed", "Connect couldn’t keep the save. Check free space and try again.")
            raise
        finally:
            if self.log is not None:
                self.log.finish_live(world_id)
        self._note(world_id, "ready", "Kept as this PC’s newest copy. The old one stays as a backup.")
        return path

    def _live(self, world_id, sha256, size):
        """netd's receive of the save, for the panel's percent, speed and "connection lost"."""
        if self.log is None:
            return
        for item in _transfers(self.transport, world_id, "receive", sha256):
            done = item.get("bytes", item.get("bytesDone"))
            if type(done) is int:
                self.log.progress(world_id, done, size, str(item.get("state") or "running"), str(item.get("peer") or ""),
                                  now=self.now())
                return

    def _pull_steps(self, world_id, latest, host):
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
                self._live(world_id, sha256, size)
                if progress != seen:
                    seen, last_change = progress, self.now()
                if self.now() - last_change > PULL_STALL or self.now() - started > PULL_LIMIT:
                    raise Interrupted(seen) if seen else NoPeer()
                self.sleep(1)
            self.pulling = (world_id, 1.0)
            self._note(world_id, "received", size_words(size))
            digest, length = world_handoff.file_digest(path)
            if digest != sha256 or length != size:
                raise world_handoff.HandoffError("The newest save didn’t arrive intact. Try again.")
            package = world_handoff.read_package(path, sha256=sha256, size=size)
            if package.world_id != str(uuid.UUID(world_id)) or package.host_epoch != epoch:
                raise world_handoff.HandoffError("The save your crew sent belongs to a different world or host.")
            self._note(world_id, "verified", f"SHA-256 {sha256[:12]}… · {size_words(size)}",
                       title=getattr(package, "title", None))
            try:
                return self.store.accept(world_id, path, sha256, size)
            except StaleHandoff:   # it is here already
                return None
        except NoPeer:
            # netd keeps the part that arrived: the next try continues from there.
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

    def copied(self, world_id, latest):
        """A verified copy of ``latest`` is kept here now: tell sharever.app (role "crew_replica"), so the host
        sees that its crew has the save. Needs the source report's id; without it the next look at the
        world's saves reports it (WebWorlds.sync_copies)."""
        reports = self.reports
        if reports is None or not latest or not latest.get("snapshotId"):
            return False
        try:
            return reports.crew_copy(world_id, latest, latest["snapshotId"])
        except Exception:   # noqa: BLE001
            log.exception("A crew copy report couldn’t be queued")
            return False

    def has_save(self, world_id, sha256):
        """True when the newest copy kept here is the save with ``sha256``."""
        copy = self.copy_for(world_id)
        return bool(copy and str(copy.get("sha256") or "").lower() == str(sha256 or "").lower())

    def fetch_latest(self, world_id, latest, callback):
        """Get the world's latest save from a crew PC ahead of Start ("Get latest save").

        ``latest`` is {"sha256", "sizeBytes", "hostEpoch"} as sharever.app lists it. ``callback(error text
        or None, code)`` on the UI thread: code "here" when this PC already has it, "fetched" when it came
        now, "no_peer" when no crew PC with it is online. Returns False while another start or fetch runs."""
        if self.starting is not None or not self.can_pull:
            return False
        if self.has_save(world_id, latest.get("sha256")):
            callback(None, "here")
            return True
        self.starting = world_id

        host = (self.known.get(str(world_id).lower()) or {}).get("host")

        def got(_, failure):
            self.starting = None
            self.pulling = None
            self.failed.pop(str(world_id).lower(), None)
            if failure is None:
                self.copied(world_id, latest)
                callback(None, "fetched")
            elif isinstance(failure, Interrupted):
                self.failed[str(world_id).lower()] = interrupted_text(host, failure.progress)
                callback(self.failed[str(world_id).lower()], "interrupted")
            elif isinstance(failure, NoPeer):
                self.failed[str(world_id).lower()] = offline_text(host)
                callback(offline_text(host), "no_peer")
            elif isinstance(failure, world_handoff.HandoffError):
                callback(str(failure), "copy")
            else:
                log.warning("The latest crew save couldn’t be fetched (%s)", type(failure).__name__)
                callback("Connect couldn’t get the newest save. Check free space and try again.", "copy")

        self.pulling = (world_id, None)
        self.spawn(lambda: self._pull(world_id, latest), got)
        return True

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

    def remember(self, world_id, latest, host=None, saved=None):
        """What sharever.app says is the world's newest save (worlds/snapshots), for the save line.

        ``saved`` is True when some PC has saved the world even though no copy for the crew is listed
        (``latest`` None), e.g. a host on 0.4.4 whose last save never went out."""
        self.known[str(world_id).lower()] = {"latest": latest, "host": host, "saved": saved}

    def status(self, world_id, now=None):
        """One plain line about the world's saves for its row and Details, or "" when crew hosting isn't on.

        On the PC that hosts it: whether the crew has its last save. On a crew PC: whether this PC has the
        newest save, or where it is and that it's on its way."""
        if not self.available:
            return ""
        world_id = str(world_id).lower()
        if self.hosts(world_id):
            return self._host_status(world_id, now)
        copy = self.copy_for(world_id)
        known = self.known.get(world_id)
        host = (known or {}).get("host")
        where = f"{host}’s PC" if host else "another crew PC"
        pulling = self.pulling
        if pulling and str(pulling[0]).lower() == world_id:
            live = self.log.live.get(world_id) if self.log is not None else None
            if live is not None:
                return live_text(live, host)
            done = f" {int(pulling[1] * 100)}%" if pulling[1] is not None else ""
            return f"Newer save on {where}: getting it…{done}"
        if known is not None:
            latest = known.get("latest")
            if latest is None:
                if copy and copy.get("savedAt"):
                    return f"Latest save on this PC ✓ · {saved_ago(copy.get('savedAt'), now)}"
                if known.get("saved"):
                    return f"Saved on {where} · {NO_CREW_COPY}"
                return "Not saved yet anywhere"
            when = saved_ago(latest.get("savedAt"), now)
            if self.has_save(world_id, latest.get("sha256")):
                return "Latest save on this PC ✓" + (f" · {when}" if when else "")
            if world_id in self.failed:
                return f"Newer save on {where}" + (f" ({when})" if when else "") + ": not here yet"
            return f"Newer save on {where}" + (f" ({when})" if when else "") + (
                ": getting it…" if self.can_pull else "")
        when = saved_ago(copy.get("savedAt"), now) if copy else ""
        return f"Your copy is from {when}" if when else "No copy on this PC yet"

    def _host_status(self, world_id, now):
        sender = self.sender
        latest = sender.latest.get(world_id) if sender is not None else None
        when = saved_ago(latest["savedAt"], now) if latest else ""
        run = getattr(self.engine, "run", None)
        if run is not None and getattr(run, "world", None) == uuid.UUID(world_id).hex:
            return "Your crew gets a copy after every save" + (f" · last one {when}" if when else "")
        state, error = sender.copy_state(world_id) if sender is not None else (None, "")
        saved = f"Saved {when}" if when else "Saved"
        if state == "confirmed":
            return f"{saved} · copy sent to your crew ✓"
        if state in ("sending", "sent"):
            return f"{saved} · sending the copy to your crew…"
        if state == "waiting":
            return f"{saved} · the copy for your crew waits: {error}"
        if state == "failed":
            return f"{saved} · couldn’t send the copy to your crew yet. Connect tries again."
        return f"{saved} on this PC" if latest else "Your crew gets a copy after every save"

    def start_here(self, world_id, callback, *, continue_from_last=False, need_copy=True, latest=None):
        """Get the newest save when this PC lacks it, bring it in, then claim the host: one click.
        ``callback(epoch, error text, error code)`` on the UI thread. Returns False when it can't start now
        (another one runs, a world runs here, no server files).

        ``latest`` is the world's newest save as sharever.app lists it (worlds/snapshots). When this PC
        doesn't have it, it comes from a crew PC first ("Newer save on …: getting it… 45%"), is verified,
        and only then is the host claimed. Without it, sharever.app's needs_latest_save answer names the
        save to fetch the same way. Without ``need_copy`` (a world started from the sharever.app list) a
        PC with no copy claims right away: a world that never ran needs none."""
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
        if self.store.newest(world_id) is None and need_copy and latest is None:
            callback(None, "There’s no copy of this world on this PC yet.", "no_copy")
            return False
        self.starting = world_id
        pulled = []
        host = (self.known.get(str(world_id).lower()) or {}).get("host")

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

        def pull(save):
            """Get ``save`` from a crew PC, then go on with Start."""
            pulled.append(save)

            def got(_, failure):
                self.failed.pop(str(world_id).lower(), None)
                if failure is None:
                    self.copied(world_id, save)
                    start()
                elif isinstance(failure, Interrupted):
                    self.failed[str(world_id).lower()] = interrupted_text(host, failure.progress)
                    finish(None, self.failed[str(world_id).lower()], "interrupted")
                elif isinstance(failure, NoPeer):
                    self.failed[str(world_id).lower()] = offline_text(host)
                    finish(None, offline_text(host), "needs_latest_save")
                elif isinstance(failure, world_handoff.HandoffError):
                    finish(None, str(failure), "copy")
                else:
                    log.warning("The latest crew save couldn’t be fetched (%s)", type(failure).__name__)
                    finish(None, "Connect couldn’t get the newest save. Check free space and try again.", "copy")

            self.pulling = (world_id, None)
            self.spawn(lambda: self._pull(world_id, save), got)

        def claimed(epoch, error, code, latest=None):
            if (code == "needs_latest_save" and not continue_from_last and latest is not None and self.can_pull
                    and not any(item.get("sha256") == latest.get("sha256") for item in pulled)
                    and len(pulled) < 2):
                pull(latest)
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

        if (latest is not None and latest.get("sha256") and not continue_from_last and self.can_pull
                and not self.has_save(world_id, latest["sha256"])):
            pull(latest)   # the newest save first: Start never brings in an older copy
            return True
        return start()
