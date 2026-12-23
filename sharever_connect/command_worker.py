"""Serialized v2.2 claims, leases, durable outcomes and reconciliation."""

import sqlite3
import time
from dataclasses import dataclass
from itertools import islice

from .ark_studio_config import CatalogVersionMismatch, SettingsRefused
from .command_execution import Lease, Outcome, parse_payload
from .command_journal import Claim
from .device_protocol import ProtocolError, timestamp
from .device_store import CredentialStorageError
from .preparation_io import PrepareError


_LOCAL_ERRORS = (sqlite3.Error, OSError, CredentialStorageError, PrepareError, ProtocolError)
_TRANSIENT = {"connection_lost", "rate_limited", "protocol_error"}
PROGRESS_EVERY = 30      # seconds between lease renewals while a command runs
PROGRESS_AT_LEAST = 120  # never longer than this without telling sharever.app, even after a refusal
LOCAL_GRACE = 60         # begun work keeps a local lease this far ahead while Sharever can't be reached
# Work that needs this PC to be the world's host right now (security program v2.0, P0-1). Saving, stopping,
# downloads and settings are safe to finish offline; a start isn't: sharever.app may hand the world to
# another PC meanwhile, and two hosts of one world must never run. Offline for longer than OFFLINE_AUTHORITY,
# a start stops safely (the last save is untouched) instead of renewing its own lease forever.
AUTHORITY_KINDS = ("world.start",)
OFFLINE_AUTHORITY = 180
TICK_GAP = 30            # seconds between two ticks that mean the PC was asleep: it gets a fresh window


@dataclass
class Work:
    device: str
    claim: Claim
    payload: object
    lease: Lease
    deadline: float
    begun: bool = False
    next_lease: float = 0
    confirmed: float = 0     # when sharever.app last renewed this work's lease (monotonic)

    def message(self):
        return {"contract": 2, "commandId": self.claim.command_id, "claimToken": self.claim.token}


NEEDS_REVIEW = ("Connect couldn’t confirm how the website’s last command ended. Check your world here; "
                "sharever.app catches up on its own.")


