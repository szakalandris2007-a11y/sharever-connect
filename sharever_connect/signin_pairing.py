"""Linking this PC right after signing in, without typing a code (sign-in plan, step 2).

With a fresh session in memory: DeviceSession asks for a pairing code (pair/start), Connect approves its own
code with the session (rpc decide_pairing), DeviceSession takes the key (pair/redeem, saved with DPAPI as
before), and the session is dropped and signed out on the service. The session is kept at most 10 minutes
and never written anywhere.

Independent of Qt: ``run(work, done)`` runs ``work`` off the UI thread and calls ``done(result, error)`` on it;
``after(seconds, callback)`` returns a cancel function (as DeviceSession's)."""

from __future__ import annotations

import logging
import time

from .account_auth import AuthError, operation_id
from .device_session import ConnectionState
from .signin_errors import error_for

log = logging.getLogger("sharever_connect.account")

SESSION_FOR = 600    # seconds a sign-in session is kept for linking, at most
SLOW_AFTER = 10      # "This is taking longer than usual." after this many seconds

IDLE, STARTING, APPROVING, REDEEMING, DONE, FAILED, CANCELLED = (
    "idle", "starting", "approving", "redeeming", "done", "failed", "cancelled")
BUSY = (STARTING, APPROVING, REDEEMING)

# DeviceSession.pairing_failure -> the kind for signin_errors (operation "pairing").
FAILURES = {"start_rate_limited": "start_rate_limited", "save_failed": "save_failed", "expired": "code_invalid",
            "refused": "code_invalid", "start_failed": "unknown", "failed": "unknown"}


class SelfPairing:
    def __init__(self, device, auth, run, after, *, now=time.monotonic):
        self.device, self.auth, self.run, self.after, self.now = device, auth, run, after, now
        self.state = IDLE
        self.error = None            # a SignInError once FAILED
        self.slow = False            # past SLOW_AFTER: "This is taking longer than usual."
        self.on_change = lambda state: None
        self._session = None
        self._session_at = None
        self._previous = None
        self._ticket = 0             # each attempt's number: late answers of an older one are ignored
        self._cancel_timers = []
        self.op = ""

    # Session ---------------------------------------------------------------------------------------
    @property
    def has_session(self):
        return self._session is not None and self.now() - self._session_at < SESSION_FOR

    def start(self, session):
        """Link this PC with a fresh ``session`` (sign-in result). A second press while linking does nothing."""
        if self.state in BUSY:
            return False
        self._session, self._session_at = session, self.now()
        return self._begin()

    def retry(self):
        """"Try again" after SV-AUTH-020/026: no password while the session lasts."""
        if self.state in BUSY:
            return False
        if not self.has_session:
            self._drop_session()
            return False
        return self._begin()

    def cancel(self):
        """Cancel or the window closing: nothing half-done stays; the session goes."""
        busy = self.state in BUSY
        self._ticket += 1
        self._clear_timers()
        self._unhook()
        if busy and self.device.connection.state is ConnectionState.WAITING:
            self.device.cancel_pairing()
        self._drop_session()
        if busy:
            self._set(CANCELLED)

    # Steps -----------------------------------------------------------------------------------------
    def _begin(self):
        self._ticket += 1
        self.error, self.slow, self.op = None, False, operation_id()
        if self.device._credential is not None:
            self._finish()   # already linked (a key is saved and works): nothing to approve
            return True
        if self.device.connection.state not in (ConnectionState.NOT_CONNECTED, ConnectionState.RECONNECT):
            self.device.cancel_pairing()
        self._hook()
        self._set(STARTING)
        ticket = self._ticket
        self._cancel_timers.append(self.after(SLOW_AFTER, lambda: self._slow(ticket)))
        self._cancel_timers.append(self.after(SESSION_FOR - (self.now() - self._session_at),
                                              lambda: self._session_ran_out(ticket)))
        self.device.begin_pairing()
        if self.state is STARTING and self.device.connection.state is not ConnectionState.WAITING:
            self._device_failed()   # pair/start couldn't even go out (waiting out a rate limit)
        return True

    def _hook(self):
        if self._previous is None:
            self._previous = self.device.on_change
            self.device.on_change = self._device_changed

    def _unhook(self):
        if self._previous is not None:
            self.device.on_change = self._previous
            self._previous = None

    def _device_changed(self, connection):
        if self._previous is not None:
            self._previous(connection)
        if self.state not in BUSY:
            return
        state = connection.state
        if state is ConnectionState.WAITING and connection.code and self.state is STARTING:
            self._approve(connection.code)
        elif state in (ConnectionState.LOST, ConnectionState.CONNECTED) and self.device._credential is not None:
            self._finish()   # the key is saved; the heartbeat checks it from here
        elif state in (ConnectionState.NOT_CONNECTED, ConnectionState.RECONNECT):
            self._device_failed()

    def _approve(self, code):
        self._set(APPROVING)
        ticket, session, auth = self._ticket, self._session, self.auth

        def done(_result, error):
            if ticket != self._ticket or self.state is not APPROVING:
                return
            if error is not None:
                kind = error.kind if isinstance(error, AuthError) else "unknown"
                log.info("account linking refused: %s op=%s", kind, self.op)
                self.device.cancel_pairing()
                self._fail(kind)
                return
            self._set(REDEEMING)
            self.device.poll_now()

        self.run(lambda: auth.decide_pairing(session, code), done)

    def _device_failed(self):
        reason = self.device.pairing_failure or "failed"
        if reason == "cancelled":
            return   # our own cancel (an approval refused): already handled
        kind = FAILURES.get(reason, "unknown")
        minutes = None
        if kind == "start_rate_limited":
            minutes = max(1, round((getattr(self.device, "pairing_retry_after", 0) or 60) / 60))
        self._fail(kind, minutes)

    def _fail(self, kind, minutes=None):
        self._clear_timers()
        self._unhook()
        self.error = error_for(kind, "pairing", self.op, minutes=minutes)
        if not self.has_session:
            self._drop_session()   # "Try again" without a password only while the session lasts
        self._set(FAILED)

    def _finish(self):
        self._clear_timers()
        self._unhook()
        self._drop_session()
        self._set(DONE)

    def _slow(self, ticket):
        if ticket == self._ticket and self.state in BUSY:
            self.slow = True
            self.on_change(self.state)

    def _session_ran_out(self, ticket):
        if ticket == self._ticket and self.state in BUSY:
            self.device.cancel_pairing()
            self._drop_session()
            self._fail("session_expired")

    def _drop_session(self):
        """Forget the session here and end it on the service (best effort, off the UI thread)."""
        session, self._session, self._session_at = self._session, None, None
        if session is not None:
            auth = self.auth
            self.run(lambda: auth.sign_out(session), lambda _result, _error: None)

    def _clear_timers(self):
        timers, self._cancel_timers = self._cancel_timers, []
        for cancel in timers:
            try:
                cancel()
            except Exception:   # noqa: BLE001 - a timer that already fired
                pass

    def _set(self, state):
        if state != self.state or state is FAILED:
            self.state = state
            self.on_change(state)
