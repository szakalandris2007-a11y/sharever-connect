"""Friends and crews for the UI: SocialClient calls on a worker thread, results back on the UI thread."""

import json
import logging
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .device_session import ConnectionState
from .social import PRESENCE_MINOR, REQUESTS_MINOR, SOCIAL_MINOR, Friends, SocialError, message

log = logging.getLogger("sharever.social")

REFRESH_EVERY = 20   # seconds between automatic refreshes (the site allows 30 calls a minute per device)
HOLDS_MINOR = 12     # sharever.app takes claimHost "holds" from this contract minor (2.12)
HEARTBEAT_WAIT = 15  # seconds a claim waits for the heartbeat that carries this PC's copies
TRANSIENT = ("network", "server_error", "rate_limited", "bad_answer")   # the claim may not have arrived: same key
CREW_ERRORS = {"not_found": "That invite code doesn’t match a crew. Check it and try again.",
               "conflict": "You’re already in that crew."}
REQUEST_ERRORS = {
    "conflict": "That world is busy right now (starting, stopping or saving). Wait a moment and try again.",
    "fenced": "sharever.app is holding this world after a start that didn’t finish. Try again in a minute.",
    "forbidden": "Only the world’s owner or an admin can start or stop it on its host PC.",
    "not_found": "sharever.app doesn’t know this world any more.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
}
CLAIM_ERRORS = {
    "forbidden": "Only crew members whose PCs can host can continue this world here.",
    "conflict": "This world is running or busy on another PC right now. Try again once it has stopped.",
    "fenced": ("sharever.app is holding this world for another PC whose start didn’t finish. Open Connect on "
               "that PC to clear it."),
    "needs_latest_save": "Your copy isn’t the world’s newest save yet. Connect gets it from your crew while "
                         "they’re online, then you can start it here.",
    "not_found": "sharever.app doesn’t know this world any more.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
}
CONFLICT_REASONS = {
    "busy": "This world is starting or stopping right now. Try again in a moment.",
    "active": "This world is already running on another PC. Join it instead.",
    "stuck": "A start on another PC never finished, and sharever.app still holds the world for it.",
}
NO_LATEST = ("The PC that hosted this world last hasn’t shared its newest save yet. Press Start while that PC "
             "is online with Sharever Connect, or start the world on that PC. (code R31)")


STOP_ACTIVE = "This world runs on another PC. Stop it there, or on sharever.app."


def start_error(error, action, overrides):
    """What to say when starting a world was refused, using the site's conflict reason when it gives one."""
    if getattr(error, "reason", None) == "final_save_pending":   # 2.12
        name = getattr(error, "waiting_for", None)
        return (f"Waiting for {name} to finish saving…" if name   # a PC's own name ("Gaming PC")
                else "Waiting for the PC that hosted it to finish saving…")
    if error.code == "conflict" and getattr(error, "reason", None) in CONFLICT_REASONS:
        if error.reason == "active" and action.startswith("stop"):
            return STOP_ACTIVE
        return CONFLICT_REASONS[error.reason]
    return message(error, action, overrides)


def start_code(error):
    """The error code a start passes on, telling a world starting on another PC apart from one running there."""
    code, reason = error.code, getattr(error, "reason", None)
    if reason == "final_save_pending":
        return "final_save_pending"   # the host that stopped still sends its final save: Connect waits
    if code == "conflict" and reason == "stuck":
        # 2.13: the stuck-start card; one that may be cleared offers "Clear and start here"
        if getattr(error, "detail", None) == "final_save_unconfirmed":
            return "stuck_unconfirmed"
        return "stuck_clearable" if getattr(error, "clearable", False) else "fenced"
    if code == "conflict" and reason == "busy":
        return "starting_elsewhere"
    if (code == "conflict" and reason == "active") or code == "already_running":
        return "running_elsewhere"
    return code


PARITY_ERRORS = {
    "forbidden": "Only the world’s owner or an admin can change that.",
    "not_found": "sharever.app doesn’t have that any more. Refresh and try again.",
    "conflict": "That can’t change right now. Stop the world first, or check the limits on sharever.app.",
    "fenced": "Another PC hosts this world now. Refresh and try again.",
    "stale_revision": "Someone changed this world a moment ago. Connect loaded the new version: check it and save again.",
    "invalid_request": "sharever.app didn’t accept that. Check the values and try again.",
}
WORLD_ERRORS = {
    "forbidden": "Only the world’s owner can invite friends to it, and only friends can be invited.",
    "not_found": "sharever.app doesn’t know this world. Check that it still exists on sharever.app, then try again.",
}


