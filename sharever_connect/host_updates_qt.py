"""Mods part E, Qt side: the server mod updates of the worlds this PC hosts, for their Mods tab (boards 18, 19).

One per window (``HostUpdates.attach(ctx)``, kept as ctx.host_updates). It follows the Mods model (ctx.client_mods:
which worlds this PC hosts, their mod lists, Steam's newest versions) and the hosting state (ctx.hosting: an ARK
server running here, a start on its way, a start that failed). Everything that reads or moves files runs on worker
threads (host_updates); the results come back on the GUI thread.

Update between sessions: while no ARK server runs here and no start is on its way, the newer versions of an
"auto" world's mods go in by themselves, one at a time, keeping the old files, but only when those fit in the
old-version store and the drive has room for the downloads; otherwise the Mods tab asks (Apply). A start always
wins: the update stops before the next file moves, and the rest waits for the next stop.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from .client_mods import SERVER_RUNNING, folder_size
from .client_mods_qt import Job
from .host_updates import (AUTO, ASK, Choices, HostWorkshop, changes, forget_world, guard_for, room_for, roll_back,
                           space_for, update, world_report)
from .mod_store import CHANGED
from .preparation_io import PrepareCancelled, PrepareError

log = logging.getLogger(__name__)

RETRY_S = 30 * 60          # an automatic update that failed tries again after this long
REPORT_FOR = 10            # seconds a world report waits to be sent, like the reports after a command
SERVER_CHECK_MS = 60_000   # while an ARK server Connect didn’t start runs here: when it closed, looked at this often
STARTING = ("starting", "preparing", "stopping")   # a web world's status while a start or a stop goes on
CHECK_FAILED = ("did not match its staged files", CHANGED.split("{")[0])


def day_text(timestamp):
    """ "19 Dec" for a Unix time, "" when unknown."""
    try:
        moment = datetime.fromtimestamp(float(timestamp))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    from .words import short_day
    return short_day(moment)


@dataclass(frozen=True)
class Facts:
    """What the Mods tab shows for one world this PC hosts, read on a worker thread."""

    mode: str = AUTO
    found: tuple = ()           # host_updates.Change: a newer version on Steam, in load order
    held: frozenset = frozenset()   # mod ids kept exactly as installed (Ask first, a roll back), for every world here
    history: dict = field(default_factory=dict)   # {mod id: host_updates.History entry} for the world's mods
    kept: frozenset = frozenset()   # {(mod id, version)} the old-version store keeps
    protected: tuple = ()       # ((mod id, version, (world id, …)), …): kept versions a world last ran well with
    lost: tuple = ()            # ((mod id, (world id, …)), …): such a copy failed its check and was removed (M36)
    used: int = 0               # bytes the old-version store keeps
    limit: int = 0
    room: object = None         # host_updates.Room: keeping the old files needs more room
    short: object = None        # host_updates.Short: the drive lacks room for the downloads

    @property
    def waiting(self):
        """The changes that wait for the host's Apply (Ask first, a roll back, no room to keep the old files)."""
        if self.mode == ASK or self.room is not None or self.short is not None:
            return self.found
        return tuple(item for item in self.found if item.id in self.held)


@dataclass
class HostJob(Job):
    """An update or a roll back under way (client_mods_qt.Job: which mod, bytes, speed)."""

    auto: bool = False          # started by itself (Update between sessions)
    rollback: bool = False
    yielded: bool = False       # a start needed the server files: the rest waits for the next stop
    stopped: bool = False       # the host pressed Cancel
    base: int = 0               # bytes in Steam's download folder when this mod began
    size: int | None = None     # this mod's download size


@dataclass(frozen=True)
class Problem:
    """Why the last update or roll back of a world stopped."""

    title: str
    text: str
    check: bool = False         # its files failed the check: nothing was changed
    rollback: bool = False      # a roll back stopped


@dataclass(frozen=True)
class StartFailure:
    """A start of the world failed after its mods changed here (board 19)."""

    at: float
    reason: str
    step: int
    changed: tuple              # ((mod id, history entry), ...), the newest change first
    back: dict                  # {mod id: version} that can go back without a download


