"""Crew hosting (contract 2.7): continue a crew world on this PC from the copy kept here.

Every crew PC keeps copies of the crew's worlds (replication.ReplicaStore). "Start here" works in
two steps, in this order:

1. The newest kept copy is verified again (SHA-256 and every file) and made this PC's save of the
   world, like a handover target does (ArkHosting.import_handover; the save that was here before is
   kept as a backup). When this PC already holds the same or a newer save, it stays as it is.
2. Only then does Connect ask sharever.app to make this PC the host (worlds/claimHost). sharever.app
   checks that this PC's copy is the world's latest save, raises the host epoch (the previous host
   is fenced) and sends the usual prepare/applyConfig/start commands, which find the copy in place.

The other order could let a start command arrive before the copy, and start an empty world. A start that goes on
from an older save (continueFromLastSave) or a checkpoint has to use it, because a refusal must leave this PC as it
was: there ArkHosting.expect_save notes the package first, and the start command brings it in when nothing else did.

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
from datetime import datetime, timezone
from pathlib import Path

from . import world_handoff
from .preparation_io import PrepareError, trouble
from .handover import _transfers, transfer_delivered, transfer_progress
from .handover_log import live_text, size_words
from .event_log import correlation
from .words import pc_words
from .world_handoff import StaleHandoff

log = logging.getLogger("sharever_connect.crew_hosting")

NOT_READY = "Get this PC ready first: it needs the ARK server files."
NO_PEER = "No crew PC with the newest save is online right now."
NEWER_AGAIN = ("The world was saved again meanwhile. Try again to get that save. (code R34)")
NO_CREW_COPY = "no copy for your crew yet"
CREW_LOST_COPY = "no crew PC has it now"   # one had (it was confirmed), and sharever.app's list no longer counts any
NO_CREW_COPY_TIP = ("The newest save is still only on the PC that hosted last. Press Start while that PC is online, "
                    "or choose Send save to… there.")
PULL_STALL = 3 * 60      # seconds without progress before Connect stops waiting for a crew PC
PULL_LIMIT = 4 * 60 * 60  # a whole pull never takes longer than this
FINAL_SAVE_RETRY = 20    # seconds between claims while the last host still sends its final save (2.12; 15-30 s)
# Then Connect stops waiting and says so. sharever.app lets the wait go after 10 minutes (contract 2.13): just past
# that, its next answer (stuck, final_save_unconfirmed: the choice) comes before Connect gives up on its own.
FINAL_SAVE_WAIT = 11 * 60
OWN_SAVE_WAIT = 60       # seconds Start waits for this PC's own newest save to be packed (a save gone back to just now)


class NoPeer(Exception):
    """Nobody online offered the latest save."""


class Interrupted(NoPeer):
    """The latest save started to arrive, then stopped coming. ``progress`` is 0..1 or None."""

    def __init__(self, progress=None):
        super().__init__(progress)
        self.progress = progress


class NotReachable(NoPeer):
    """Sharever Network didn't start or join the world's network in time on this PC."""


class NotOffered(NoPeer):
    """This PC joined the world's network, but no PC there sends the newest save to it (yet)."""


class Cancelled(NoPeer):
    """The player cancelled: nothing on this PC changed."""


class Mismatch(Exception):
    """The whole file arrived, but its SHA-256 or size didn't match: it is thrown away, never kept."""


CANCELLED = "Cancelled. Nothing changed on this PC. (code R27)"
# 2.14: sharever.app accepted the start from a crew checkpoint, then the checkpoint couldn’t be put in place here.
CANT_WRITE = ("Connect couldn’t write the save to this PC’s drive. Check free space, then press Start again.")
# Why it couldn't is said after these (preparation_io.trouble): free space only when the drive is full.
COPY_NOT_PLACED = "This PC hosts the world now, but Connect couldn’t bring its save in."
CHECKPOINT_NOT_PLACED = "This PC hosts the world now, but Connect couldn’t bring the checkpoint in."
def not_placed(package, failure):
    """sharever.app made this PC the host, and the save didn't get into the world's folder: what is so, then why. A
    refusal keeps its own words after it (they say what to do); ``failure`` None: Connect was busy with another step."""
    words = CHECKPOINT_NOT_PLACED if getattr(package, "kind", None) == "checkpoint" else COPY_NOT_PLACED
    if failure is None:
        return f"{words} Start it again."
    if isinstance(failure, (PrepareError, world_handoff.HandoffError)) and str(failure):
        return f"{words} {failure}"
    return trouble(failure, words)


# Seconds Start waits for the PC with the newest save to answer its request. A PC holding many stopped
# worlds' saves gives each its turn in Sharever Network (network_link.HOLD_TURN), so a request may take a
# few turns to reach it.
REQUEST_WAIT = 180
PUSH_WINDOW = 10 * 60    # after Save and stop the host sends the save once to the crew PCs online then


class Busy(NoPeer):
    """This PC can't join the world's network for a copy right now (``visiting`` another world, or
    Sharever Network holds as many worlds as it can). Nothing is wrong with the PC that has the save."""

    def __init__(self, visiting=False):
        super().__init__(visiting)
        self.visiting = visiting


def busy_text(visiting):
    if visiting:
        return "This PC is visiting another world. Leave it, then try again. (code R32)"
    return "Sharever Network is busy with other saves. Try again in a minute. (code R33)"


def waiting_text(host):
    where = pc_words(host, "the PC that has it")
    return (f"{where[0].upper() + where[1:]} is online but didn’t answer yet. Try again in a minute. If it still "
            "doesn’t come, choose Send save to… on that PC. (code R30)")


def connecting_text(host):
    where = pc_words(host, "the PC that has it")
    return (f"Couldn’t connect to {where} yet. Keep Connect open on both PCs and try again in a minute. (code R21)")


def ask_send_text(host):
    where = pc_words(host, "the PC that has it")
    return (f"The newest save is on {where}. Ask them to send it: on the world’s page, ⋯ → Send save to… (code R22)")


def offline_text(host):
    """Both checks failed: sharever.app doesn't show the PC online, and it didn't answer over Sharever Network."""
    where = pc_words(host, "the PC that hosted it last")
    return (f"The newest save is on {where}, and that PC isn’t answering. Open Connect there, then press Start "
            "again. (code R20)")


def unconfirmed_text(host):
    where = pc_words(host, "the PC with the newest save")
    return f"{where} may be offline. Trying anyway…"


# Seconds a hostOnline answer from sharever.app counts as current: long enough to outlast one Start's
# request wait (the words at its end use the answer read at its start), short of an hour-old answer.
ONLINE_FRESH = REQUEST_WAIT + 120
NOT_OFFERED_AGAIN = 60 * 60   # seconds between two log lines saying the same save still isn't offered


def interrupted_text(host, progress):
    where = pc_words(host, "your crew")
    done = f" at {int(progress * 100)}%" if progress else ""
    return (f"The copy from {where} stopped{done}. Try again: it goes on where it stopped. (code R23)")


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


GETTING_READY = "Getting this PC’s save ready…"
LOST = "The newest save is on a PC that’s no longer there"   # latestSaveHeld false: no PC in the world has it now


