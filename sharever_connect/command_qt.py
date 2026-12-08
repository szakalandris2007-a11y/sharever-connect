"""Qt bridge for web commands using the same worker as local hosting."""

import sqlite3
import threading
import time
import uuid

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import QMessageBox

from .command_execution import INTERRUPTED, SAFE_TO_FAIL, Execution, Outcome
from .command_journal import CommandJournal
from .ark_hosting import Phase
from .command_worker import NEEDS_REVIEW, CommandWorker
from .social import PRESENCE_MINOR as PASSWORD_MINOR

STARTED = "The world is running and ready to join."
# What the heartbeat says about the web world running on this PC, by hosting phase.
PROCESS = {Phase.STARTING: "starting", Phase.RUNNING: "starting", Phase.READY: "running", Phase.PLAYING: "running",
           Phase.SAVING: "running", Phase.STOPPING: "stopping", Phase.CRASHED: "crashed"}
# After a web world stops here, heartbeats say "stopped" for this long (then the site knows; and
# the world may be hosted elsewhere by then, which only that PC reports).
STOPPED_REPORT_SECONDS = 600
from . import uninstall
from .handover import HandoverWorker, thread_runner
from .crew_hosting import CrewHosting
from .replication import ReplicaSender, ReplicaStore
from .save_reports import SaveReports
from .handover_log import HandoverLog
from .preparation_io import PrepareError
from .server_preparation import GIB, MIN_FREE, RECEIPT, windows_supported