class CommandWorker:
    def __init__(self, journal, device, dispatch, available, warning, *, now=time.monotonic):
        self.journal, self.device, self.dispatch = journal, device, dispatch
        self.available, self.warning, self.now = available, warning, now
        self.identity = None
        self.clock = None
        self.pending = 0
        self.uncertain = ()
        self.work = None
        self.inflight = None
        self.not_before = {}
        self.reports = {}
        self.closed = False
        self.last_tick = None

    def close(self):
        self.closed = True
        if self.work:
            self.work.lease.cancel()
        if self.inflight:
            self.inflight()

    def fault(self):
        self.close()
        self.device.command_worker_enabled = False
        self.warning("Web hosting is paused because Connect could not verify its local command journal.")

    def heartbeat(self, data):
        if self.closed or self.device.command_identity is None:
            return
        try:
            server = timestamp(data["serverTime"])
            identity = self.device.command_identity
            self.journal.supersede(identity, data["supersededWorlds"])
            self.journal.mark_deleted(data.get("deletedWorlds", ()))
        except _LOCAL_ERRORS:
            self.fault()
            return
        if self.identity != identity:
            self.reports.clear()
        self.identity = identity
        self.clock = (self.now(), server)
        self.pending = data["pendingCommands"]
        self.uncertain = data["uncertainCommands"]
        self.tick()

    def _deadline(self, date, reply):
        tick, server = self.clock
        observed = max(server + self.now() - tick, reply.server_date or 0)
        return self.now() + max(0, date - observed - 1)

    def _send(self, endpoint, payload, callback):
        endpoint = "commands/" + endpoint
        if self.now() < self.not_before.get(endpoint, 0):
            return False
        key = self.identity

        def receive(reply):
            self.inflight = None
            if self.closed or key != self.identity:
                return
            if reply.error in _TRANSIENT:
                wait = max(5, reply.retry_after)
                if endpoint == "commands/progress":
                    wait = min(wait, PROGRESS_EVERY)  # a running command must keep its lease
                self.not_before[endpoint] = max(self.not_before.get(endpoint, 0), self.now() + wait)
            try:
                callback(reply)
            except _LOCAL_ERRORS:
                self.fault()

        self.inflight = self.device.command_request(endpoint, payload, receive)
        if self.inflight is not None and endpoint == "commands/claim":
            self.not_before[endpoint] = self.now() + 1.1
        return self.inflight is not None

    def tick(self):
        if self.closed:
            return
        try:
            self._tick()
        except _LOCAL_ERRORS:
            self.fault()

    def _tick(self):
        current = self.device.command_identity
        work = self.work
        now = self.now()
        if work is not None and self.last_tick is not None and now - self.last_tick > TICK_GAP:
            work.confirmed = max(work.confirmed, now)   # woke from sleep: time to reconnect before judging
        self.last_tick = now
        if work and not work.begun and (current != work.device or self.now() >= work.deadline
                                        or self.journal.blocker(work.device, work.claim.scope)):
            work.lease.cancel()
            self.complete(work, Outcome("rejected", "The request timed out before Connect could run it. Try again "
                                                    "on sharever.app."))
        elif work and work.begun:
            if self.journal.blocker(work.device, work.claim.scope):
                work.lease.cancel()  # the world moved to a newer host or revision: stop here
            elif work.claim.kind in AUTHORITY_KINDS and self.now() - work.confirmed > OFFLINE_AUTHORITY:
                if not getattr(work.lease, "authority_lost", False):
                    work.lease.authority_lost = True   # Execution stops the start safely (command_execution)
                    work.lease.cancel()
            elif self.now() >= work.deadline - LOCAL_GRACE / 2:
                # Begun work that is safe to finish isn't cut off by a missed renewal or a lost link: stopping
                # a download or a save halfway helps nobody. It finishes, and its result is reported late.
                work.deadline = self.now() + LOCAL_GRACE
                work.lease.renew(work.deadline)
        if current is None or current != self.identity or self.clock is None or self.inflight:
            return
        if self.work:
            work = self.work
            if work.device == current and self.now() >= work.next_lease and not work.lease.is_set():
                progress = work.message() | {"detail": work.lease.detail()}
                self._send("progress", progress, lambda reply: self._progress(work, reply))
            return
        self._report_worlds()
        # Only this link's results: relinking makes a new device on sharever.app and deleting the old one
        # deletes its commands, so an earlier link's result has nowhere to go (and a 401 for it would
        # look like this link was removed).
        rows = self.journal.result_rows(current)
        if rows and self._send_result(rows[0]):
            return
        if self.uncertain and self._reconcile():
            return
        if self.pending > 0 and self.available():
            self._send("claim", {}, self._claimed)

    def _claimed(self, reply):
        if reply.error:
            if reply.error not in _TRANSIENT:
                self.pending = 0
            return
        try:
            claim = Claim.parse(reply.body)
        except ProtocolError:
            self.pending = 0
            self.warning("Sharever returned an invalid command. Connect left its outcome for reconciliation.")
            return
        if claim is None:
            self.pending = 0
            return
        if self.identity != self.device.command_identity:
            return
        self.pending = max(0, self.pending - 1)
        deadline = self._deadline(claim.expires_at, reply)
        payload = None
        invalid = None
        try:
            payload = parse_payload(claim)
        except CatalogVersionMismatch:
            invalid = ("This world uses settings this version of Connect doesn’t know yet. Update Connect in "
                       "Settings, then try again.")
        except SettingsRefused as refused:
            invalid = str(refused)   # the world's own lines, named plainly so its owner can fix them
        except (PrepareError, ValueError, TypeError, RecursionError):
            invalid = ("Connect didn’t understand that request from sharever.app. Update Connect in Settings, then "
                       "try again.")
        if deadline <= self.now():
            invalid = ("The request from sharever.app timed out before Connect could run it. Try again on "
                       "sharever.app.")
        blocker = self.journal.receive(self.identity, claim, valid=invalid is None)
        if blocker == "seen":
            return
        blocker = blocker or invalid
        if blocker:
            self.journal.finish(self.identity, claim.command_id, "rejected", blocker, time.time())
            return
        lease = Lease(self.now)
        lease.renew(deadline)
        self.work = Work(self.identity, claim, payload, lease, deadline, confirmed=self.now())

    def _progress(self, work, reply):
        if self.work is not work:
            return
        if reply.error in _TRANSIENT:
            return
        if reply.error:
            if work.begun:
                # Keep the work going and its result for Sharever; ask again later.
                work.next_lease = self.now() + PROGRESS_AT_LEAST
                return
            work.lease.cancel()
            self.complete(work, Outcome("rejected", "Sharever didn’t let this PC run that request. Nothing was "
                                                    "changed here."))
            return
        try:
            expiry = timestamp(reply.body["expiresAt"])
            maximum = timestamp(reply.body["leaseCapAt"])
            if expiry > maximum or expiry <= work.claim.issued_at:
                raise ProtocolError
        except ProtocolError:
            work.lease.cancel()
            if not work.begun:
                self.complete(work, Outcome("rejected", "Sharever sent an answer Connect couldn’t read. Nothing was "
                                                        "changed here. Try again."))
            return
        if work.lease.is_set() or self.device.command_identity != work.device:
            return
        work.confirmed = self.now()
        work.deadline = self._deadline(expiry, reply)
        work.lease.renew(work.deadline)
        work.next_lease = self.now() + min(PROGRESS_EVERY, max(2, (work.deadline - self.now()) / 3))
        if work.lease.is_set() or work.begun:
            return
        if self.journal.blocker(work.device, work.claim.scope):
            self.complete(work, Outcome("rejected", "This world moved to a newer host or newer settings."))
            return
        if not self.journal.begun(work.device, work.claim.command_id, time.time()):
            raise sqlite3.DatabaseError("Connect couldn’t record the request before running it. Nothing was "
                                        "changed. Try again.")
        work.begun = True
        if not self.dispatch(work):
            self.complete(work, Outcome("rejected", "Connect is busy with another server task. Try again in a "
                                                    "moment."))

    def complete(self, work, result):
        if self.closed or self.work is not work:
            return
        self.work = None
        work.lease.cancel()
        try:
            if result.state is None:
                self.journal.incomplete(work.device, work.claim.command_id)
                self.warning(NEEDS_REVIEW)
            elif not self.journal.finish(work.device, work.claim.command_id, result.state, result.detail, time.time()):
                raise sqlite3.DatabaseError("Connect couldn’t record how the request ended. Check the world’s "
                                            "status on sharever.app.")
            if result.report is not None and work.device == self.identity:
                world = work.claim.scope.world_id
                # A players list (v2.3) and a world report are kept apart.
                self.reports[(world, "players" in result.report)] = (self.now() + 10, result.report, work.claim.scope)
        except _LOCAL_ERRORS:
            self.fault()

    def _send_result(self, row):
        command = row["id"]
        payload = {"contract": 2, "commandId": command, "claimToken": self.journal.token(row),
                   "state": row["outcome"], "detail": row["detail"]}
        owner = row["device"]

        def result(reply):
            if not reply.error:
                self.journal.acknowledge(owner, command)
                self.pending = max(1, self.pending)
            elif reply.error in _TRANSIENT:
                # A result is only given up when Sharever refuses it, never for a dropped connection.
                self.journal.redo_attempt(owner, command)
            elif reply.error in ("conflict", "not_found", "expired"):
                # Settled on sharever.app already: the owner reset a stuck world, or deleted it. Nothing
                # is left to tell; drop the entry quietly instead of keeping it.
                self.journal.acknowledge(owner, command)
            else:
                self.journal.defer_result(owner, command)

        endpoint = "commands/result"
        if self.now() < self.not_before.get(endpoint, 0):
            return False
        self.journal.attempt(owner, command)
        return self._send("result", payload, result)

    def _reconcile(self):
        if self.now() < self.not_before.get("commands/reconcile", 0):
            return False
        known = (entry for request in self.uncertain
                 if (entry := self.journal.reconcile_row(self.identity, request)) is not None)
        entries = list(islice(known, 20))
        if not entries:
            return False
        attempted = {entry["commandId"] for entry in entries}
        device = self.identity

        def reconciled(reply):
            if not reply.error:
                for entry in reply.body["results"]:
                    if entry["commandId"] in attempted and entry["result"] == "reconciled":
                        self.journal.acknowledge(device, entry["commandId"])
                        self.pending = max(1, self.pending)
            self.not_before["commands/reconcile"] = max(self.now() + 31,
                                                         self.not_before.get("commands/reconcile", 0))

        return self._send("reconcile", {"contract": 2, "entries": entries}, reconciled)

    def _report_worlds(self):
        for world, (until, report, scope) in tuple(self.reports.items()):
            if self.now() >= until or self.journal.blocker(self.identity, scope):
                self.reports.pop(world)
            elif (self.device.report_players if "players" in report else self.device.report_world)(
                    report, lambda reply: None):
                self.reports.pop(world)
                break