def saved_stamp(value):
    """A save's time as seconds, or None when it can't be read."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def gap_words(seconds):
    """"40 minutes", "3 hours", "2 days"."""
    if seconds < 3600:
        count, unit = max(1, round(seconds / 60)), "minute"
    elif seconds < 86400:
        count, unit = round(seconds / 3600), "hour"
    else:
        count, unit = round(seconds / 86400), "day"
    return f"{count} {unit}{'' if count == 1 else 's'}"


def copy_stamp(latest, copy):
    """When ``copy`` was saved: as sharever.app lists it (the same clock as ``latest``), else as its package says."""
    listed = (latest.get("times") or {}).get(str(copy.get("sha256") or "").lower())
    return saved_stamp(listed) or saved_stamp(copy.get("savedAt"))


def lost_play(latest, copy):
    """"up to about 2 hours of play": what going on from ``copy`` instead of ``latest`` loses. "" when the two times
    don't say it for sure."""
    newest, mine = saved_stamp((latest or {}).get("savedAt")), copy_stamp(latest or {}, copy or {})
    return f"up to about {gap_words(newest - mine)} of play" if newest and mine and newest > mine else ""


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


def run_save(engine, world_id):
    """When the world that runs here was last saved, as {"savedAt"}, or None: ARK saves it many times before a copy of it
    goes out to the crew."""
    run = getattr(engine, "run", None)
    at = getattr(run, "saved_at", None)
    if type(at) not in (int, float) or getattr(run, "world", None) != uuid.UUID(world_id).hex:
        return None
    return {"savedAt": datetime.fromtimestamp(at, timezone.utc).isoformat()}


