"""Qt bridge for web commands using the same worker as local hosting."""

import logging
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtWidgets import QDialog

from .command_execution import ALREADY_STOPPED, INTERRUPTED, SAFE_TO_FAIL, Execution, Outcome
from .command_journal import CommandJournal
from .ark_hosting import Phase
from .command_worker import NEEDS_REVIEW, CommandWorker
from .event_log import correlation
from .social import PRESENCE_MINOR as PASSWORD_MINOR
FINAL_SAVE_MINOR = 12   # contract 2.12: worlds[id].finalSave lifts the wait for a stopped world's final save

STARTED = "The world is running and ready to join."
UNSTARTED = "Connect closed before the world finished starting. Nothing was lost: start it again."
UNSTARTED_CRASHED = "The server closed before the world finished starting. Your saves are safe: start it again."
SETTLE_AFTER = 45
PROMPT_LIMIT = 10 * 60   # seconds the "Download the ARK server files?" question waits for an answer      # seconds after launch before an unconfirmed start is judged (the server is found by then)
# What the heartbeat says about the web world running on this PC, by hosting phase.
PROCESS = {Phase.STARTING: "starting", Phase.RUNNING: "starting", Phase.READY: "running", Phase.PLAYING: "running",
           Phase.SAVING: "running", Phase.STOPPING: "stopping", Phase.CRASHED: "crashed"}
# After a web world stops here, heartbeats say "stopped" for this long (then the site knows; and
# the world may be hosted elsewhere by then, which only that PC reports).
STOPPED_REPORT_SECONDS = 600
from . import uninstall
from .handover import HandoverWorker, thread_runner
from .crew_hosting import CrewHosting
from .replication import ReplicaSender, ReplicaStore, reported_replicas
from .save_reports import SaveReports
from .handover_log import HandoverLog
from .preparation_io import PrepareError
from .server_preparation import GIB, MIN_FREE, RECEIPT, windows_supported

log = logging.getLogger("sharever_connect.commands")


