"""Friends and crews for the UI: SocialClient calls on a worker thread, results back on the UI thread."""

import logging
import time
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Signal

from .device_session import ConnectionState
from .social import PRESENCE_MINOR, SOCIAL_MINOR, Friends, SocialError, message

log = logging.getLogger("sharever.social")

REFRESH_EVERY = 20   # seconds between automatic refreshes (the site allows 30 calls a minute per device)
CREW_ERRORS = {"not_found": "That invite code doesn’t match a crew. Check it and try again.",
               "conflict": "You’re already in that crew."}
WORLD_ERRORS = {
    "forbidden": "Only the world’s owner can invite friends to it, and only friends can be invited.",
    "not_found": "sharever.app doesn’t know this world. Start it from the website once, then try again.",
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
