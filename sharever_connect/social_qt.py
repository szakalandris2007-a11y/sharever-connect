"""Friends and crews for the UI: SocialClient calls on a worker thread, results back on the UI thread."""

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal

from .device_session import ConnectionState
from .social import PRESENCE_MINOR, REQUESTS_MINOR, SOCIAL_MINOR, Friends, SocialError, message

log = logging.getLogger("sharever.social")

REFRESH_EVERY = 20   # seconds between automatic refreshes (the site allows 30 calls a minute per device)
CREW_ERRORS = {"not_found": "That invite code doesn’t match a crew. Check it and try again.",
               "conflict": "You’re already in that crew."}
REQUEST_ERRORS = {
    "conflict": "That world is busy right now (starting, stopping or saving). Wait a moment and try again.",
    "fenced": "Another PC hosts this world now. Stop it on that PC first, then start it here.",
    "forbidden": "Only the world’s owner or an admin can start or stop it on its host PC.",
    "not_found": "sharever.app doesn’t know this world any more.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
}
CLAIM_ERRORS = {
    "forbidden": "Only crew members whose PCs can host can continue this world here.",
    "conflict": "This world is running or busy on another PC right now. Try again once it has stopped.",
    "fenced": "Another crew member started this world a moment ago. Join them instead.",
    "needs_latest_save": "Your copy isn’t the world’s newest save yet. Connect gets it from your crew while "
                         "they’re online, then you can start it here.",
    "not_found": "sharever.app doesn’t know this world any more.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
}
CONFLICT_REASONS = {
    "busy": "This world is starting or stopping right now. Try again in a moment.",
    "active": "This world is already running on another PC. Join it instead.",
}
NO_LATEST = ("The PC that hosted this world last hasn’t shared its newest save yet. It does that by itself "
             "as soon as it’s online with Connect; try again then, or start the world on that PC.")


STOP_ACTIVE = "This world runs on another PC. Stop it there, or on sharever.app."


def start_error(error, action, overrides):
    """What to say when starting a world was refused, using the site's conflict reason when it gives one."""
    if error.code == "conflict" and getattr(error, "reason", None) in CONFLICT_REASONS:
        if error.reason == "active" and action.startswith("stop"):
            return STOP_ACTIVE
        return CONFLICT_REASONS[error.reason]
    return message(error, action, overrides)


def start_code(error):
    """The error code a start passes on, telling a world starting on another PC apart from one running there."""
    code, reason = error.code, getattr(error, "reason", None)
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

    def __init__(self, client, session, parent=None, *, unauthorized=lambda: None, now=time.monotonic):
        super().__init__(parent)
        self.client, self.session, self.unauthorized, self.now = client, session, unauthorized, now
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

    def claim_host(self, world_id, continue_from_last, callback):
        """callback(new host epoch, error text or None, error code or None, latest save or None).
        The latest save comes with needs_latest_save: what this PC has to get from its crew first."""
        key = uuid.uuid4().hex

        def done(result, error):
            text = None
            if error is not None:
                text = start_error(error, "start that world here", CLAIM_ERRORS)
                if error.code == "needs_latest_save" and getattr(error, "latest", None) is None:
                    text = NO_LATEST   # the site didn't say which save: nothing to fetch
            callback(result, text, None if error is None else start_code(error), getattr(error, "latest", None))

        return self._submit(lambda: self.client.claim_host(world_id, key, continue_from_last), done)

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