def start_failure(kind, outcome):
    """{"step", "reason", "at"} when a step of a start (prepare, apply, start) didn't succeed, else None."""
    from .views.start_steps import KIND_STEPS
    if kind not in KIND_STEPS or outcome.state == "succeeded":
        return None
    return {"step": KIND_STEPS[kind], "reason": outcome.detail or "", "at": time.time()}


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
            self.journal.recover_interrupted()   # cut off at the last close: settled below or once idle
            self.journal.settle_interrupted(SAFE_TO_FAIL, INTERRUPTED, time.time())
            self.opened_at, self.unstarted_checked = time.monotonic(), 0.0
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
        # Save copies carry the server password: this folder is for this Windows user only (L14, 0.4.8).
        from .private_folder import make_private
        make_private(folder)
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
        # Half-written save copies a crash or a cut transfer left behind (0.4.9): gone after a day.
        import threading
        from .save_storage import sweep_orphans
        backups = getattr(getattr(self, "preparation", None), "root", None)
        threading.Thread(target=sweep_orphans, args=([folder, Path(backups) / "studio" / "backups"
                                                      if backups else None],),
                         name="sharever-sweep", daemon=True).start()
        self.crew.jobs = self   # the by-hand tools and resets reach the command worker and the network from here
        # sharever.app lists a world's saves only from these reports: crew PCs learn of a new save this way, and
        # the host learns that its crew has it (save_reports).
        self.reports = SaveReports(device, folder / "save-reports.json", on_change=self._handover_changed)
        self.replication.reports = self.reports
        self.crew.reports = self.reports
        # Crew checkpoints (2.14): on only while sharever.app takes them (crew_checkpoints.enabled).
        from .crew_checkpoints import enabled as checkpoints_enabled
        self.replication.checkpoints = self.reports.checkpoints = lambda: checkpoints_enabled(device)
        # Every step of each save handover, for the Save copies panel and its notifications. A pull thread
        # writes to it too: the UI hears of it on the next tick (_handover_changed only marks it).
        self.handover_log = HandoverLog(folder / "handover-log.json", on_change=self._handover_changed)
        self._handover_dirty = False
        self.replication.log = self.crew.log = self.reports.log = self.handover_log
        if getattr(window, "ctx", None) is not None:
            window.ctx.crew = self.crew
        # Nothing stays stuck: a self-check every 30 s (and at the first tick) sets right what it finds.
        from .watchdog import Watchdog, busy_check, crew_check, network_check, visit_check
        self.watchdog = Watchdog()
        self.watchdog.add("network", network_check(lambda: getattr(transport, "link", None)))
        self.watchdog.add("copies", crew_check(lambda: self.crew))
        self.watchdog.add("visit", visit_check(lambda: getattr(transport, "link", None),
                                               lambda: getattr(getattr(hosting, "evidence", None), "network", None)))
        self.watchdog.add("busy", busy_check(lambda: self.replication, lambda: self.reports,
                                             lambda: next((getattr(v, "web", None) for v in getattr(window, "views", ())
                                                           if getattr(v, "web", None) is not None), None)))
        if getattr(window, "ctx", None) is not None:
            window.ctx.watchdog = self.watchdog
        hosting.handover_retry = self.handovers.retry
        released = getattr(hosting, "released", None)
        if released is not None and hasattr(released, "connect"):   # a held copy cleared: replication may pack it
            released.connect(self.replication.release)
        hosting.handover_safe = self.handovers.safe_to_shutdown
        self._final_waits = []   # [world id, host epoch, done(ok), sent]: a shutdown waits for these final saves
        hosting.final_save_gate = self.wait_final_save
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
        device.reported_replicas = lambda: reported_replicas(self.replicas, self.replication)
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
                with correlation(uuid.uuid4().hex):   # one id for the lines of this handover step
                    result, error = work(), None
            except Exception as failure:  # reported on the UI thread, never raised there
                log.warning("A handover step failed (%s)", type(failure).__name__)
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
        for world, retired in fences.items():
            self.reports.epoch_now(world, retired + 1)   # this PC's epoch is over: its queued reports go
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
        # Per run: the same world started again has a start of its own to settle.
        key = (device, scope, getattr(self.hosting.engine.run, "nonce", None))
        if self.settled == key:
            return
        self.settled = key
        try:
            if self.journal.settle_started(device, scope.world_id, scope.epoch, STARTED, time.time()):
                self.worker.pending = max(1, self.worker.pending)
        except sqlite3.Error:
            self.worker.fault()

    def _settle_unstarted(self):
        """An unconfirmed web start while nothing runs or starts here: it failed. Telling sharever.app lifts
        its lock on the world (TEST2, 0.4.8): before, a start cut off by a restart blocked it for good."""
        now = time.monotonic()
        if now - getattr(self, "opened_at", now) < SETTLE_AFTER or now - self.unstarted_checked < 30:
            return
        evidence, device = getattr(self.hosting, "evidence", None), self.worker.device.command_identity
        # Nothing runs here: stopped, or the server closed on its own (crashed, needs attention).
        if (device is None or self.worker.work is not None or getattr(self.hosting, "busy", True)
                or evidence is None or evidence.process_running is not False
                or evidence.phase not in (Phase.STOPPED, Phase.CRASHED, Phase.ATTENTION)):
            return
        self.unstarted_checked = now
        try:
            settled = self.journal.settle_unstarted(device, UNSTARTED if evidence.phase is Phase.STOPPED
                                                    else UNSTARTED_CRASHED, time.time())
            settled += self.journal.settle_idle(device, {"world.stop": ALREADY_STOPPED, "other": INTERRUPTED},
                                                time.time())
            if settled:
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
                # "stopped" goes out only together with the final save (0.4.8): until it is packed the
                # site hears "stopping", so no crew PC continues from the save before it.
                holding = not crashed and self._holding(world)
                worlds[world] = {"process": "crashed" if crashed else "stopping" if holding else "stopped",
                                 "appliedRevision": revision}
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
                if self._holding(world_id):
                    # Stopped here before its final save was packed (Connect closed in between): "stopping"
                    # until it is, never "stopped" with the save before it.
                    worlds[world_id] = {"process": "stopping"}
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
                        and getattr(world, "managed_epoch", None) and entry.get("process") != "stopping"):
                    self._latest_save(entry, world_id, world.managed_epoch)
                minor = self.worker.device.site_minor
                if (entry is not None and entry.get("process") == "stopped" and "latestSave" in entry
                        and type(minor) is int and minor >= FINAL_SAVE_MINOR
                        and entry["latestSave"].get("hostEpoch") == getattr(world, "managed_epoch", None)
                        and self.replication.final_ready(world_id, world.managed_epoch)):
                    # Contract 2.12: this is the save the world stopped with, from the PC that hosted it at
                    # the current epoch. Only this lifts sharever.app's wait for the final save.
                    entry["finalSave"] = True
        return worlds

    def _holding(self, world_id):
        """True while the world stopped here but its final save isn't packed yet (replication.final_pending).
        Only for a site that keeps crew copies (2.7): without them no crew PC could continue it anyway."""
        if getattr(self.worker.device, "crew_replicas", False) is not True:
            return False
        try:
            return bool(self.replication.final_pending(world_id))
        except Exception:   # noqa: BLE001  never stop the heartbeat
            logging.getLogger("sharever_connect.replication").exception("The final save couldn’t be checked")
            return True

    def _latest_save(self, entry, world_id, epoch):
        """Add this PC's newest save of the world it hosts at ``epoch`` (contract 2.7, crewReplicas)."""
        if getattr(self.worker.device, "crew_replicas", False) is not True:
            return
        latest = self.replication.latest_save(world_id, epoch)
        if latest is not None:
            entry["latestSave"] = latest

    def _tell_pages(self):
        """The pages refresh from ``hosting.changed``: through its motion gate when it has one."""
        notify = getattr(self.hosting, "notify_changed", None)
        if callable(notify):
            notify()
            return
        changed = getattr(self.hosting, "changed", None)
        if changed is not None:
            changed.emit()

    @property
    def _patience(self):
        patience = getattr(self, "_patience_kept", None)
        if patience is None:
            from .background import Patience
            patience = self._patience_kept = Patience(most=4)
        return patience

    def wait_final_save(self, world_key, done):
        """"Then shut down this PC" after an idle stop: ``done(ok)`` once the world's final save is packed and a
        heartbeat carrying finalSave was answered (ok True), or it can't be (False). False when nothing waits:
        not a web world hosted here, or a site/link that takes no finalSave."""
        device = self.worker.device
        minor = getattr(device, "site_minor", None)
        if (getattr(device, "crew_replicas", False) is not True or type(minor) is not int
                or minor < FINAL_SAVE_MINOR or self.fence_identity != getattr(device, "command_identity", None)):
            return False
        try:
            world_id = str(uuid.UUID(hex=str(world_key)))
        except (TypeError, ValueError):
            return False
        world = next((item for item in tuple(getattr(self.hosting, "web_worlds", ()) or ())
                      if getattr(item, "key", None) == uuid.UUID(world_id).hex), None)
        epoch = getattr(world, "managed_epoch", None)
        if world is None or not epoch or world_id in self.fences:
            return False
        self._final_waits.append([world_id, epoch, done, False])
        self._check_final_waits()
        return True

    def _check_final_waits(self):
        """On the tick that runs anyway (no timer of its own): the final save packed -> one heartbeat with it."""
        for wait in list(self._final_waits):
            world_id, epoch, done, sent = wait
            if sent:
                continue
            try:
                if self.replication.final_pending(world_id):
                    continue   # still packing
                ready = self.replication.final_ready(world_id, epoch)
            except Exception:   # noqa: BLE001
                ready = False
            if not ready:   # nothing final to send (its save couldn't be kept): don't hold the PC on
                self._final_waits.remove(wait)
                done(False)
                continue
            wait[3] = True

            def beat(ok, wait=wait):
                if wait in self._final_waits:
                    self._final_waits.remove(wait)
                try:
                    sent_final = bool(ok) and self.reported_worlds().get(wait[0], {}).get("finalSave") is True
                except Exception:   # noqa: BLE001
                    sent_final = False
                wait[2](sent_final)

            heartbeat = getattr(self.worker.device, "heartbeat_then", None)
            if not callable(heartbeat):
                beat(False)
            else:
                heartbeat(beat)

    def tick(self):
        if getattr(self, "_final_waits", None):
            self._check_final_waits()
        self.worker.tick()
        if not self.worker.closed:
            self.watchdog.tick()
        # It reads the world's saves on disk (up to 90 ms): it waits for any motion on screen to end.
        from .frame_clock import when_idle
        when_idle(("report changes", id(self)), self._report_changes)
        evidence = getattr(self.hosting, "evidence", None)
        if evidence is not None and evidence.phase in (Phase.READY, Phase.PLAYING) and not self.worker.closed:
            self._settle_started()
            if self.hosting.web_notice == NEEDS_REVIEW:
                self.warning("")  # the world came up after all, and sharever.app gets the late result
        elif not self.worker.closed:
            self._settle_unstarted()
        self.ticks += 1
        if self.ticks % 4 == 0:
            self._slow_due = True
        # The two-second round reads handovers (sqlite) and the saves on disk: it waits while something moves
        # on screen, a tick or a few at most (20 Dec: it held folds and slides).
        if getattr(self, "_slow_due", False) and not self.worker.closed and not self._patience.wait():
            self._slow_due = False
            try:
                self.handovers.tick()
            except sqlite3.Error:
                self.worker.fault()
            from .social import watch_checkpoints
            watch_checkpoints(self.replication.checkpoints())
            self.replication.tick(self.hosting.evidence)
            evidence = self.hosting.evidence
            run = getattr(self.hosting.engine, "run", None)
            self.replication.seed_tick(getattr(run, "world", None) if evidence.process_running else None)
            self.reports.tick()
            link = getattr(getattr(self.replication, "transport", None), "link", None)
            if link is not None and callable(getattr(link, "tick", None)):
                link.tick()   # held saves take turns when there are more than free slots
        if self._handover_dirty or (self.handover_log.live and self.ticks % 2 == 0):
            self._handover_dirty = False
            self._tell_pages()
        self._expire_prompt()
        work = self.worker.work
        progress = work.lease.snapshot() if work and not self.worker.closed else None
        kind = work.claim.kind if work and not self.worker.closed else None
        world = getattr(work.claim.scope, "world_id", None) if kind is not None else None
        if (progress != self.hosting.web_progress or kind != getattr(self.hosting, "web_kind", None)
                or world != getattr(self.hosting, "web_world", None)):
            self.hosting.web_progress = progress
            self.hosting.web_kind = kind   # which step of a start is running (views.start_steps)
            self.hosting.web_world = world   # ...and of which world (its sharever.app id)
            self._tell_pages()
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

    def _expire_prompt(self):
        """Unanswered for PROMPT_LIMIT, the download question closes and the request ends ("not approved in
        time") instead of holding the world's start for good while it waits (0.4.8)."""
        if self.install_prompt is None:
            return
        prompt, work = self.install_prompt
        if (self.worker.closed or work.lease.is_set()
                or time.monotonic() - getattr(self, "prompt_opened", time.monotonic()) > PROMPT_LIMIT):
            prompt.reject()

    def warning(self, message):
        self.hosting.web_notice = message
        self.hosting.changed.emit()

    def _finish(self, work, outcome):
        if self.worker.closed or self.worker.work is not work:
            return
        self.hosting.web_progress = None
        self.hosting.web_kind = self.hosting.web_world = None
        failure = start_failure(work.claim.kind, outcome)
        if failure is not None:
            failure["worldId"] = getattr(work.claim.scope, "world_id", None)
            self.hosting.start_failure = failure   # the start card shows where it stopped (views.worlds)
        self.warning(outcome.detail)
        self.worker.complete(work, outcome)
        if work.claim.kind == "world.prepare" and outcome.state == "succeeded":
            self.preparation.refresh()

    def available(self):
        return (not self.hosting.closed and not self.hosting.busy and not self.preparation.busy
                and self.hosting.engine.storage_available and self.hosting.evidence.process_running is not None)

    def reserving_host(self):
        return self.worker is not None and self.worker.work is not None

    def stop_start(self):
        """Stop starting: end the web start under way here (preparing or loading). True when there was one."""
        work = self.worker.work if self.worker is not None else None
        if work is None or work.claim.kind not in ("world.prepare", "world.start"):
            return False
        work.lease.stop_by_user()
        return True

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
            # Styled like every other dialog (redesign phase 5); Enter doesn't start a 36 GB download.
            from .components import Dialog
            prompt = Dialog(
                self.window, "Download the ARK server files?",
                f"Connect needs to download the official ARK server files from Steam. This usually takes 10–15 "
                f"minutes and needs at least {MIN_FREE // GIB} GB of free space. Your Steam games and saves aren’t "
                f"touched.", confirm="Download", cancel="Not now")
            prompt.confirm_button.setDefault(False)
            prompt.confirm_button.setAutoDefault(False)
            prompt.cancel_button.setDefault(True)
            self.install_prompt = (prompt, work)
            self.prompt_opened = time.monotonic()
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
        elif answer != QDialog.DialogCode.Accepted.value:
            late = time.monotonic() - getattr(self, "prompt_opened", time.monotonic()) > PROMPT_LIMIT
            self._finish(work, Outcome("rejected", "Nobody approved the ARK server download on this PC in time. "
                                                   "Press Start again when you’re at it." if late else
                                       "The ARK server download wasn’t approved on this PC."))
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
                with correlation(work.claim.command_id, world=getattr(work.claim.scope, "world_id", None),
                                 device=work.device):
                    log.info("%s started", work.claim.kind)
                    outcome = execution.perform(work.claim, work.payload, work.lease, allow_install=allow_install)
                    log.info("%s ended: %s", work.claim.kind, outcome.state or "uncertain")
            except Exception:
                log.exception("%s couldn’t finish", work.claim.kind)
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