class SocialModel(QObject):
    """State of the Friends page. ``client`` is social.SocialClient (or a fake); ``session`` the
    DeviceSession, read for the link and the site's contract minor. ``unauthorized`` is called when
    sharever.app refuses the device token (DeviceSession.check_now)."""

    changed = Signal()
    _done = Signal(object, object, object)   # (callback, result, error), emitted on the worker thread

    def __init__(self, client, session, parent=None, *, unauthorized=lambda: None, now=time.monotonic,
                 attempts=None):
        super().__init__(parent)
        self.client, self.session, self.unauthorized, self.now = client, session, unauthorized, now
        self.attempts = Path(attempts) if attempts is not None else None   # claimHost keys, kept across restarts
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-social")
        self.friends = Friends()
        self.crews = ()
        self.error = ""
        self.loading = False
        self.loaded = False
        self.busy = 0
        self.next_refresh = 0.0
        self.closed = False
        self._done.connect(self._finish)
        from . import uninstall
        uninstall.on_before_removal(self.forget_this_device)

    # State -----------------------------------------------------------------------------------------
    @property
    def linked(self):
        connection = getattr(self.session, "connection", None)
        return connection is not None and connection.state is ConnectionState.CONNECTED

    @property
    def supported(self):
        return (getattr(self.session, "site_minor", 0) or 0) >= SOCIAL_MINOR

    @property
    def presence(self):
        """True when sharever.app sends friends' presence (contract 2.5)."""
        return (getattr(self.session, "site_minor", 0) or 0) >= PRESENCE_MINOR

    @property
    def requests(self):
        """True when sharever.app takes start/save/stop requests and appear-offline from Connect (2.6)."""
        return (getattr(self.session, "site_minor", 0) or 0) >= REQUESTS_MINOR and not getattr(
            self.session, "requests_refused", False)

    @property
    def available(self):
        return self.client is not None and self.linked and self.supported and not self.closed

    def gate(self):
        """Why the Friends page can't load right now ("" when it can)."""
        if self.client is None:
            return "Friends aren’t available in this build."
        if not self.linked:
            return "Link this PC to your Sharever account to see your friends and crews."
        if not self.supported:
            return ("Friends in Connect need a newer sharever.app. The website is being updated: "
                    "until then, use Friends on sharever.app.")
        return ""

    def forget_this_device(self):
        """Remove Sharever Connect is about to delete this PC's sign-in: first remove this PC from the
        account on sharever.app (devices/revoke), so installing Connect again doesn't list it twice.
        Runs on the removal thread; best effort, never blocks the removal for long."""
        from .uninstall import DEVICE_FORGOTTEN
        if not self.available or not self.supported:
            return None
        try:
            reply = self.client.parity("devices/list", {})
            mine = [item.get("deviceId") for item in (reply or {}).get("devices") or ()
                    if isinstance(item, dict) and item.get("isThisDevice") is True and item.get("deviceId")]
            if len(mine) != 1:
                return None
            self.client.parity("devices/revoke", {"deviceId": mine[0]})
            return DEVICE_FORGOTTEN
        except Exception as error:   # noqa: BLE001 - the website can be removed by hand
            log.info("This PC stays on the account (%s)", type(error).__name__)
            return None

    def friend_ids(self):
        return {person.user_id for person in self.friends.friends}

    # Calls -----------------------------------------------------------------------------------------
    def _submit(self, work, callback):
        if not self.available:
            return False

        def run():
            try:
                result, error = work(), None
            except SocialError as failure:
                result, error = None, failure
            except Exception:  # never let a worker error vanish: show a generic failure
                log.exception("Social call failed")
                result, error = None, SocialError("server_error")
            if not self.closed:
                self._done.emit(callback, result, error)

        self.busy += 1
        self.worker.submit(run)
        return True

    def _finish(self, callback, result, error):
        self.busy = max(0, self.busy - 1)
        if self.closed:
            return
        if error is not None:
            log.warning("Sharever social call failed: %s %s", error.code, error.status or "")
            if error.code == "unauthorized":
                self.unauthorized()
        callback(result, error)
        self.changed.emit()

    def refresh(self, force=False):
        """Read friends, requests and crews. At most every REFRESH_EVERY seconds unless ``force``."""
        if self.loading or not self.available or (not force and self.now() < self.next_refresh):
            return False
        self.loading = True
        self.next_refresh = self.now() + REFRESH_EVERY
        client = self.client

        def read():
            return client.friends(), client.crews()

        def done(result, error):
            self.loading = False
            if error is not None:
                self.error = message(error, "load your friends")
                return
            self.friends, self.crews = result
            self.loaded, self.error = True, ""

        submitted = self._submit(read, done)
        if submitted:
            self.changed.emit()
        else:
            self.loading = False
        return submitted

    def _then_refresh(self, callback, action, overrides=None):
        def done(result, error):
            callback(result, None if error is None else message(error, action, overrides))
            if error is None or error.code in ("already_friends", "conflict"):
                self.next_refresh = 0
                self.refresh(force=True)
        return done

    def add_friend(self, handle, callback):
        return self._submit(lambda: self.client.request_friend(handle),
                            self._then_refresh(callback, "send that friend request"))

    def respond(self, person, accept, callback):
        return self._submit(lambda: self.client.respond(person.request_id, accept),
                            self._then_refresh(callback, "answer that request"))

    def join_crew(self, code, callback):
        return self._submit(lambda: self.client.join_crew(code),
                            self._then_refresh(callback, "join that crew", CREW_ERRORS))

    def request_world(self, world_id, action, callback):
        """Start, save or stop a web world through sharever.app; callback(id, error text or None)."""
        key = uuid.uuid4().hex
        verb = {"start": "start that world", "stop": "stop that world", "save": "save that world"}[action]
        return self._submit(lambda: self.client.request_world(world_id, action, key),
                            lambda result, error: callback(result, None if error is None else
                                                           start_error(error, verb, REQUEST_ERRORS)))

    def request_world_code(self, world_id, action, callback):
        """request_world with the error code too: callback(id, error text or None, error code or None)."""
        key = uuid.uuid4().hex
        verb = {"start": "start that world", "stop": "stop that world", "save": "save that world"}[action]
        return self._submit(lambda: self.client.request_world(world_id, action, key),
                            lambda result, error: callback(result, None if error is None else
                                                           start_error(error, verb, REQUEST_ERRORS),
                                                           None if error is None else start_code(error)))

    def set_appear_offline(self, value, callback):
        """callback(the value sharever.app keeps, error text or None)."""
        return self._submit(lambda: self.client.set_appear_offline(value),
                            lambda result, error: callback(result, None if error is None else
                                                           message(error, "change how friends see you")))

    @property
    def crew(self):
        """True when sharever.app takes crew hosting from Connect (2.7) and this heartbeat offers it."""
        return self.requests and getattr(self.session, "crew_replicas", False) is True

    def _keys(self):
        if self.attempts is None:
            return {}
        try:
            data = json.loads(self.attempts.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_keys(self, keys):
        if self.attempts is None:
            return
        try:
            self.attempts.parent.mkdir(parents=True, exist_ok=True)
            staged = self.attempts.with_name(self.attempts.name + ".tmp")
            staged.write_text(json.dumps(keys), encoding="utf-8")
            os.replace(staged, self.attempts)
        except OSError:
            log.warning("The claim key couldn’t be kept")

    def claim_key(self, world_id, attempt=None):
        """The idempotency key of this start attempt's next claim. The same one again while the last claim
        may not have reached sharever.app (a network error, Connect closed): it never claims twice."""
        world_id = str(world_id).lower()
        keys = self._keys()
        entry = keys.get(world_id) if isinstance(keys.get(world_id), dict) else None
        if (entry is not None and not entry.get("settled") and entry.get("attempt") == attempt
                and isinstance(entry.get("key"), str) and time.time() - float(entry.get("at", 0)) < 3600):
            return entry["key"]
        key = uuid.uuid4().hex
        keys = {name: item for name, item in keys.items() if isinstance(item, dict)
                and time.time() - float(item.get("at", 0)) < 86400}
        keys[world_id] = {"attempt": attempt, "key": key, "settled": False, "at": time.time()}
        self._save_keys(dict(list(keys.items())[-32:]))
        return key

    def _settle_key(self, world_id, key):
        keys = self._keys()
        entry = keys.get(str(world_id).lower())
        if isinstance(entry, dict) and entry.get("key") == key:
            entry["settled"] = True
            self._save_keys(keys)

    def claim_host(self, world_id, continue_from_last, callback, *, holds=None, attempt=None):
        """callback(new host epoch, error text or None, error code or None, latest save or None).
        The latest save comes with needs_latest_save: what this PC has to get from its crew first.

        A heartbeat goes first and the claim waits for its answer (at most HEARTBEAT_WAIT seconds), so
        sharever.app knows the copy this PC holds before it decides. ``holds`` {"sha256", "sizeBytes"}: the
        save verified in place here, sent to a site that takes it (2.12)."""
        if not self.available:
            return False
        minor = getattr(self.session, "site_minor", 0) or 0
        holds = holds if holds and minor >= HOLDS_MINOR else None
        # The key is reused only for the very same request: a "continue from my copy" or "clear and start
        # here" claim, or one holding another save, is a new request and gets its own key (0.4.8).
        shape = [bool(continue_from_last), (holds or {}).get("sha256")]
        key = self.claim_key(world_id, shape if attempt is None else [attempt, *shape])

        def done(result, error):
            text = None
            if error is None or error.code not in TRANSIENT:
                self._settle_key(world_id, key)
            if error is not None:
                text = start_error(error, "start that world here", CLAIM_ERRORS)
                if error.code == "needs_latest_save" and getattr(error, "latest", None) is None:
                    text = NO_LATEST   # the site didn't say which save: nothing to fetch
            callback(result, text, None if error is None else start_code(error), getattr(error, "latest", None))

        def claim():
            if not self._submit(lambda: self.client.claim_host(
                    world_id, key, continue_from_last, **({"holds": holds} if holds else {})), done):
                callback(None, "Link this PC to your Sharever account first.", "unlinked", None)

        heartbeat = getattr(self.session, "heartbeat_then", None)
        if not callable(heartbeat):
            claim()
            return True
        sent = []

        def beat(ok=False):
            if sent or self.closed:
                return
            sent.append(ok)
            claim()

        heartbeat(beat)
        if not sent:
            QTimer.singleShot(HEARTBEAT_WAIT * 1000, self, beat)
        return True

    @property
    def parity(self):
        """True when sharever.app takes the 2.8 calls from Connect (appParity is in this heartbeat)."""
        return self.crew and getattr(self.session, "app_parity", False) is True

    def call(self, path, body, callback, action="do that"):
        """One contract 2.8 call. callback(reply or None, error text or None, error code or None)."""
        def done(result, error):
            callback(result, None if error is None else message(error, action, PARITY_ERRORS),
                     None if error is None else error.code)

        return self._submit(lambda: self.client.parity(path, body), done)

    def set_host_opt_out(self, value, callback):
        return self._submit(lambda: self.client.set_host_opt_out(value),
                            lambda result, error: callback(result, None if error is None else
                                                           message(error, "change whether this PC hosts")))

    def members(self, world_id, callback):
        return self._submit(lambda: self.client.members(world_id),
                            lambda result, error: callback(result, None if error is None else
                                                           message(error, "read who can join", WORLD_ERRORS)))

    def invite(self, world_id, user_ids, callback):
        """Invite each friend in ``user_ids``; callback(count invited, error text or None)."""
        client, people = self.client, tuple(user_ids)

        def work():
            invited = 0
            for user_id in people:
                try:
                    client.invite(world_id, user_id)
                except SocialError as error:
                    if error.code != "conflict":   # already a member counts as done
                        if invited:
                            return invited, error
                        raise
                invited += 1
            return invited, None

        def done(result, error):
            if error is not None:
                callback(0, message(error, "send the invites", WORLD_ERRORS))
                return
            invited, partial = result
            callback(invited, None if partial is None else message(partial, "send every invite", WORLD_ERRORS))

        return self._submit(work, done)

    def close(self):
        self.closed = True
        self.worker.shutdown(wait=False, cancel_futures=True)