class CommandJobs(QObject):
    finished = Signal(object, object)
    fenced = Signal(object, object)
    handover_done = Signal(object, object, object)
    removal = Signal(object)

    def __init__(self, path, device, hosting, preparation, window, *, transport=None):
        """``transport``: Sharever Network's file transfer for host handovers (handover.py), or None."""
        super().__init__(window)
        self.window, self.hosting, self.preparation = window, hosting, preparation
        self.journal = self.worker = self.handovers = None
        self.shut = False
        self.ticks = 0
        self.install_prompt = None
        self.fences = {}
        self.confirmed = set()
        self.fence_identity = None
        self.next_fence_attempt = 0
        self.settled = None
        self.last_web = None        # (world id, revision, stopped at or None) of the web world this PC last ran
        self.reported = None        # what reported_worlds() said at the last tick
        try:
            if not windows_supported():
                return
            self.journal = CommandJournal(path)
            self.journal.settle_interrupted(SAFE_TO_FAIL, INTERRUPTED, time.time())
            self.hosting.engine.mark_superseded(self.journal.superseded())
            self.hosting.engine.mark_web_deleted(self.journal.deleted())
        except (OSError, sqlite3.Error, PrepareError):
            if self.journal is not None:
                self.journal.close()
                self.journal = None
            self.warning("Web hosting is unavailable because Connect couldn’t open its local command journal.")
            return
        self.worker = CommandWorker(self.journal, device, self.dispatch, self.available, self.warning)
        folder = path.parent / "handover"
        self.replicas = ReplicaStore(folder / "replicas")
        self.handovers = HandoverWorker(self.journal, device, hosting.engine, transport, folder,
                                        lambda: self.preparation.root, self._handover_submit,
                                        thread_runner(self.handover_done.emit), replicas=self.replicas,
                                        on_change=hosting.set_handovers)
        self.replication = ReplicaSender(hosting.engine, transport, folder / "replicas-out",
                                         thread_runner(self.handover_done.emit), on_change=hosting.set_replica)
        if transport is not None and callable(getattr(transport, "set_replica_handler", None)):
            transport.set_replica_handler(self._replica_received)
        self.crew = CrewHosting(hosting.engine, self.replicas,
                                self._server_root,
                                self._handover_submit, getattr(getattr(window, "ctx", None), "social", None),
                                transport=transport, spawn=thread_runner(self.handover_done.emit),
                                folder=folder / "crew")
        self.crew.sender = self.replication
        # sharever.app lists a world's saves only from these reports: crew PCs learn of a new save this way, and
        # the host learns that its crew has it (save_reports).
        self.reports = SaveReports(device, folder / "save-reports.json", on_change=self._handover_changed)
        self.replication.reports = self.reports
        self.crew.reports = self.reports
        # Every step of each save handover, for the Save handover panel and its notifications. A pull thread
        # writes to it too: the UI hears of it on the next tick (_handover_changed only marks it).
        self.handover_log = HandoverLog(folder / "handover-log.json", on_change=self._handover_changed)
        self._handover_dirty = False
        self.replication.log = self.crew.log = self.reports.log = self.handover_log
        if getattr(window, "ctx", None) is not None:
            window.ctx.crew = self.crew
        hosting.handover_retry = self.handovers.retry
        hosting.handover_safe = self.handovers.safe_to_shutdown
        self.finished.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self.fenced.connect(self._confirmed, Qt.ConnectionType.QueuedConnection)
        self.handover_done.connect(lambda done, result, error: done(result, error), Qt.ConnectionType.QueuedConnection)
        self.removal.connect(self._close_for_removal, Qt.ConnectionType.QueuedConnection)
        uninstall.on_before_removal(self.prepare_removal)
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        device.on_heartbeat = self.heartbeat
        device.reported_worlds = self.reported_worlds
        device.reported_replicas = self.replicas.fingerprints
        device.command_worker_enabled = True
        device.extra_features = self.handovers.features

    def _server_root(self):
        """The ARK server folder once its files are downloaded and verified (the receipt is there), else None.

        PreparationJobs has no ``ready`` of its own: the views read readiness from this same receipt."""
        root = getattr(self.preparation, "root", None)
        try:
            return root if root is not None and (root / RECEIPT).is_file() else None
        except OSError:
            return None

    def _replica_received(self, world_id, path, sha256, size):
        """From the transport's thread: keep a crew copy (verified; newest only)."""
        try:
            self.replicas.accept(world_id, path, sha256, size)
        except Exception as error:
            import logging
            logging.getLogger("sharever_connect.replication").info("Crew copy not kept (%s)", type(error).__name__)

    def _handover_changed(self):
        self._handover_dirty = True

    def _handover_submit(self, work, done):
        """Run a handover step (pack or import) as a hosting job, so it never overlaps ARK work."""
        if self.worker.closed or self.preparation.busy:
            return False

        def run():
            try:
                result, error = work(), None
            except Exception as failure:  # reported on the UI thread, never raised there
                result, error = None, failure
            self.handover_done.emit(done, result, error)

        return self.hosting.submit(run, action=True)

    def heartbeat(self, data):
        self.worker.heartbeat(data)
        if self.worker.closed:
            return
        try:
            self.hosting.engine.mark_superseded(self.journal.superseded())
            deleted = self.hosting.engine.mark_web_deleted(self.journal.deleted())
        except sqlite3.Error:
            self.worker.fault()
            return
        if deleted:
            self.hosting.changed.emit()   # Worlds shows it as a local copy now
        identity = self.worker.identity
        fences = {entry["worldId"].lower(): entry["hostEpoch"] for entry in data["supersededWorlds"]}
        if identity != self.fence_identity or fences != self.fences:
            self.confirmed.clear()
            self.next_fence_attempt = 0
        self.fence_identity, self.fences = identity, fences
        try:
            self.handovers.heartbeat(data)
        except sqlite3.Error:
            self.worker.fault()

    def _confirmed(self, identity, worlds):
        if self.fence_identity == identity:
            self.confirmed.update(world for world, epoch in worlds.items() if self.fences.get(world) == epoch)

    def _running_scope(self):
        run = getattr(getattr(self.hosting, "engine", None), "run", None)
        scope = getattr(run, "studio_scope", None)
        return scope if scope is not None and isinstance(getattr(scope, "world_id", None), str) else None

    def _settle_started(self):
        scope, device = self._running_scope(), self.worker.device.command_identity
        if scope is None or device is None or (self.worker.work and self.worker.work.begun):
            return
        if self.settled == (device, scope):
            return
        self.settled = (device, scope)
        try:
            if self.journal.settle_started(device, scope.world_id, scope.epoch, STARTED, time.time()):
                self.worker.pending = max(1, self.worker.pending)
        except sqlite3.Error:
            self.worker.fault()

    def _report_changes(self):
        """A web world that starts, stops or crashes here reaches sharever.app within seconds."""
        if self.worker.closed:
            return
        try:
            reported = self.reported_worlds()
        except Exception:  # noqa: BLE001  the next heartbeat asks again
            return
        if reported != self.reported:
            first, self.reported = self.reported is None, reported
            report = getattr(self.worker.device, "report_now", None)
            if not first and callable(report):
                report()

    def reported_worlds(self):
        """Heartbeat ``reported.worlds``: fenced worlds as stopped, and the web world running here."""
        if self.fence_identity != self.worker.device.command_identity:
            worlds = {}
        else:
            worlds = {world: {"process": "stopped"} for world in sorted(self.confirmed)[:32]}
        scope = self._running_scope()
        evidence = getattr(self.hosting, "evidence", None)
        if scope is not None:
            self.last_web = (scope.world_id, scope.revision, None)
        elif self.last_web is not None and self.worker.device.command_identity is not None:
            # It stopped here (from Connect, a crash or its window closed): say so, or the site keeps
            # showing it running. Not for a world another PC took over (fenced).
            world, revision, stopped = self.last_web
            now = time.monotonic()
            if stopped is None:
                self.last_web, stopped = (world, revision, now), now
            if (now - stopped < STOPPED_REPORT_SECONDS and world not in worlds and world.lower() not in self.fences
                    and not self.hosting.engine.web_deleted(world)):
                crashed = evidence is not None and evidence.phase is Phase.CRASHED
                worlds[world] = {"process": "crashed" if crashed else "stopped", "appliedRevision": revision}
        if self.fence_identity == self.worker.device.command_identity is not None:
            # Every other web world this PC hosts is stopped: sharever.app squares a world it still
            # shows as running with that (contract 2.6), e.g. after Connect or Windows restarted.
            # Only the current host's word counts there, and a world another PC took over is fenced.
            running = scope.world_id.lower() if scope is not None else None
            for world in tuple(getattr(self.hosting, "web_worlds", ()) or ())[:64]:
                try:
                    world_id = str(uuid.UUID(hex=world.key))
                except (AttributeError, TypeError, ValueError):
                    continue
                if (getattr(world, "managed_epoch", None) is None or world_id in worlds or world_id == running
                        or world_id in self.fences or self.hosting.engine.web_deleted(world_id) or len(worlds) >= 32):
                    continue
                worlds[world_id] = {"process": "stopped"}
                self._latest_save(worlds[world_id], world_id, world.managed_epoch)
        if scope is not None and evidence is not None and self.worker.device.command_identity is not None:
            process = PROCESS.get(evidence.phase)
            if process is not None and not self.hosting.engine.web_deleted(scope.world_id):
                worlds[scope.world_id] = {"process": process, "appliedRevision": scope.revision}
                self._latest_save(worlds[scope.world_id], scope.world_id, scope.epoch)
                run = self.hosting.engine.run
                minor = self.worker.device.site_minor   # the site's own minor: server_minor stops at what Connect speaks
                if type(minor) is int and minor >= PASSWORD_MINOR and run is not None:
                    # Only whether it has one (contract 2.5); the password itself never leaves this PC.
                    worlds[scope.world_id]["passwordProtected"] = run.server_key is not None
        if self.fence_identity == self.worker.device.command_identity is not None:
            for world in tuple(getattr(self.hosting, "web_worlds", ()) or ())[:64]:   # e.g. it just stopped here
                try:
                    world_id = str(uuid.UUID(hex=world.key))
                except (AttributeError, TypeError, ValueError):
                    continue
                entry = worlds.get(world_id)
                if (entry is not None and "latestSave" not in entry and world_id not in self.fences
                        and getattr(world, "managed_epoch", None)):
                    self._latest_save(entry, world_id, world.managed_epoch)
        return worlds

    def _latest_save(self, entry, world_id, epoch):
        """Add this PC's newest save of the world it hosts at ``epoch`` (contract 2.7, crewReplicas)."""
        if getattr(self.worker.device, "crew_replicas", False) is not True:
            return
        latest = self.replication.latest_save(world_id, epoch)
        if latest is not None:
            entry["latestSave"] = latest

    def tick(self):
        self.worker.tick()
        self._report_changes()
        evidence = getattr(self.hosting, "evidence", None)
        if evidence is not None and evidence.phase in (Phase.READY, Phase.PLAYING) and not self.worker.closed:
            self._settle_started()
            if self.hosting.web_notice == NEEDS_REVIEW:
                self.warning("")  # the world came up after all, and sharever.app gets the late result
        self.ticks += 1
        if self.ticks % 4 == 0 and not self.worker.closed:
            try:
                self.handovers.tick()
            except sqlite3.Error:
                self.worker.fault()
            self.replication.tick(self.hosting.evidence)
            evidence = self.hosting.evidence
            run = getattr(self.hosting.engine, "run", None)
            self.replication.seed_tick(getattr(run, "world", None) if evidence.process_running else None)
            self.reports.tick()
        if self._handover_dirty or (self.handover_log.live and self.ticks % 2 == 0):
            self._handover_dirty = False
            changed = getattr(self.hosting, "changed", None)
            if changed is not None:
                changed.emit()
        if self.install_prompt is not None:
            prompt, work = self.install_prompt
            if self.worker.closed or work.lease.is_set():
                prompt.reject()
        work = self.worker.work
        progress = work.lease.snapshot() if work and not self.worker.closed else None
        kind = work.claim.kind if work and not self.worker.closed else None
        if progress != self.hosting.web_progress or kind != getattr(self.hosting, "web_kind", None):
            self.hosting.web_progress = progress
            self.hosting.web_kind = kind   # which step of a start is running (views.start_steps)
            self.hosting.changed.emit()
        if self.worker.closed or not self.fences or self.hosting.busy or time.monotonic() < self.next_fence_attempt:
            return
        pending = {world: epoch for world, epoch in self.fences.items() if world not in self.confirmed}
        if not pending:
            return
        identity = self.fence_identity

        def verify():
            observed = self.hosting.engine.confirm_superseded_stopped(pending)
            self.fenced.emit(identity, {world: pending[world] for world in observed})

        if self.hosting.submit(verify, action=True):
            self.next_fence_attempt = time.monotonic() + 10

    def warning(self, message):
        self.hosting.web_notice = message
        self.hosting.changed.emit()

    def _finish(self, work, outcome):
        if self.worker.closed or self.worker.work is not work:
            return
        self.hosting.web_progress = None
        self.hosting.web_kind = None
        self.warning(outcome.detail)
        self.worker.complete(work, outcome)
        if work.claim.kind == "world.prepare" and outcome.state == "succeeded":
            self.preparation.refresh()

    def available(self):
        return (not self.hosting.closed and not self.hosting.busy and not self.preparation.busy
                and self.hosting.engine.storage_available and self.hosting.evidence.process_running is not None)

    def reserving_host(self):
        return self.worker is not None and self.worker.work is not None

    def dispatch(self, work):
        if not self.available():
            return False
        self.hosting.engine.mark_superseded(self.journal.superseded())
        root, manual = self.preparation.root, tuple(self.preparation.manual)
        self.warning("")
        if work.claim.kind == "world.prepare" and not (root / RECEIPT).is_file():
            if self.hosting.active() is not False:
                return False
            self.window.restore_window()
            self.window.open_view(2)
            work.lease.progress("Waiting for you to approve the ARK server download in Connect")
            prompt = QMessageBox(
                QMessageBox.Icon.Question, "Download the ARK server files?",
                f"Connect needs to download the official ARK server files from Steam. This usually takes 10–15 "
                f"minutes and needs at least {MIN_FREE // GIB} GB of free space. Your Steam games and saves aren’t "
                f"touched.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self.window,
            )
            prompt.setDefaultButton(QMessageBox.StandardButton.No)
            self.install_prompt = (prompt, work)
            prompt.finished.connect(lambda answer: self._installation_answer(work, root, manual, answer))
            prompt.open()
            return True
        return self._execute(work, root, manual, allow_install=False)

    def _installation_answer(self, work, root, manual, answer):
        prompt, _ = self.install_prompt
        self.install_prompt = None
        prompt.deleteLater()
        if self.worker.closed or self.worker.work is not work:
            return
        if work.lease.is_set() or self.worker.device.command_identity != work.device:
            self._finish(work, Outcome("rejected", "The request timed out. Press Start in Connect to try "
                                                   "again."))
        elif answer != QMessageBox.StandardButton.Yes.value:
            self._finish(work, Outcome("rejected", "The ARK server download wasn’t approved on this PC."))
        elif not self._execute(work, root, manual, allow_install=True):
            self._finish(work, Outcome("rejected", "Connect is busy with another server task. Try again in a "
                                                   "moment."))

    def _execute(self, work, root, manual, *, allow_install):
        if not self.available():
            return False
        work.lease.progress("Checking the server files" if work.claim.kind == "world.prepare"
                            else "Starting the request from sharever.app")
        execution = Execution(self.hosting.engine, root, manual)

        def run():
            try:
                outcome = execution.perform(work.claim, work.payload, work.lease, allow_install=allow_install)
            except Exception:
                outcome = Outcome(None, "Connect couldn’t confirm whether that worked. Check the world’s status on "
                                        "sharever.app.")
            self.finished.emit(work, outcome)

        return self.hosting.submit(run, action=True)

    def prepare_removal(self, timeout=10):
        """Remove Sharever Connect is about to delete the command journal (uninstall.run's
        ``before_removal``, on the removal thread): close it on the UI thread, which owns the database,
        and wait until it is closed. Removal goes on regardless; a file still open is deleted after exit."""
        if self.thread() == QThread.currentThread():
            self.close()
            return
        closed = threading.Event()
        self.removal.emit(closed)
        closed.wait(timeout)

    def _close_for_removal(self, closed):
        try:
            self.close()
        finally:
            closed.set()

    def close(self):
        if self.worker and not self.shut:
            self.shut = True
            self.timer.stop()
            self.worker.close()
            self.handovers.close()
            if self.install_prompt is not None:
                self.install_prompt[0].reject()
            self.journal.close()