class HostUpdates(QObject):
    changed = Signal()
    finished = Signal(str, object)    # (world id, (problem or None, [(id, old, new)], roll back)) after a job
    _done = Signal(object, object)    # (callback, result), emitted on a worker thread

    @classmethod
    def attach(cls, ctx):
        """The one HostUpdates of this window, made on first use."""
        found = getattr(ctx, "host_updates", None)
        if isinstance(found, cls):
            return found
        made = cls(ctx)
        try:
            ctx.host_updates = made
        except AttributeError:
            pass
        return made

    def __init__(self, ctx, *, server_running=None, now=time.time, workshop=None):
        window = getattr(ctx, "window", None)
        super().__init__(window if isinstance(window, QObject) else None)
        self.ctx = ctx
        self.model = getattr(ctx, "client_mods", None)
        self.now = now
        self.server_running = server_running or _server_running
        self.make_workshop = workshop or HostWorkshop
        self.workshops = {}      # server folder -> HostWorkshop (its checked-files cache lives on)
        self.facts = {}          # world id -> Facts
        self.worlds = {}         # world id -> worlds/list entry (name, status, who hosts)
        self.sizes = {}          # (mod id, version) -> bytes on disk (host_updates.changes)
        self.job = None
        self.errors = {}         # world id -> Problem
        self.tried = {}          # world id -> when an automatic update last stopped on a problem
        self.paused = set()      # world ids whose automatic update the host cancelled (this session)
        self.dismissed = set()   # (world id, failure time): a start failure card closed
        self.proven = set()      # (world id, run) whose mods were marked as having run fine
        self.protected_seen = set()   # world ids the mod store kept versions for, at the last look
        self.server_up = False   # an ARK server of the hosting folder runs (also one Connect didn't start)
        self.closed = False
        self.looking = False
        self.again = False
        self.quick = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-host-mods")
        self.slow = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-host-mods-update")
        self._done.connect(lambda callback, result: None if self.closed else callback(result))
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.look)
        # An ARK server Connect didn't start changes nothing in hosting's evidence (no run of its own), so no
        # hosting change says when it closes: while one runs, one look a minute notices that (build23 review).
        self.server_check = QTimer(self)
        self.server_check.setSingleShot(True)
        self.server_check.setInterval(SERVER_CHECK_MS)
        self.server_check.timeout.connect(self.look_soon)
        changed = getattr(self.model, "changed", None)
        if changed is not None and hasattr(changed, "connect"):
            changed.connect(self.look_soon)
        hosting_changed = getattr(getattr(ctx, "hosting", None), "changed", None)
        if hosting_changed is not None and hasattr(hosting_changed, "connect"):
            hosting_changed.connect(self.hosting_changed)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)

    # Reading ----------------------------------------------------------------------------------------
    def _run(self, pool, work, callback):
        def run():
            try:
                result = work()
            except Exception:   # never let a worker error vanish
                log.exception("Host mod updates work failed")
                result = None
            if not self.closed:
                self._done.emit(callback, result)
        pool.submit(run)

    def workshop(self, root):
        root = Path(root)
        if root not in self.workshops:
            self.workshops[root] = self.make_workshop(root)
        return self.workshops[root]

    def root(self):
        return self.model.server_root() if self.model is not None else None

    def hosted(self):
        """{world id: mod ids} of the worlds this PC hosts whose mod lists are known."""
        model = self.model
        if model is None:
            return {}
        return {world: numbers for world, (numbers, _) in model.lists.items() if world in model.hosted}

    def track(self, worlds):
        """sharever.app's worlds (worlds/list entries): names, and which one runs or starts here."""
        self.worlds = {world["worldId"]: world for world in worlds
                       if isinstance(world, dict) and isinstance(world.get("worldId"), str)}
        self.hosting_changed()

    def gone_worlds(self, candidates):
        """Of ``candidates``, the world ids (lowercase) sharever.app answered for definitely: deleted there (the
        heartbeat's deletedWorlds, kept by the hosting engine). Read here, on the UI thread. Never a world that is
        merely missing from a list, nor one another PC hosts now (it may come back here: its kept mod versions
        stay protected), nor anything without a definite answer."""
        engine = getattr(getattr(self.ctx, "hosting", None), "engine", None)
        deleted = getattr(engine, "web_deleted", None)
        if not callable(deleted):
            return set()
        gone = set()
        for world_id in candidates:
            try:
                if deleted(world_id) is True:
                    gone.add(str(world_id).lower())
            except Exception:   # noqa: BLE001 - no definite answer: the record stays
                pass
        return gone

    def hosting_changed(self):
        if self.job is not None and not self.job.yielded and self.busy_here():
            self.job.yielded = True   # a start began: the update stops before the next file moves
            self.job.cancel.set()
            log.info("A mod update stepped aside for a start (code M58)")
        self.look_soon()

    def look_soon(self, *_):
        if not self.closed and not self.timer.isActive():
            self.timer.start()

    def look(self):
        if self.closed or self.model is None:
            return
        if self.looking:
            self.again = True
            return
        root, lists = self.root(), self.hosted()
        if root is None or not lists:
            if self.facts:
                self.facts = {}
                self.changed.emit()
            return
        workshop = self.workshop(root)
        details, sizes, server_running = dict(self.model.details), self.sizes, self.server_running
        ran = self.ran_fine(lists)
        asked = set(self.worlds) | set(lists) | self.protected_seen
        deleted = self.gone_worlds(asked)
        asked = {str(world_id).lower() for world_id in asked}
        running = str(ran[0]).lower() if ran else None
        self.looking = True

        def work():
            up = bool(server_running(root))
            protected = workshop.store.protected_worlds()
            for world_id in protected:
                if str(world_id).lower() in deleted and str(world_id).lower() != running:
                    forget_world(root, world_id)
            if ran:
                workshop.ran_fine(ran[0], lists.get(ran[0], ()))
            choices = Choices(root)
            modes = choices.worlds()
            history = workshop.history.entries()
            kept = workshop.store.entries()
            guarded = workshop.store.protected()
            lost = workshop.store.lost()
            used, limit = sum(item.size for item in kept), workshop.store.limit
            facts = {}
            for world_id, numbers in lists.items():
                found = tuple(changes(workshop, numbers, details, sizes))
                facts[world_id] = Facts(
                    mode=modes.get(world_id, {}).get("mode", AUTO), found=found,
                    held=choices.kept_as_installed(world_id, numbers),
                    history={number: history[number] for number in numbers if number in history},
                    kept=frozenset((item.id, item.version) for item in kept if item.id in numbers),
                    protected=tuple((item.id, item.version, guarded[(item.id, item.version)]) for item in kept
                                    if item.id in numbers and (item.id, item.version) in guarded),
                    lost=tuple((item["id"], tuple(item["worlds"])) for item in lost if item["id"] in numbers),
                    used=used, limit=limit, room=room_for(workshop.store, found),
                    short=space_for(root, workshop.store, found))
            return facts, up, frozenset(protected)

        def looked(result):
            if result is not None:
                facts, up, protected = result
                self.protected_seen = set(protected)
                if any(str(world_id).lower() not in asked for world_id in protected):
                    self.again = True   # a kept-for world not asked about yet: once more, with it
                result = facts, up
            self._looked(result)

        self._run(self.quick, work, looked)

    def _looked(self, result):
        self.looking = False
        if result is not None:
            self.facts, self.server_up = result
            self.changed.emit()
            self.auto()
        self.watch_server()
        if self.again:
            self.again = False
            self.look_soon()

    def ran_fine(self, lists):
        """(world id, run) when a hosted world runs here and is ready, once per run: its mods worked."""
        hosting = getattr(self.ctx, "hosting", None)
        run = getattr(getattr(hosting, "engine", None), "run", None)
        world_id = getattr(getattr(run, "studio_scope", None), "world_id", None)
        phase = getattr(getattr(getattr(hosting, "evidence", None), "phase", None), "name", "")
        key = (world_id, id(run))
        if world_id in lists and phase in ("READY", "PLAYING") and key not in self.proven:
            self.proven.add(key)
            return key
        return None

    # What the Mods tab shows -------------------------------------------------------------------
    def name(self, world_id):
        world = self.worlds.get(world_id) or {}
        names = getattr(self.model, "names", {}) or {}
        return str(world.get("name") or names.get(world_id) or "").strip()

    def busy_here(self):
        """The name of the world that runs or starts on this PC ("a world" when unknown), or "" when none does:
        no server mod moves then."""
        hosting = getattr(self.ctx, "hosting", None)
        run = getattr(getattr(hosting, "engine", None), "run", None)
        if run is not None:
            return self.name(getattr(getattr(run, "studio_scope", None), "world_id", None)) or "a world"
        for world_id, world in self.worlds.items():
            if world.get("status") in STARTING and (world.get("hostIsThisDevice") or world.get("startingHere")):
                return self.name(world_id) or "a world"
        if getattr(hosting, "busy", False) or getattr(hosting, "web_progress", None):
            return "a world"
        if self.server_up:
            return "the ARK server"   # one Connect didn't start, or one still closing
        return ""

    def running_here(self, world_id):
        """True when ``world_id`` itself runs or starts on this PC."""
        hosting = getattr(self.ctx, "hosting", None)
        run = getattr(getattr(hosting, "engine", None), "run", None)
        if run is not None and getattr(getattr(run, "studio_scope", None), "world_id", None) == world_id:
            return True
        world = self.worlds.get(world_id) or {}
        return world.get("status") in ("running", *STARTING) and bool(world.get("hostIsThisDevice")
                                                                       or world.get("startingHere"))

    def job_for(self, world_id):
        return self.job if self.job is not None and self.job.world_id == world_id else None

    def failure(self, world_id):
        """StartFailure when the last start of ``world_id`` here failed after its mods changed, else None."""
        hosting = getattr(self.ctx, "hosting", None)
        failure = getattr(hosting, "start_failure", None)
        facts = self.facts.get(world_id)
        if (not isinstance(failure, dict) or facts is None
                or str(failure.get("worldId") or "").lower() != str(world_id).lower()):
            return None
        from .views.start_steps import SETTINGS, cancelled_words
        if cancelled_words(failure.get("reason")):
            return None   # the player cancelled it: no mod is to blame
        at, step = failure.get("at"), failure.get("step")
        if (not isinstance(at, (int, float)) or (world_id, at) in self.dismissed
                or not isinstance(step, int) or step < SETTINGS):
            return None   # a start that stopped while getting its files ready didn't run the new mods
        changed = sorted(((number, entry) for number, entry in facts.history.items()
                          if not entry["back"] and not entry["proven"] and entry["at"] <= at),
                         key=lambda pair: pair[1]["at"], reverse=True)
        if not changed:
            return None
        back = {number: entry["from"] for number, entry in changed if (number, entry["from"]) in facts.kept}
        return StartFailure(at, str(failure.get("reason") or ""), step, tuple(changed), back)

    def dismiss_failure(self, world_id):
        found = self.failure(world_id)
        if found is not None:
            self.dismissed.add((world_id, found.at))
            self.changed.emit()

    def title(self, number):
        return (self.model.title(number) if self.model is not None else "") or f"Mod {number}"

    # Changing -----------------------------------------------------------------------------------
    def set_mode(self, world_id, mode, then=None):
        """The host's choice for the world: Update between sessions (AUTO) or Ask first (ASK)."""
        root = self.root()
        if root is None or mode not in (AUTO, ASK):
            return False
        if world_id in self.facts:
            self.facts[world_id] = replace(self.facts[world_id], mode=mode)
        self.paused.discard(world_id)
        self.changed.emit()
        self._run(self.quick, lambda: Choices(root).set_mode(world_id, mode) or True,
                  lambda ok: (self.look_soon(), then() if callable(then) else None))
        return True

    def raise_limit(self, size, then):
        """Board 20's "Raise the limit on this PC": only ever on the host's own click."""
        root = self.root()
        if root is None:
            return
        store = self.workshop(root).store
        self._run(self.quick, lambda: store.set_limit(size) or True, lambda ok: then() if ok else None)

    def apply(self, world_id, keep=True):
        """Apply: the newer versions of the world's mods go in now. False when that can't start now."""
        facts = self.facts.get(world_id)
        if facts is None or not facts.found or self.job is not None or self.busy_here() or self.root() is None:
            return False
        self.paused.discard(world_id)
        self._start(world_id, facts.found, keep=keep)
        return True

    def roll_back(self, world_id):
        """Roll back: the files from before the update that the failed start ran with, no download."""
        found = self.failure(world_id)
        if found is None or not found.back or self.job is not None or self.busy_here() or self.root() is None:
            return False
        self._start(world_id, dict(found.back), rollback=True)
        return True

    def roll_back_to(self, world_id, versions):
        """Mod Doctor's Roll back (board M15): the kept ``versions`` ({mod id: version}) go back in place, no
        download, the files checked first. Only while no world runs or starts here. False when it can't start."""
        facts = self.facts.get(world_id)
        versions = {number: version for number, version in dict(versions or {}).items()
                    if facts is not None and (number, version) in facts.kept}
        if not versions or self.job is not None or self.busy_here() or self.root() is None:
            return False
        self._start(world_id, versions, rollback=True)
        return True

    def cancel(self):
        job = self.job
        if job is not None:
            job.stopped = True
            job.cancel.set()
            if job.auto:
                self.paused.add(job.world_id)   # not again by itself this session: Apply still works
            self.changed.emit()

    def auto(self):
        """Update between sessions: one world's newer mods at a time, when nothing else needs the files."""
        model = self.model
        if self.job is not None or self.closed or model is None or model.job is not None or model.queue:
            return
        if self.busy_here() or self.root() is None:
            return
        for world_id, facts in self.facts.items():
            todo = tuple(item for item in facts.found if item.id not in facts.held)
            if (facts.mode != AUTO or not todo or facts.room is not None or facts.short is not None
                    or world_id in self.paused or self.failure(world_id) is not None
                    or self.now() - self.tried.get(world_id, float("-inf")) < RETRY_S):
                continue
            log.info("Updating a hosted world's mods between sessions (code M62): %d", len(todo))
            self._start(world_id, todo, auto=True)
            return

    def _start(self, world_id, todo, *, auto=False, keep=True, rollback=False):
        root = self.root()
        workshop = self.workshop(root)
        if rollback:
            numbers, sizes = tuple(todo), {}
        else:
            numbers = tuple(item.id for item in todo)
            sizes = {item.id: item.size for item in todo}
        known = [sizes.get(number) for number in numbers]
        job = HostJob(world_id, numbers, total=None if rollback or any(size is None for size in known)
                      else sum(known), kind="server", auto=auto, rollback=rollback,
                      sizes={number: size for number, size in sizes.items() if size})
        self.job = job
        self.errors.pop(world_id, None)
        self.changed.emit()
        guard = guard_for(lambda: self.server_running(root), lambda: job.yielded)
        lists = self.hosted()
        changed = []

        def step(index, item):
            number = getattr(item, "id", item)
            if index:
                job.complete(job.size)
            job.next_mod(index, self.title(number), sizes.get(number))
            job.base = _downloaded(workshop)
            self._done.emit(lambda _: self.changed.emit(), None)

        def activity():   # about every 2 seconds while Steam downloads
            grew = job.advance(max(0, _downloaded(workshop) - job.base), job.size)
            self._done.emit(lambda _: self.changed.emit(), None)
            return grew   # a sign of life for the watchdog (ark_workshop.STALL_AFTER)

        def hear(progress):   # Checking files, Unpacking, Installing, Trying again: as in a player's download
            if job.hear(progress):
                self._done.emit(lambda _: self.changed.emit(), None)

        def work():
            problem = None
            workshop.on_activity = activity
            try:
                if rollback:
                    roll_back(workshop, todo, job.cancel, step, guard=guard, changed=changed)
                else:
                    update(workshop, todo, job.cancel, step, guard=guard, changed=changed, keep_old=keep,
                           report=hear)
            except PrepareCancelled:
                problem = "cancelled"
            except (PrepareError, OSError, ValueError) as error:
                problem = error
            finally:
                workshop.on_activity = None
            reports = []
            if changed:
                moved = [number for number, _, _ in changed]
                try:
                    if rollback:
                        Choices(root).hold(world_id, {number: new for number, _, new in changed})
                    elif not auto:
                        Choices(root).release(moved)
                except (OSError, ValueError, PrepareError):
                    log.warning("The mods' update choice couldn't be saved (code M61)", exc_info=True)
                for world in sorted(world for world, numbers in lists.items() if set(numbers) & set(moved)):
                    report = world_report(root, world)
                    if report is not None:
                        reports.append(report)
            return problem, list(changed), reports

        self._run(self.slow, work, lambda result: self._finished(job, result))

    def _finished(self, job, result):
        if self.job is not job:
            return
        self.job = None
        problem, changed, reports = result if result is not None else (PrepareError(""), [], [])
        for report, scope in reports:
            self.send_report(report, scope)
        if isinstance(problem, PrepareError) and str(problem) == SERVER_RUNNING:
            self.server_up = True   # a server runs: the rest waits until it stops, nothing went wrong
            problem = None
        if problem == "cancelled":
            problem = None
        if problem is not None:
            self.errors[job.world_id] = self.problem(job, problem)
            if job.auto:
                self.tried[job.world_id] = self.now()
        self.finished.emit(job.world_id, (self.errors.get(job.world_id), changed, job.rollback))
        if self.model is not None:
            self.model.check()   # the Mods model sees the versions in place now
        self.look_soon()

    def problem(self, job, error):
        title = job.title or "A mod"
        reason = " ".join(str(error).split()) or "Connect couldn’t finish it."
        if job.rollback:
            if CHANGED.split("{")[0] in reason:
                reason = "The files kept for it changed on this PC, so Connect removed them. Nothing else changed."
            return Problem(f"{title} couldn’t go back", f"{reason} (code M56)", rollback=True)
        facts = self.facts.get(job.world_id)
        number = job.numbers[job.index] if job.index < len(job.numbers) else None
        old = next((item for item in (facts.found if facts else ()) if item.id == number), None)
        since = day_text(old.old_at) if old is not None else ""
        files = f"the files from {since}" if since else "the files it has now"
        if any(words in reason for words in CHECK_FAILED):
            return Problem(f"{title} didn’t pass the file check",
                           f"Nothing was changed. The world still starts with {files}. (code M52)", check=True)
        return Problem(f"{title} didn’t update", f"{reason} The world still starts with {files}. (code M53)")

    def send_report(self, report, scope):
        """The report after a mod change goes the way a command's report does (CommandWorker.reports), so
        sharever.app's worlds/host-mods tells the world's players which versions to get."""
        jobs = getattr(getattr(self.ctx, "crew", None), "jobs", None)
        worker = getattr(jobs, "worker", None)
        if worker is None or getattr(worker, "closed", True) or getattr(worker, "identity", None) is None:
            return False
        worker.reports[(scope.world_id, False)] = (worker.now() + REPORT_FOR, report, scope)
        log.info("A world report waits to be sent after a mod change (code M57)")
        return True

    def watch_server(self):
        """Look again in SERVER_CHECK_MS while an ARK server runs here that Connect didn't start (or that is
        still closing after Connect's run ended); nothing is armed otherwise."""
        hosting = getattr(self.ctx, "hosting", None)
        own_run = getattr(getattr(hosting, "engine", None), "run", None) is not None
        if self.closed or not self.server_up or own_run:
            self.server_check.stop()
        elif not self.server_check.isActive():
            self.server_check.start()

    def close(self):
        self.closed = True
        self.server_check.stop()
        if self.job is not None:
            self.job.cancel.set()
        self.quick.shutdown(wait=False, cancel_futures=True)
        self.slow.shutdown(wait=False, cancel_futures=True)


def _downloaded(workshop):
    """Bytes Steam's download tool has written for the server so far (its download and content folders), as
    client_mods.ServerMods measures them."""
    return folder_size(Path(workshop.downloads))


def _server_running(root):
    from .ark_process import uses_executable
    return uses_executable(Path(root) / "server" / "ShooterGame" / "Binaries" / "Win64" / "ShooterGameServer.exe")