def newest_time(*saves):
    """The time of the newest of these saves of one world, all on this PC (each has "savedAt"; None: there is none), or
    None. A world that came back from a friend's PC is newer than what this PC sent out last (25 Dec: the card said "14 h
    ago" beside a save of ten minutes)."""
    found = [save.get("savedAt") for save in saves if save]
    return max(found, key=lambda at: saved_stamp(at) or 0) if found else None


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
        if social is not None:
            social.start_asked = self.start_asked   # every Start pressed elsewhere in Connect goes through it
        self.starting = None   # world id while Start here runs (or a save is fetched ahead of Start)
        self.asking_back = None   # world id while request_back asks: that start is the one that goes back
        self.fetching = None   # world id while fetch_latest runs: a Start pressed meanwhile waits (queued)
        self.queued = None     # (world id, callback, options) of that Start
        self.pulling = None    # (world id, 0..1 or None) while the latest save comes from a crew PC
        self.sender = None     # replication.ReplicaSender: what this PC shared as host
        self.known = {}        # world id -> {"latest": newest save sharever.app lists or None, "host": name}
        # world id -> the crew checkpoint sharever.app lists (crew_checkpoints.read), set by Clear and start here
        # only while sharever.app takes checkpoints (2.14): that start may continue from the checkpoint kept here.
        self.checkpoint_info = {}
        self.failed = {}       # world id -> the last pull's error text, until the next try
        self.not_offered = {}  # world id -> (why, when) as last logged (K10): the background look tries every round
        self.waiting = {}      # world id -> "Waiting for Gaming PC to finish saving…" while a claim waits (2.12)
        self.reports = None    # save_reports.SaveReports: tells sharever.app this PC has a verified copy
        self.cancelled = set()  # world ids whose copy or Start the player cancelled (cleared when it ends)
        self.log = None        # handover_log.HandoverLog: each step of a pull, for the Save handover panel
        self.on_wait = None    # callable(world id, text or None) on the UI thread: a claim waits for a final save

    @property
    def can_pull(self):
        return self.transport is not None and self.spawn is not None and self.folder is not None

    def _pause(self, world_id, seconds):
        """Wait ``seconds`` between two claims (on a worker thread), ending early once the player cancels."""
        for _ in range(max(1, int(seconds))):
            if str(world_id).lower() in self.cancelled:
                return
            self.sleep(1)

    def _waited(self, world_id, text):
        hook = self.on_wait
        if callable(hook):
            try:
                hook(str(world_id).lower(), text)
            except Exception:   # noqa: BLE001  a card never stops a start
                log.exception("The wait for a final save couldn’t be shown")

    def _note(self, world_id, step, detail="", **extra):
        log_ = self.log
        if log_ is not None:
            try:
                log_.note(world_id, step, detail, side="crew", **extra)
            except Exception:   # noqa: BLE001  the panel never stops a pull
                log.exception("A handover step couldn’t be noted")

    def _pull(self, world_id, latest, request=True, quiet=False, corr=None):
        """Get the latest save from any crew PC offering it, verify it and keep it as the newest copy.
        Blocking; runs through ``spawn``. Returns the kept path. Each step goes to the handover log, and
        every line logged meanwhile carries one correlation id (events.jsonl): ``corr`` when a Start asked."""
        with correlation(corr or uuid.uuid4().hex, world=world_id):
            # The background look every round (quiet) logs at debug level: one line per real try, not three
            # every two minutes (0.4.9 laptop).
            log.log(logging.DEBUG if quiet else logging.INFO, "Receive save started: save %s, %s bytes",
                    str(latest.get("sha256"))[:12], latest.get("sizeBytes"))
            host = (self.known.get(str(world_id).lower()) or {}).get("host")
            self._try_anyway(world_id, host, request)
            try:
                path = self._pull_logged(world_id, latest, request, quiet)
            except Exception as error:
                log.log(logging.DEBUG if quiet and isinstance(error, (NotOffered, NotReachable)) else logging.INFO,
                        "Receive save ended: %s", type(error).__name__)
                raise
            finally:
                if self.waiting.get(str(world_id).lower()) == unconfirmed_text(host):
                    self.waiting.pop(str(world_id).lower(), None)
            log.info("Receive save ended: kept")
            return path

    def _pull_logged(self, world_id, latest, request=True, quiet=False):
        host = (self.known.get(str(world_id).lower()) or {}).get("host")
        sha256 = latest["sha256"]
        last = self.log.last(world_id) if self.log is not None else None
        started = []
        again = (last is not None and last["step"] == "failed" and self.log is not None
                 and (self.log.worlds.get(str(world_id).lower()) or {}).get("sha256") == sha256)
        fresh = getattr(self.log, "begin", None) if self.log is not None else None
        if not quiet and callable(fresh):
            fresh(world_id, "crew", sha256)   # every try starts with a clean list: no step of an earlier one
            started.append(False)

        def begun():
            """The copy really starts (a PC sends the save to this PC): its steps from here."""
            if True in started:
                return
            if not started and callable(fresh):
                fresh(world_id, "crew", sha256)
            started.append(True)
            source = f"From {pc_words(host)}" if host else "From your crew"
            self._note(world_id, "receiving", source + (", continuing where it stopped" if again else ""),
                       sha256=sha256, names=(host,))

        try:
            path = self._pull_steps(world_id, latest, host, request=request, begun=begun)
        except (NotOffered, NotReachable) as failure:
            if not quiet:
                self._note(world_id, "failed", self.no_peer_text(world_id, host, failure), names=(host,))
            raise
        except Interrupted as failure:
            self._note(world_id, "failed", interrupted_text(host, failure.progress), names=(host,))
            raise
        except NoPeer as failure:
            self._note(world_id, "failed", self.no_peer_text(world_id, host, failure), names=(host,))
            raise
        except world_handoff.HandoffError as failure:
            self._note(world_id, "failed", str(failure))
            raise
        except Exception as failure:
            self._note(world_id, "failed", trouble(failure, "Connect couldn’t keep the save.") + " (code R25)")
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

    def cancel(self, world_id):
        """Stop the copy or Start of ``world_id`` under way, at once and cleanly. True when one ran."""
        world_id = str(world_id).lower()
        if self.starting is None or str(self.starting).lower() != world_id:
            return False
        self.cancelled.add(world_id)
        log.info("Receive save: cancelled by the player")
        return True

    def _check_cancel(self, world_id):
        if str(world_id).lower() in self.cancelled:
            raise Cancelled()

    def _pull_steps(self, world_id, latest, host, request=True, begun=lambda: None):
        sha256, size, epoch = latest["sha256"], latest["sizeBytes"], latest["hostEpoch"]
        folder = self.folder / "pull"
        folder.mkdir(parents=True, exist_ok=True)
        transport = self.transport
        opened = getattr(transport, "open_world", None)
        try:
            # A background look (no request) only takes a free slot, in turns: it never blocks anything.
            joined = (opened(world_id, held=True) if not request else opened(world_id)) if callable(opened) else True
        except TypeError:   # a transport without held sessions
            joined = opened(world_id)
        if joined is False:
            visiting = getattr(transport, "visiting", None)
            raise Busy(bool(visiting()) if callable(visiting) else True)
        self.pulling = (world_id, None)
        path = None
        try:
            ready = getattr(transport, "wait_ready", None)
            if callable(ready):
                # Sharever Network starts and joins the world first. Asking before that failed within
                # milliseconds and read as "isn't online" (0.4.8 laptop, every 2 minutes).
                if ready(world_id) != "ready":
                    log.info("Receive save: Sharever Network didn't join the world in time")
                    raise NotReachable()
            self._check_cancel(world_id)
            probe = getattr(transport, "probe", None)
            if callable(probe):
                asked = self.now()
                while True:
                    self._check_cancel(world_id)
                    try:
                        sender = probe(world_id, sha256, request) if request else probe(world_id, sha256)
                    except Exception as error:   # noqa: BLE001
                        log.info("Receive save: couldn't ask the world's PCs (%s: %s)", type(error).__name__,
                                 str(error)[:200])
                        raise NotReachable() from error
                    if sender or not request or self.now() - asked >= REQUEST_WAIT:
                        break
                    self.sleep(2)   # the PC with the save answers a request within seconds
                if not sender:
                    log.log(logging.INFO if request else logging.DEBUG, "Receive save: no PC sends save %s to this "
                            "PC%s", sha256[:12], " (asked)" if request else "")
                    raise NotOffered()
                log.info("Receive save: a PC sends save %s to this PC", sha256[:12])
            begun()
            for attempt in (1, 2):
                try:
                    path = self._fetch_once(world_id, transport, sha256, size, folder)
                    break
                except Mismatch:
                    # The whole file didn't match (netd threw the part away, or it arrived damaged): one clean
                    # try from byte 0. A second mismatch stops with a plain reason; the old save is untouched.
                    path = None
                    for stale in folder.glob(f"{sha256}*"):
                        stale.unlink(missing_ok=True)
                    if attempt == 2:
                        log.warning("Receive save: the save arrived damaged twice (code R24)")
                        raise world_handoff.HandoffError("The newest save arrived damaged twice. Nothing changed on "
                                                         "this PC. Try again later. (code R24)")
                    log.warning("Receive save: the save arrived damaged; trying once more from the start")
                    self._note(world_id, "retry", "The copy arrived damaged. Getting it again from the start.")
            log.info("Receive save: SHA-256 and size match")
            package = world_handoff.read_package(path, sha256=sha256, size=size)
            if package.world_id != str(uuid.UUID(world_id)) or package.host_epoch != epoch:
                raise world_handoff.HandoffError("The save your crew sent belongs to a different world or host.")
            self._note(world_id, "verified", size_words(size),
                       title=getattr(package, "title", None))
            try:
                return self.store.accept(world_id, path, sha256, size, latest=True)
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

    def _fetch_once(self, world_id, transport, sha256, size, folder):
        """One fetch of the save into ``folder``; the path once every byte arrived and its SHA-256 and size
        match. Raises Mismatch when they don't (the file is gone again then), NoPeer or Cancelled."""
        try:
            path = Path(transport.fetch_file(world_id, None, sha256, size, str(folder)))
        except Exception as error:
            log.info("Receive save: the fetch couldn't start (%s: %s)", type(error).__name__, str(error)[:200])
            raise NoPeer from error
        started = last_change = self.now()
        seen = None
        while not (path.is_file() and path.stat().st_size == size):
            if str(world_id).lower() in self.cancelled:
                cancel = getattr(transport, "cancel_transfer", None)
                if callable(cancel):
                    try:
                        cancel(sha256)
                    except Exception:   # noqa: BLE001
                        pass
                raise Cancelled()
            failed = [item for item in _transfers(transport, world_id, "receive", sha256)
                      if item.get("state") == "failed"]
            if failed:
                why = str(failed[0].get("error") or "")
                log.info("Receive save: Sharever Network gave up the copy (%s)", why[:200])
                if "disk write failed" in why or "cannot write" in why:   # this PC's own drive, not the other PC
                    raise world_handoff.HandoffError(CANT_WRITE)
                if "checksum" in why:
                    raise Mismatch()
                raise NoPeer()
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
            log.warning("Receive save: the file that arrived doesn't match (size %d of %d)", length, size)
            path.unlink(missing_ok=True)
            raise Mismatch()
        return path

    def _log_not_offered(self, world_id, why):
        """The background look found nothing sent to this PC: said once, again when the reason changes, and once an
        hour while it lasts (386 lines in one evening on 27 Dec)."""
        before, now = self.not_offered.get(world_id), self.now()
        if before is None or before[0] != why or now - before[1] >= NOT_OFFERED_AGAIN:
            self.not_offered[world_id] = (why, now)
            log.info("Newer crew save of %s: no PC offers it to this PC right now (%s); looking again every round "
                     "(code K10)", world_id[:8], why)

    def copied(self, world_id, latest):
        """A verified copy of ``latest`` is kept here now: tell sharever.app (role "crew_replica"), so the host
        sees that its crew has the save. Needs the source report's id; without it the next look at the
        world's saves reports it (WebWorlds.sync_copies)."""
        reports = self.reports
        if reports is None or not latest or not latest.get("snapshotId"):
            return False
        if self._is_checkpoint(world_id, latest.get("sha256")):
            return False   # 2.14: a checkpoint is never a crew copy; sharever.app answers such a report 404
        try:
            return reports.crew_copy(world_id, latest, latest["snapshotId"])
        except Exception:   # noqa: BLE001
            log.exception("A crew copy report couldn’t be queued")
            return False

    def unsent_last_saves(self):
        """World ids whose last save this PC made hasn't reached the crew yet (the final one is still being
        packed, or a crew PC hasn't confirmed it): quitting now leaves them unable to continue it."""
        sender = getattr(self, "sender", None)
        if sender is None:
            return []
        out = []
        pending = getattr(sender, "final_pending", None)
        for world_id in list(getattr(sender, "finals", {}) or {}):
            if callable(pending) and pending(world_id) and world_id not in out:
                out.append(world_id)
        for world_id, seed in (getattr(sender, "seeds", {}) or {}).items():
            if getattr(seed, "state", "") in ("sending", "sent", "failed") and world_id not in out:
                out.append(world_id)
        return out

    def crew_online(self, world_ids):
        """Whether a PC that may host one of ``world_ids`` is online now, as Sharever Network last heard from
        sharever.app: True, False (listed, but none may host), or None (not known)."""
        seen_any = False
        transport = getattr(self, "transport", None)
        peers_seen = getattr(transport, "peers_seen", None)
        if not callable(peers_seen):
            return None
        for world_id in world_ids:
            try:
                peers = peers_seen(str(world_id).lower())
            except Exception:   # noqa: BLE001
                peers = None
            if peers is None:
                continue
            seen_any = True
            if any(isinstance(peer, dict) and peer.get("mayHost") is not False for peer in peers):
                return True   # mayHost None: an older sharever.app that doesn't say, so it may
        return False if seen_any else None

    def has_save(self, world_id, sha256):
        """True when this PC holds the save with ``sha256``: as its newest crew copy, or as the package it
        made itself as host (a former host's own latest save is the latest save, whatever the epoch now)."""
        copy = self.copy_for(world_id)
        if copy and str(copy.get("sha256") or "").lower() == str(sha256 or "").lower():
            return True
        return self._own_package(world_id, sha256) is not None

    def _own_package(self, world_id, sha256):
        sender = self.sender
        finder = getattr(sender, "package_for", None)
        if not callable(finder) or not sha256:
            return None
        try:
            return finder(world_id, sha256)
        except Exception:   # noqa: BLE001
            return None

    def _is_checkpoint(self, world_id, sha256):
        """The crew checkpoint kept here (replication.ReplicaStore.checkpoint, whatever its age) when it is the
        package with ``sha256``, else None."""
        finder = getattr(self.store, "checkpoint", None)
        if not callable(finder) or not sha256:
            return None
        try:
            held = finder(world_id, any_age=True)
        except (ValueError, TypeError, OSError):
            return None
        return held if held is not None and held["sha256"] == str(sha256).lower() else None

    def use_checkpoint(self, world_id, info):
        """Clear and start here may continue from the crew checkpoint sharever.app lists (``info`` from
        crew_checkpoints.read), when this PC holds it; None forgets it."""
        if info:
            self.checkpoint_info[str(world_id).lower()] = dict(info)
        else:
            self.checkpoint_info.pop(str(world_id).lower(), None)

    def newer_checkpoint(self, world_id, picked):
        """The crew checkpoint kept here to continue from instead of ``picked`` ((path, sha256, size) or None): only
        one sharever.app lists (no newer one than it knows) that is newer than ``picked`` and than this PC's last
        final save. None otherwise, and always while sharever.app doesn't take checkpoints."""
        info = self.checkpoint_info.get(str(world_id).lower())
        finder = getattr(self.store, "checkpoint", None)
        if not info or not callable(finder):
            return None
        try:
            held = finder(world_id)
        except (ValueError, TypeError):
            return None
        if held is None or held["seq"] > info["seq"]:
            return None
        if held["seq"] == info["seq"] and info.get("sizeBytes") not in (None, held["size"]):
            return None   # the same number, another package: not the checkpoint sharever.app lists
        # sharever.app says which package it is (sha256, hostEpoch; both optional): a stale checkpoint kept here
        # (another package, a lower seq, an older epoch) is never offered. Without them, as before.
        named, epoch = info.get("sha256"), info.get("hostEpoch")
        if named is not None and held["sha256"] != named:
            return None
        if epoch is not None and held["hostEpoch"] != epoch:
            return None
        if (named is not None or epoch is not None) and held["seq"] != info["seq"]:
            return None
        rank = (0, 0)
        if picked is not None:
            rank = None
            sha = str(picked[1] or "").lower()
            for item in self.store.copies(world_id):
                if item["sha256"] == sha:
                    rank = (item["hostEpoch"], item["seq"])
                    break
            mine = (getattr(self.sender, "latest", None) or {}).get(str(world_id).lower()) or {}
            packed = (getattr(self.sender, "packed", None) or {}).get(str(world_id).lower())
            if rank is None and mine.get("sha256") == sha and packed:
                rank = tuple(packed)
        if rank is None or (held["hostEpoch"], held["seq"]) <= rank:
            return None
        log.info("Start here: continuing from the crew checkpoint on this PC, newer than its last final save")
        return held

    def _target(self, world_id, latest=None):
        """The SHA-256 of the world's latest save as sharever.app names it, or None when unknown."""
        if latest and latest.get("sha256"):
            return str(latest["sha256"]).lower()
        known = (self.known.get(str(world_id).lower()) or {}).get("latest")
        return str(known["sha256"]).lower() if known and known.get("sha256") else None

    def fetch_latest(self, world_id, latest, callback, *, request=True, quiet=False):
        """Get the world's latest save from a crew PC ahead of Start ("Get latest save").

        ``latest`` is {"sha256", "sizeBytes", "hostEpoch"} as sharever.app lists it. ``callback(error text
        or None, code)`` on the UI thread: code "here" when this PC already has it, "fetched" when it came
        now, "no_peer" when no crew PC with it is online. Returns False while another start or fetch runs."""
        if self.starting is not None or not self.can_pull:
            return False
        if self.has_save(world_id, latest.get("sha256")):
            callback(None, "here")
            return True
        self.starting = self.fetching = world_id

        host = (self.known.get(str(world_id).lower()) or {}).get("host")

        def got(_, failure):
            self.starting = self.fetching = None
            self.pulling = None
            self.cancelled.discard(str(world_id).lower())
            try:
                report(failure)
            finally:
                queued, self.queued = self.queued, None
                if queued is not None:   # a Start pressed while this fetch ran goes on now
                    world, answer, options = queued
                    self.waiting.pop(str(world).lower(), None)
                    answered = []

                    def once(*reply):
                        answered.append(reply)
                        answer(*reply)

                    if not self.start_here(world, once, **options) and not answered:
                        answer(None, "Connect couldn’t start it right now. Try again in a moment.", "busy")

        def report(failure):
            self.failed.pop(str(world_id).lower(), None)
            if failure is None:
                self.not_offered.pop(str(world_id).lower(), None)
                self.copied(world_id, latest)
                callback(None, "fetched")
            elif isinstance(failure, Interrupted):
                self.failed[str(world_id).lower()] = interrupted_text(host, failure.progress)
                callback(self.failed[str(world_id).lower()], "interrupted")
            elif isinstance(failure, NoPeer):
                if quiet and isinstance(failure, (NotOffered, NotReachable)):
                    # The background look found nothing sent to it: no alarm, but a trace (0.4.9: silent).
                    self._log_not_offered(str(world_id).lower(), type(failure).__name__)
                    callback(None, "not_sent")
                    return
                self.failed[str(world_id).lower()] = self.no_peer_text(world_id, host, failure)
                callback(self.failed[str(world_id).lower()], "cancelled" if isinstance(failure, Cancelled) else
                         "busy" if isinstance(failure, Busy) else "no_peer")
            elif isinstance(failure, world_handoff.HandoffError):
                callback(str(failure), "copy")
            else:
                log.warning("The latest crew save couldn’t be fetched (%s)", type(failure).__name__,
                            exc_info=(type(failure), failure, failure.__traceback__))
                callback(trouble(failure, "Connect couldn’t get the newest save."), "copy")

        self.pulling = (world_id, None)
        self.spawn(lambda: self._pull(world_id, latest, request, quiet), got)
        return True

    def put_in_place(self, world_id, latest, callback):
        """Get ready to host (0.4.8): verify the latest save kept here and make it this PC's copy of the
        world, without claiming the host. ``callback(package, error)`` on the UI thread. False when it
        can't run now (busy, or no server files)."""
        from .server_preparation import lock_policy

        install = self.install()
        if install is None or self.starting is not None:
            return False
        sha = str((latest or {}).get("sha256") or "").lower()
        engine = self.engine

        def waiting(text):
            self.waiting[str(world_id).lower()] = text

        def work():
            try:
                with lock_policy("putting the save in place", wait=True, report=waiting):
                    own = self._own_package(world_id, sha)
                    copy = self.copy_for(world_id)
                    if own is not None:
                        path, size = own, (latest or {}).get("sizeBytes")
                    elif copy and str(copy.get("sha256") or "").lower() == sha:
                        path, size = copy["path"], copy["size"]
                    else:
                        raise world_handoff.HandoffError("The newest save isn’t on this PC yet. Try again.")
                    package = world_handoff.read_package(path, sha256=sha, size=size)
                    if package.world_id != str(uuid.UUID(world_id)):
                        raise world_handoff.HandoffError("This copy belongs to a different world.")
                    epoch = (latest or {}).get("hostEpoch")
                    if isinstance(epoch, int) and package.host_epoch != epoch:
                        raise world_handoff.HandoffError("This copy isn’t the world’s newest save. Nothing was "
                                                         "changed.")
                    try:
                        engine.import_handover(install, package, latest=True)
                    except StaleHandoff:
                        pass   # this PC already holds the same or a newer save of it
                    return package
            finally:
                self.waiting.pop(str(world_id).lower(), None)

        return bool(self.submit(work, callback))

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

    def older_copy(self, world_id):
        """{"path", "sha256", "size", "savedAt", "hostEpoch"} of the save here that going on without the world's
        newest one starts from: the newest of the crew copy, this PC's own last save as host, and a crew checkpoint
        sharever.app lists. None when this PC has none."""
        item = self.store.newest(world_id)
        mine = (getattr(self.sender, "latest", None) or {}).get(str(world_id).lower())
        path = self._own_package(world_id, mine.get("sha256")) if mine else None
        if path is not None and (item is None or ((mine.get("hostEpoch") or 0, saved_stamp(mine.get("savedAt")) or 0)
                                                  > (item["hostEpoch"], saved_stamp(item.get("savedAt")) or 0))):
            item = {"path": path, "sha256": mine["sha256"], "size": mine["sizeBytes"], "savedAt": mine.get("savedAt"),
                    "hostEpoch": mine.get("hostEpoch") or 0}
        picked = (item["path"], item["sha256"], item["size"]) if item is not None else None
        return self.newer_checkpoint(world_id, picked) or item

    def lost(self, world_id, latest):
        """True when sharever.app says no PC in the world has ``latest``, its newest save, anymore (latestSaveHeld),
        and it isn't on this PC either."""
        return (isinstance(latest, dict) and latest.get("held") is False
                and not self.has_save(world_id, latest.get("sha256"))
                and self._is_checkpoint(world_id, latest.get("sha256")) is None)

    def remember(self, world_id, latest, host=None, saved=None, online=None):
        """What sharever.app says is the world's newest save (worlds/snapshots), for the save line.

        ``saved`` is True when some PC has saved the world even though no copy for the crew is listed
        (``latest`` None), e.g. a host on 0.4.4 whose last save never went out. ``online``: whether the PC
        that hosted it last is online now (sharever.app's hostOnline), None when unknown."""
        self.known[str(world_id).lower()] = {"latest": latest, "host": host, "saved": saved, "online": online,
                                             "checked": self.now()}
        reports = getattr(self, "reports", None)
        if isinstance(latest, dict) and isinstance(latest.get("hostEpoch"), int) and reports is not None:
            reports.epoch_now(world_id, latest["hostEpoch"])   # reports from before the newest save's host go

    def online(self, world_id):
        """sharever.app's hostOnline for the PC with the newest save, only while it is fresh (ONLINE_FRESH);
        None when unknown or old. False is not proof: that PC's player may appear offline. So False never
        stops a copy: Connect tries over Sharever Network anyway (final8 two-PC test)."""
        known = self.known.get(str(world_id).lower()) or {}
        if known.get("online") is None or self.now() - (known.get("checked") or 0) > ONLINE_FRESH:
            return None
        return known["online"]

    def _try_anyway(self, world_id, host, request):
        """sharever.app doesn't show the PC with the save online (or its answer is old): say so plainly and try
        over Sharever Network all the same, within the usual bounded waits."""
        online = self.online(world_id)
        if not request or online is True:
            return
        log.info("Receive save: sharever.app %s the PC with the save online; trying over Sharever Network anyway",
                 "doesn't show" if online is False else "can't confirm")
        self.waiting[str(world_id).lower()] = unconfirmed_text(host)   # cleared when the try ends

    def no_peer_text(self, world_id, host, failure=None):
        """Why the newest save didn't come: this PC is busy, the PC with it is online but hasn't shared it
        yet, or it is offline. "Isn't online" only when sharever.app says so (0.4.8: the PC was online)."""
        if isinstance(failure, Busy):
            return busy_text(failure.visiting)
        if isinstance(failure, Cancelled):
            return CANCELLED
        online = self.online(world_id)
        if online is False and isinstance(failure, (NotOffered, NotReachable)):
            return offline_text(host)   # sharever.app doesn't show it online, and it didn't answer either
        if isinstance(failure, NotOffered):
            return ask_send_text(host) if online is True else connecting_text(host)
        return connecting_text(host) if isinstance(failure, NotReachable) or online is None else waiting_text(host)

    def status(self, world_id, now=None):
        """One plain line about the world's saves for its row and Details, or "" when crew hosting isn't on.

        On the PC that hosts it: whether the crew has its last save. On a crew PC: whether this PC has the
        newest save, or where it is and that it's on its way."""
        if not self.available:
            return ""
        world_id = str(world_id).lower()
        if world_id in self.waiting:
            return self.waiting[world_id]
        if self.hosts(world_id):
            return self._host_status(world_id, now)
        copy = self.copy_for(world_id)
        known = self.known.get(world_id)
        host = (known or {}).get("host")
        where = pc_words(host, "another crew PC")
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
                return "No save yet"
            when = saved_ago(latest.get("savedAt"), now)
            if self.has_save(world_id, latest.get("sha256")):
                return "Latest save on this PC ✓" + (f" · {when}" if when else "")
            if self.lost(world_id, latest):
                older = self.older_copy(world_id)
                when = saved_ago(older.get("savedAt"), now) if older else ""
                return LOST + (f" · Your copy is from {when}" if when else "" if older else " · No copy on this PC")
            # Not "getting it…": nothing comes over in the background (final8). Start or Get newest save asks.
            return f"Newer save on {where}" + (f" ({when})" if when else "") + ": not here yet"
        when = saved_ago(copy.get("savedAt"), now) if copy else ""
        return f"Your copy is from {when}" if when else "No copy on this PC yet"

    def card_status(self, world_id, now=None, running_on=None):
        """Where the world's save is, in one short line for its Worlds card, or "" when crew hosting isn't on.
        Only a status: the card's line opens nothing (the owner, build12); the world page shows the saves.

        "Newest save here · 5 days ago", "Newest save on Anna’s PC", "No copy on this PC yet". ``running_on`` is the PC the world runs on
        now when that isn't this one: its newest save is there."""
        if not self.available:
            return ""
        world_id = str(world_id).lower()
        pulling = self.pulling if self.pulling and str(self.pulling[0]).lower() == world_id else None
        if pulling or world_id in self.waiting:
            done = pulling[1] if pulling else None
            return "Getting the save" + (f" · {int(done * 100)}%" if done is not None else "")
        copy = self.copy_for(world_id)
        mine = saved_ago(copy.get("savedAt"), now) if copy else ""
        if self.hosts(world_id) and running_on is None:
            sender = self.sender
            pending = getattr(sender, "final_pending", None)
            if callable(pending) and pending(world_id):
                return "Saving the final copy…"
            when = newest_time((getattr(sender, "latest", None) or {}).get(world_id),
                               (getattr(sender, "checkpoint_latest", None) or {}).get(world_id), copy,
                               run_save(getattr(self, "engine", None), world_id))
            if when is None:
                return "No save yet"
            when = saved_ago(when, now)
            return "Newest save here" + (f" · {when}" if when else "")
        known = self.known.get(world_id)
        where = pc_words(running_on if running_on is not None else (known or {}).get("host"), "another crew PC")
        if running_on is not None:
            return f"Newest save on {where}"
        if known is not None:
            latest = known.get("latest")
            if latest is None:
                if copy and copy.get("savedAt"):
                    return f"Newest save here · {mine}"
                return f"Newest save on {where}" if known.get("saved") else "No save yet"
            when = saved_ago(latest.get("savedAt"), now)
            if self.has_save(world_id, latest.get("sha256")):
                return "Newest save here" + (f" · {when}" if when else "")
            if latest.get("held") is False:
                return LOST
            return f"Newest save on {where}"
        return f"Saved here {mine}" if mine else "No copy on this PC yet"

    def _host_status(self, world_id, now):
        sender = self.sender
        pending = getattr(sender, "final_pending", None)
        if callable(pending) and pending(world_id):
            return "Stopping · saving the final copy…"
        latest = sender.latest.get(world_id) if sender is not None else None
        when = saved_ago(latest["savedAt"], now) if latest else ""
        run = getattr(self.engine, "run", None)
        if run is not None and getattr(run, "world", None) == uuid.UUID(world_id).hex:
            return "Running here · your crew gets the save at Save and stop"
        state, error = sender.copy_state(world_id) if sender is not None else (None, "")
        saved = f"Saved {when}" if when else "Saved"
        if state == "confirmed":
            return f"{saved} · crew has a copy ✓"
        if state == "lost":
            return f"{saved} on this PC · {CREW_LOST_COPY}"
        if state == "sending":
            return f"{saved} · checking the save and connecting…"
        if state == "sent":
            # Offered: it moves only while a crew PC fetches it, and the line says so, never "sending…" for
            # hours with nobody fetching (0.4.8: Test3 showed "sending" for 5 h while the crew's PC was off).
            seed = getattr(sender, "seeds", {}).get(world_id)
            transport = getattr(sender, "transport", None)
            sha = getattr(seed, "sha256", None)
            progress = transfer_progress(transport, world_id, "send", sha) if transport is not None else None
            if progress is not None and progress < 1:
                return f"{saved} · sending to your crew… {int(progress * 100)}%"
            if transport is not None and transfer_delivered(transport, world_id, sha):
                return f"{saved} · delivered, waiting for the crew PC to confirm…"
            return f"{saved} · offered, waiting for a crew PC to take it"
        if state == "failed":
            return f"{saved} · {error}" if error else f"{saved} · not sent"
        if state == "held":
            return f"{saved} on this PC · your crew gets it with Start or Send save to…"
        return f"{saved} on this PC" if latest else "Your crew gets the save at Save and stop"

    def start_asked(self, world_id):
        """A Start that isn't start_here's own is asked for (social_qt): see take_back."""
        if self.asking_back == str(world_id).lower():
            return lambda: self._drop_back(world_id)
        own = self.starting is not None and str(self.starting).lower() == str(world_id).lower()
        return (lambda: None) if own else self.take_back(world_id)

    def request_back(self, world_id, seq, ask):
        """The start of a world this PC became the host of with an earlier try, going back to its save ``seq`` first.
        ``ask()`` sends the usual request; returns what it does. Raises OSError when the choice can't be noted."""
        self.engine.expect_back(world_id, seq)
        self.asking_back = str(world_id).lower()
        try:
            return ask()
        finally:
            self.asking_back = None

    def _drop_back(self, world_id):
        """No going back with the next start (ArkHosting.expect_back). Returns what brings the choice back."""
        keep = getattr(self.engine, "expect_back", None)
        note = self.engine.expected_back(world_id) if callable(keep) else None
        if note is None:
            return lambda: None

        def write(seq):
            try:
                keep(world_id, seq)
            except OSError:
                log.warning("The note of a save to go back to couldn’t be changed")

        write(None)
        return lambda: write(note["seq"])

    def take_back(self, world_id):
        """Another Start is pressed: the older save chosen for an earlier one never comes in with it. Returns what puts
        that choice back, for when sharever.app says no (the earlier start may still be on its way)."""
        back = self._drop_back(world_id)
        keep = getattr(self.engine, "expect_save", None)
        note = self.engine.expected_save(world_id) if callable(keep) else None
        if note is None or note.get("void"):
            return back

        def write(value):
            try:
                keep(world_id, value)
            except OSError:
                log.warning("The note of a save to bring in couldn’t be changed")

        def put_back():
            back()
            if self.engine.expected_save(world_id) == {**note, "void": True}:
                write(note)

        write({**note, "void": True})
        return put_back

    def start_here(self, world_id, callback, *, continue_from_last=False, need_copy=True, latest=None, back_to=None):
        """Get the newest save when this PC lacks it, bring it in, then claim the host: one click.
        ``callback(epoch, error text, error code)`` on the UI thread. Returns False when it can't start now
        (another one runs, a world runs here, no server files).

        ``latest`` is the world's newest save as sharever.app lists it (worlds/snapshots). When this PC
        doesn't have it, it comes from a crew PC first ("Newer save on …: getting it… 45%"), is verified,
        and only then is the host claimed. Without it, sharever.app's needs_latest_save answer names the
        save to fetch the same way. Without ``need_copy`` (a world started from the sharever.app list) a
        PC with no copy claims right away: a world that never ran needs none.

        ``back_to``: the seq of the save here the world goes back to with this start (ArkHosting.expect_back)."""
        if (self.starting is not None and self.fetching is not None and self.queued is None and self.available):
            # A save is being fetched in the background: this Start waits for it instead of failing (0.4.8).
            self.queued = (world_id, callback, {"continue_from_last": continue_from_last, "need_copy": need_copy,
                                                "latest": latest, "back_to": back_to})
            self.waiting[str(world_id).lower()] = "Waiting for the save to arrive…"
            return True
        if self.starting is not None or not self.available:
            return False
        self.waiting.pop(str(world_id).lower(), None)
        engine = self.engine
        if engine.run is not None:
            callback(None, "Save and stop the world running on this PC first.", "busy")
            return False
        install = self.install()
        if install is None:
            callback(None, NOT_READY, "not_ready")
            return False
        own = (getattr(self.sender, "latest", None) or {}).get(str(world_id).lower())
        if (self.store.newest(world_id) is None and need_copy and latest is None
                and (own is None or self._own_package(world_id, own.get("sha256")) is None)):
            callback(None, "There’s no copy of this world on this PC yet.", "no_copy")
            return False
        self.starting = world_id
        if back_to is not None:
            engine.spare_save(world_id, back_to)
        pulled = []
        own_again = []
        host = (self.known.get(str(world_id).lower()) or {}).get("host")
        target = [self._target(world_id, latest)]
        corr = uuid.uuid4().hex   # every line of this Start, the copy it waits for included (events.jsonl)
        with correlation(corr, world=world_id):
            known = self.known.get(str(world_id).lower()) or {}
            age = self.now() - known["checked"] if known.get("checked") is not None else None
            log.info("Start here: copy on this PC %s, newest save %s, its PC online per sharever.app: %s%s",
                     "yes" if self.store.newest(world_id) is not None else "no",
                     str(target[0])[:12] if target[0] else "unknown", known.get("online"),
                     f" ({age:.0f} s ago)" if age is not None else "")

        claim_state = {"package": None, "since": None, "before": None, "put_back": None}

        def expect(package):
            """The start sharever.app sends after its yes brings ``package`` in first, should this one not get to it."""
            keep = getattr(engine, "expect_save", None)
            if callable(keep):
                claim_state["before"] = engine.expected_save(world_id)
                keep(world_id, {"path": str(package.path), "sha256": package.sha256, "size": package.size,
                                "hostEpoch": package.host_epoch})

        def refused(code):
            """sharever.app said no: nothing changed on this PC. (An answer that never came may have been a yes.)"""
            from .social_qt import TRANSIENT
            package, keep = claim_state["package"], getattr(engine, "expect_save", None)
            if (code in TRANSIENT or package is None or not callable(keep)
                    or (engine.expected_save(world_id) or {}).get("sha256") != package.sha256):
                return
            try:
                keep(world_id, claim_state["before"])
            except OSError:
                log.warning("The note of a save to bring in couldn’t be taken back")

        def finish(epoch, error, code):
            from .social_qt import TRANSIENT
            if error and code not in TRANSIENT:
                if back_to is not None:
                    self._drop_back(world_id)
                    engine.spare_save(world_id, None)
                if claim_state["put_back"] is not None:
                    claim_state["put_back"]()
            with correlation(corr, world=world_id):
                if error:
                    log.warning("Start here ended: %s – %s", code or "error", error)
                else:
                    log.info("Start here ended: sharever.app accepted the start")
            self.starting = None
            self.pulling = None
            self.cancelled.discard(str(world_id).lower())
            self.waiting.pop(str(world_id).lower(), None)
            self.use_checkpoint(world_id, None)   # listed for this one Clear and start here, never a later start
            callback(epoch, error, code)

        def chosen():
            picked = chosen_save()
            if continue_from_last and (picked is None or picked[1] != target[0]):   # the newest save isn't here
                older = self.older_copy(world_id)
                return (older["path"], older["sha256"], older["size"]) if older is not None else picked
            checkpoint = self.newer_checkpoint(world_id, picked) if continue_from_last else None
            if checkpoint is not None:
                return checkpoint["path"], checkpoint["sha256"], checkpoint["size"]
            return picked

        def chosen_save():
            """(path, sha256, size) of the save to bring in: the latest one when this PC has it (its own
            package as former host, or a crew copy), else the newest crew copy."""
            sha = target[0]
            mine = (getattr(self.sender, "latest", None) or {}).get(str(world_id).lower())
            item = self.store.newest(world_id)
            if sha is None and item is None and mine is not None:
                sha = mine.get("sha256")   # nothing else here: this PC's own last save as host
            own = self._own_package(world_id, sha) if sha else None
            if own is not None:
                return own, sha, mine["sizeBytes"]
            named = self._is_checkpoint(world_id, sha)
            if named is not None:   # 2.14: a start from the checkpoint made it the world's latest save
                return named["path"], named["sha256"], named["size"]
            if item is None:
                return None
            return item["path"], item["sha256"], item["size"]

        def bring_in():
            from .server_preparation import lock_policy

            def waiting(text):
                self.waiting[str(world_id).lower()] = text

            try:
                with lock_policy("bringing in the save", wait=True, report=waiting):
                    return bring_in_locked()
            finally:
                self.waiting.pop(str(world_id).lower(), None)

        def bring_in_locked():
            item = chosen()
            if item is None:
                raise world_handoff.HandoffError("There’s no copy of this world on this PC yet.")
            package = world_handoff.read_package(item[0], sha256=item[1], size=item[2])
            if package.world_id != str(uuid.UUID(world_id)):
                raise world_handoff.HandoffError("This copy belongs to a different world.")
            is_latest = bool(target[0]) and package.sha256 == target[0]
            if package.kind == "checkpoint":
                # 2.14: checked, not brought in yet. sharever.app decides first (holds names it), so a refused
                # claim leaves this PC's files and records exactly as they were; place() brings it in after a yes.
                return package
            if continue_from_last and not is_latest:
                expect(package)   # an older save, a crew copy or this PC's own: sharever.app decides first here too
                return package
            if not is_latest and self._own_package(world_id, package.sha256) is not None:
                return package   # this PC's own save, not (yet) named the latest: sharever.app decides first
            try:
                engine.import_handover(install, package, latest=is_latest)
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
                elif isinstance(failure, Busy):
                    self.failed[str(world_id).lower()] = self.no_peer_text(world_id, host, failure)
                    finish(None, self.failed[str(world_id).lower()], "busy")
                elif isinstance(failure, Cancelled):
                    finish(None, CANCELLED, "cancelled")
                elif isinstance(failure, NoPeer):
                    self.failed[str(world_id).lower()] = self.no_peer_text(world_id, host, failure)
                    gone = self.online(world_id) is False and isinstance(failure, (NotOffered, NotReachable))
                    finish(None, self.failed[str(world_id).lower()], "host_offline" if gone else "needs_latest_save")
                elif isinstance(failure, world_handoff.HandoffError):
                    finish(None, str(failure), "copy")
                else:
                    log.warning("The latest crew save couldn’t be fetched (%s)", type(failure).__name__,
                                exc_info=(type(failure), failure, failure.__traceback__))
                    finish(None, trouble(failure, "Connect couldn’t get the newest save."), "copy")

            self.pulling = (world_id, None)   # nothing is claimed unless the save arrives intact
            self.spawn(lambda: self._pull(world_id, save, True, corr=corr), got)

        def claimed(epoch, error, code, latest=None):
            if code == "final_save_pending" and not continue_from_last:
                since = claim_state["since"] = claim_state["since"] if claim_state["since"] is not None else self.now()
                if str(world_id).lower() in self.cancelled:   # Cancel ends the wait for the final save (F4)
                    self.waiting.pop(str(world_id).lower(), None)
                    finish(None, CANCELLED, "cancelled")
                    return
                if self.now() - since < FINAL_SAVE_WAIT and self.spawn is not None:
                    self.waiting[str(world_id).lower()] = error
                    self._waited(world_id, error)
                    self.spawn(lambda: self._pause(world_id, FINAL_SAVE_RETRY), again)
                    return
            if claim_state["since"] is not None:
                self._waited(world_id, None)
            self.waiting.pop(str(world_id).lower(), None)
            if code == "needs_latest_save" and latest is not None and latest.get("sha256"):
                target[0] = str(latest["sha256"]).lower()
                if (not continue_from_last and not own_again and self._own_package(world_id, target[0]) is not None):
                    own_again.append(True)   # the latest save is this PC's own: bring it in, ask once more
                    start()
                    return
            if (code == "needs_latest_save" and not continue_from_last and latest is not None and self.can_pull
                    and not any(item.get("sha256") == latest.get("sha256") for item in pulled)
                    and len(pulled) < 2):
                pull(latest)
                return
            if code == "needs_latest_save" and latest is not None and not continue_from_last:
                # Don't promise a fetch that isn't coming: say what actually happened.
                error = (NEWER_AGAIN if pulled else
                         "This PC doesn’t have the newest save and can’t get it right now. Start the world on the "
                         "PC that hosted it last, or restart Connect and try again.")
            package = claim_state["package"]
            if not error and not code and package is not None and (
                    getattr(package, "kind", None) == "checkpoint"
                    or continue_from_last and package.sha256 != target[0]
                    or nothing_here(package)):
                place(epoch)   # sharever.app said yes: only now does the checkpoint, the older save, or this PC's own
                return         # last save while no file of the world is here, become the world's save here
            if error:
                refused(code)
            elif callable(getattr(engine, "expect_save", None)):
                engine.expect_save(world_id, None)   # this start goes on from what is here: no earlier choice counts
            finish(epoch, error, code)

        def nothing_here(package):
            """True when ``package`` is this PC's own last save as host, it wasn't brought in before the claim because
            sharever.app doesn't name it the latest (it never heard of it), and this PC has no file of the world where the
            start looks: its folder is gone, or only an old copy is there. The start went on "from what is here" then, was
            refused for having nothing, and so was every later one. sharever.app says yes to that claim only for the PC
            that hosted the world last, so its own last save is the one to go on from."""
            look = getattr(engine, "keeps_save_of", None)
            if (continue_from_last or getattr(package, "kind", None) == "checkpoint" or package.sha256 == target[0]
                    or not callable(look) or self._own_package(world_id, package.sha256) is None):
                return False
            try:
                return look(world_id, [str(install)]) is False
            except Exception:   # noqa: BLE001
                log.exception("Start here: whether this PC keeps the world's save couldn't be read")
                return False

        def place(epoch):
            """Bring the claimed checkpoint (or the older save) in (a worker), then end the Start. Its host epoch may be a
            retired one: it goes in all the same (latest=True), and the files here are kept first."""
            package = claim_state["package"]
            if package.kind == "checkpoint":
                try:
                    expect(package)
                except OSError:
                    log.warning("The checkpoint this start goes on from couldn’t be noted")

            def work():
                from .server_preparation import lock_policy

                def waiting(text):
                    self.waiting[str(world_id).lower()] = text

                try:
                    with lock_policy("bringing in the save", wait=True, report=waiting):
                        if back_to is not None and engine.expected_back(world_id) is None:
                            return   # the start came first: it brought this in and went back already
                        try:
                            engine.import_handover(install, package, latest=True)
                        except StaleHandoff:   # this PC already holds the same or a newer save of it
                            engine.expect_save(world_id, None)
                finally:
                    self.waiting.pop(str(world_id).lower(), None)

            def placed(_, failure):
                if failure is not None:
                    log.warning("Start here: the save couldn’t be brought in (%s)", type(failure).__name__,
                                exc_info=(type(failure), failure, failure.__traceback__))
                    finish(None, not_placed(package, failure), "copy")
                    return
                if package.kind != "checkpoint":
                    finish(epoch, None, None)
                    return
                forget = getattr(self.store, "forget_checkpoint", None)
                if callable(forget):
                    try:
                        forget(world_id)   # it is this PC's save of the world now, never a checkpoint again
                    except Exception:   # noqa: BLE001
                        log.exception("The used checkpoint couldn’t be removed")
                # sharever.app made it the world's latest save but lists it (worlds/snapshots) only once its new
                # host reports it: an ordinary final save report, never kind "checkpoint".
                reports = self.reports
                if reports is not None:
                    try:
                        reports.source(world_id, {"sha256": package.sha256, "sizeBytes": package.size,
                                                  "hostEpoch": epoch, "savedAt": package.created_at},
                                       final=True, seq=package.seq)
                    except Exception:   # noqa: BLE001
                        log.exception("The save this PC started from couldn’t be reported")
                finish(epoch, None, None)

            if not self.submit(work, placed):
                finish(None, not_placed(package, None), "copy")

        def again(*_):
            if str(world_id).lower() in self.cancelled:   # cancelled during the pause: no further claim
                claimed(None, CANCELLED, "final_save_pending")
                return
            brought_in(claim_state["package"], None)

        def brought_in(package, error):
            if error is not None:
                # A refusal says itself what is wrong; anything else goes to the log whole, so a report shows the reason.
                text = str(error) if isinstance(error, world_handoff.HandoffError) and str(error) else trouble(
                    error, "Connect couldn’t use your copy of this world.")
                log.warning("Start here: this PC’s copy couldn’t be used (%s)", type(error).__name__,
                            exc_info=(type(error), error, error.__traceback__))
                finish(None, text, "copy")
                return
            claim_state["package"] = package
            if not continue_from_last and claim_state["put_back"] is None:
                claim_state["put_back"] = self.take_back(world_id)
            # 2.12: the save verified in place goes with the claim, so sharever.app needn't guess
            holds = {"sha256": package.sha256, "sizeBytes": package.size} if package is not None else None
            if back_to is not None:
                try:
                    engine.expect_back(world_id, back_to)
                except OSError as failure:   # never a start that would go on from the save the player leaves
                    finish(None, trouble(failure, "Connect couldn’t note the save to go back to."), "copy")
                    return
            if not self.social.claim_host(world_id, continue_from_last, claimed, holds=holds):
                refused("unlinked")
                finish(None, "Sign in to Sharever first.", "unlinked")

        def start():
            if engine.run is not None:
                finish(None, "Save and stop the world running on this PC first.", "busy")
            elif chosen() is None:   # nothing to bring in: claim (need_copy=False only)
                brought_in(None, None)
            elif not self.submit(bring_in, brought_in):
                finish(None, "Connect is busy with another step. Try again in a moment.", "busy")
                return False
            return True

        def begin():
            named = latest
            newer = getattr(self.sender, "newer_than", None)
            if callable(newer) and not continue_from_last:
                mine = newer(world_id, named or (self.known.get(str(world_id).lower()) or {}).get("latest"))
                if mine is not None:   # sharever.app still names the save before this PC's last one: never that one again
                    log.info("Start here: this PC's own last save is newer than the one sharever.app names")
                    named, target[0] = mine, mine["sha256"]
            if (named is not None and named.get("sha256") and not continue_from_last and self.can_pull
                    and not self.has_save(world_id, named["sha256"])
                    and self._is_checkpoint(world_id, named["sha256"]) is None):
                pull(named)   # the newest save first: Start never brings in an older copy
                return True
            return start()

        unsent = getattr(self.sender, "unsent", None)
        if continue_from_last or self.spawn is None or not callable(unsent) or not unsent(world_id):
            return begin()
        # A save gone back to a moment ago isn't packed yet: a second or two, then this start goes on from it.
        self.sender.want(world_id)
        self.waiting[str(world_id).lower()] = GETTING_READY
        since = self.now()

        def waited(*_):
            if str(world_id).lower() in self.cancelled:
                finish(None, CANCELLED, "cancelled")
            elif unsent(world_id) and self.now() - since < OWN_SAVE_WAIT:
                self.spawn(lambda: self._pause(world_id, 1), waited)
            else:
                self.waiting.pop(str(world_id).lower(), None)
                begin()

        self.spawn(lambda: self._pause(world_id, 1), waited)
        return True
