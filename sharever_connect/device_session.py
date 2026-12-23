"""Device pairing, heartbeat and rotation state machine, independent of Qt."""

import platform
import time
from dataclasses import dataclass, field, replace
from enum import Enum

from .device_protocol import CHECKPOINT_SITE_MINOR, V214_FEATURES, CREW_MINOR, PARITY_MINOR, REQUESTS_MINOR, SITE_FLOOR_MINOR, SITE_MINOR, V26_FEATURES, PRESENCE_FEATURES, V27_FEATURES, V28_FEATURES, AGENT_VERSION, COMMAND_ENDPOINTS, HANDOVER_FEATURES, account_display_name, ADMIN_MINOR, command_types, MAJOR, MINOR, ProtocolError, Reply, new_pkce, timestamp
from .device_store import Credential, CredentialStorageError
from .install_id import is_install_id


UNLINKED = "This PC was signed out on sharever.app. Sign in again to keep hosting and joining."
REVOKED = "This PC was removed from your account. Sign in again to keep hosting and joining."
SIGNED_OUT = "This PC is signed out of Sharever. Sign in to keep hosting and joining."
EXPIRED = "This PC’s sign-in ran out. Sign in again to keep hosting and joining."


def refused_text(reply):
    """What to say when sharever.app refused this PC's credential, by the reason it gave (2.10)."""
    reason = getattr(reply, "reason", None)
    return REVOKED if reason == "revoked" else EXPIRED if reason == "expired" else UNLINKED


class ConnectionState(Enum):
    NOT_CONNECTED = "Not connected"
    WAITING = "Waiting for approval"
    CONNECTED = "Connected"
    LOST = "Connection lost"
    RECONNECT = "Sign in again"


@dataclass(frozen=True)
class Connection:
    state: ConnectionState = ConnectionState.NOT_CONNECTED
    detail: str = "Sign in to your Sharever account."
    code: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class _Pairing:
    id: str = field(repr=False)
    verifier: str = field(repr=False)
    code: str = field(repr=False)
    deadline: float
    interval: float
    uncertain: bool = False


# A heartbeat may arrive this much later than announced (a busy PC loading ARK, a slow network) before
# commands and Sharever Network treat the link as unverified. 12 s was too tight on a loaded laptop.
AUTHORIZATION_GRACE = 45
REPORT_GAP = 2   # seconds between heartbeats sent early for a change of the web world's state

class DeviceSession:
    def __init__(self, store, transport, after, *, agent_version=AGENT_VERSION,
                 monotonic=time.monotonic, wall_time=time.time, device_name=None, install_id=None):
        self.store = store
        self.transport = transport
        self.after = after
        self.agent_version = agent_version
        self.now = monotonic
        self.wall_time = wall_time
        self.device_name = (device_name or platform.node()).strip()[:60] or "Windows PC"
        self.install_id = install_id if is_install_id(install_id) else None   # sent in pair/start (0.5.0)
        self.connection = Connection()
        self.on_change = lambda state: None
        self.on_heartbeat = lambda body: None
        self.reported_worlds = lambda: {}
        self.reported_replicas = lambda: {}   # crew copies kept here (contract 2.7), by world id
        self.command_worker_enabled = False
        self.extra_features = lambda: ()
        self.server_minor = None
        self.site_minor = 0  # the contract minor sharever.app itself speaks (social/* from 4)
        # True once a heartbeat that advertised the v2.3 admin commands was refused: later heartbeats
        # in this session advertise only the base commands, and the connection stays up.
        self.admin_refused = False
        self._advertised_admin = False
        self.requests_refused = False     # the site refused the v2.6 features once: don't offer them again
        self._advertised_requests = False
        self.crew_refused = False         # the same for v2.7 crew copies
        self.crew_replicas = False        # crewReplicas is advertised in the heartbeat being built or sent
        self.parity_refused = False       # the same for v2.8 app parity
        self.app_parity = False           # appParity is advertised: Connect shows the 2.8 screens
        self.crew_checkpoints = False     # crewCheckpoints is advertised (2.14): crew checkpoints during play
        # Whether the player appears offline to friends (contract 2.6 heartbeat "appearOffline");
        # None until the site says.
        self.appear_offline = None
        self.presence_mode = None   # 0.5.0 heartbeat presenceMode: online | invisible | offline; None from an older site
        self.host_opt_out = None   # contract 2.7: crew worlds kept off this player's PCs
        self.account_display_name = None  # in memory only; never persisted or logged
        self._names_saved = 0             # a heartbeat sent before the last saved name doesn't bring the old one back
        self._credential = None
        self._pairing = None
        # Why the last pairing ended without a key, for signing in (signin_pairing): "start_rate_limited",
        # "start_failed", "expired", "refused", "failed", "save_failed" or "cancelled"; None while it goes on.
        self.pairing_failure = None
        self.pairing_retry_after = 0
        # Why this PC lost its key, for the Sign in screen's bar: "removed" (from another PC), "expired"
        # (90 days offline) or None.
        self.signed_out_reason = None
        self._last_poll = None
        self._cancel_request = None
        self._cancel_timer = None
        self._cancel_report = None
        self._cancel_snapshot = None
        self._report_not_before = 0
        self._state_not_before = 0       # report_now: the web world's state goes out at most this often
        self._state_again = False
        self._beat_seq = 0          # heartbeats sent so far
        self._beat_waiters = []     # (seq when asked, callback): heartbeat_then
        self._generation = 0
        self._start_not_before = 0
        self._rotate_not_before = 0
        self._heartbeat_not_before = 0
        self._check_not_before = 0
        self._verified_until = 0
        self._expires = 0
        self._retry = 5

    @property
    def has_current_authorization(self):
        return (self._credential is not None and not self._credential.rotation_pending
                and self.connection.state is ConnectionState.CONNECTED
                and self.now() < min(self._expires, self._verified_until))

    def network_token(self):
        """The device token for Sharever Network's (and Friends') sharever.app calls, or None.

        Given while the link is up or only briefly lost: a heartbeat that is a few seconds late must not
        read as "link this PC again" (0.3.4 two-PC test). sharever.app itself answers 401 for a removed
        PC, and that checks the link at once. Read from other threads; it only reads the credential.
        """
        credential = self._credential
        if (credential is None or credential.rotation_pending or self.now() >= self._expires
                or self.connection.state not in (ConnectionState.CONNECTED, ConnectionState.LOST)):
            return None
        return credential.token

    @property
    def device_id(self):
        """This PC's device id on the account it is linked to, or None (read for the seen-PCs store's key)."""
        credential = self._credential
        return getattr(credential, "device_id", None) if credential is not None else None

    @property
    def command_identity(self):
        if (self.has_current_authorization and (self.server_minor or 0) >= 2
                and {"commands:read", "commands:report"}.issubset(self._credential.scopes)):
            return self._credential.device_id
        return None

    def command_request(self, endpoint, payload, callback):
        if endpoint not in COMMAND_ENDPOINTS or self.command_identity is None:
            return None
        generation, token = self._generation, self._credential.token

        def receive(reply):
            if (generation != self._generation or self._credential is None
                    or self._credential.token != token or self._credential.rotation_pending):
                callback(Reply())
                return
            if reply.status == 401:
                self._require_reconnect(UNLINKED)
            callback(reply)

        return self.transport.request(endpoint, payload, token, receive)

    def check_now(self):
        """Another sharever.app call (friends' worlds, Sharever Network, Ask Sharever) was refused with 401:
        the device may have been unlinked on the site. Ask with a heartbeat now instead of at the next
        scheduled one, so an unlinked PC says so within seconds. At most every 15 seconds."""
        if (self.connection.state is not ConnectionState.CONNECTED or self._credential is None
                or self._credential.rotation_pending or self._cancel_request is not None
                or self.now() < self._check_not_before):
            return False
        self._check_not_before = self.now() + 15
        self._heartbeat_not_before = 0
        self._schedule(0, self._heartbeat)
        return True

    def report_now(self):
        """The web world hosted here changed state (started, stopped, crashed): tell sharever.app within
        seconds instead of at the next scheduled heartbeat. At most every REPORT_GAP seconds; a change
        while a heartbeat is on its way is sent right after it."""
        if (self.connection.state is not ConnectionState.CONNECTED or self._credential is None
                or self._credential.rotation_pending):
            return False
        if self._cancel_request is not None:
            self._state_again = True
            return True
        self._heartbeat_not_before = 0
        self._schedule(max(0, self._state_not_before - self.now()), self._heartbeat)
        self._state_not_before = self.now() + REPORT_GAP
        return True

    def heartbeat_then(self, callback):
        """Send a heartbeat now (what this PC holds goes with it), then ``callback(ok)`` once a heartbeat that
        left after this call was answered: a claim must never reach sharever.app before the copy it rests
        on (0.4.8). False, with ``callback(False)`` at once, when there is no link to send it on."""
        if not self.report_now():
            callback(False)
            return False
        self._beat_waiters.append((self._beat_seq, callback))
        return True

    def _release_beats(self, seq, ok):
        ready = [item for item in self._beat_waiters if item[0] < seq]
        if not ready:
            return
        self._beat_waiters = [item for item in self._beat_waiters if item[0] >= seq]
        for _, callback in ready:
            try:
                callback(ok)
            except Exception:   # noqa: BLE001  one waiter never stops the session
                pass

    def start(self):
        try:
            self._credential = self.store.load()
        except CredentialStorageError:
            self._publish(ConnectionState.RECONNECT, "Connect couldn’t open this PC’s saved sign-in. Sign in "
                                                     "again.")
            return
        if self._credential:
            self._expires = self.now() + (timestamp(self._credential.expires_at) - self.wall_time())
            self._publish(ConnectionState.LOST, "Checking this PC’s connection to Sharever.")
            self._heartbeat()

    def begin_pairing(self):
        if self.connection.state not in (ConnectionState.NOT_CONNECTED, ConnectionState.RECONNECT):
            return
        if self.now() < self._start_not_before:
            self.pairing_failure = "start_rate_limited"
            self.pairing_retry_after = self._start_not_before - self.now()
            self._publish(self.connection.state, "Sharever is getting too many requests. Wait a minute, then try "
                                                 "again.")
            return
        self._stop_pending()
        self._set_account(None)
        self.pairing_failure = None
        self._last_poll = None
        verifier, challenge = new_pkce()
        self._publish(ConnectionState.WAITING, "Getting a code from Sharever…")
        start = {
            "contract": MAJOR, "deviceName": self.device_name, "agentVersion": self.agent_version,
            "platform": "windows", "codeChallenge": challenge, "codeChallengeMethod": "S256",
        }
        if self.install_id:
            start["installId"] = self.install_id   # this PC's own row is reused, not a new PC added
        self._send("pair/start", start, lambda reply: self._pair_started(reply, verifier))

    def cancel_pairing(self):
        if self.connection.state is not ConnectionState.WAITING:
            return
        self._stop_pending()
        self._pairing = None
        self.pairing_failure = "cancelled"
        self._publish(ConnectionState.NOT_CONNECTED,
                      "Linking cancelled. If you already approved this PC, remove the extra entry under Your PCs on "
                      "sharever.app.")

    def close(self):
        self._stop_pending()
        self._pairing = None
        self._credential = None
        self._verified_until = 0
        self.server_minor = None
        self.site_minor = 0  # the contract minor sharever.app itself speaks (social/* from 4)
        self.appear_offline = None
        self.presence_mode = None
        self.host_opt_out = None   # contract 2.7: crew worlds kept off this player's PCs
        self.account_display_name = None

    def _set_account(self, name):
        if name != self.account_display_name:
            self.account_display_name = name
            self.on_change(self.connection)

    def name_saved(self, name):
        """This PC's player just saved a new display name on sharever.app: show it at once, everywhere."""
        shown = account_display_name({"account": {"displayName": name}})
        if self._credential is None or shown is None:
            return
        self._names_saved += 1
        self._set_account(shown)

    def _publish(self, state, detail, code=None):
        current = Connection(state, detail, code)
        if current != self.connection:
            self.connection = current
            self.on_change(current)

    def _stop_pending(self):
        self._generation += 1
        for cancel in (self._cancel_request, self._cancel_timer, self._cancel_report, self._cancel_snapshot):
            if cancel:
                cancel()
        self._cancel_request = self._cancel_timer = None
        self._cancel_report = self._cancel_snapshot = None

    def report_world(self, payload, callback):
        """Send an actual observation for a caller-supplied authorized world."""
        return self._report("worlds/report", 2, payload, callback)

    def report_players(self, payload, callback):
        """POST worlds/players (contract v2.3): the player list a world.players command read."""
        return self._report("worlds/players", ADMIN_MINOR, payload, callback)

    def _report(self, endpoint, minor, payload, callback):
        if (not self.has_current_authorization or (self.server_minor or 0) < minor
                or "commands:report" not in self._credential.scopes
                or self._cancel_report or self.now() < self._report_not_before):
            return False
        generation, token = self._generation, self._credential.token
        self._report_not_before = self.now() + 3.1

        def receive(reply):
            if generation != self._generation:
                return
            self._cancel_report = None
            if self._credential is None or self._credential.token != token or self._credential.rotation_pending:
                return
            if reply.error == "unauthorized":
                self._require_reconnect(UNLINKED)
            if reply.error == "rate_limited":
                self._report_not_before = self.now() + (reply.retry_after or 60)
            callback(reply)

        self._cancel_report = self.transport.request(endpoint, payload, token, receive)
        return True

    def report_snapshot(self, payload, callback):
        """POST snapshots/report (host handover): a source package or a verified replica.

        Returns False when it can't be sent now (no current authorization, or one is in flight);
        the caller tries again later. ``callback`` gets the Reply (body {"snapshotId"} on success).
        """
        if (not self.has_current_authorization or (self.server_minor or 0) < 2
                or "commands:report" not in self._credential.scopes or self._cancel_snapshot):
            return False
        generation, token = self._generation, self._credential.token

        def receive(reply):
            if generation != self._generation:
                return
            self._cancel_snapshot = None
            if self._credential is None or self._credential.token != token or self._credential.rotation_pending:
                callback(Reply())
                return
            if reply.error == "unauthorized":
                self._require_reconnect(UNLINKED)
            callback(reply)

        self._cancel_snapshot = self.transport.request("snapshots/report", payload, token, receive)
        return True

    def _schedule(self, delay, action):
        if self._cancel_timer:
            self._cancel_timer()

        def run():
            self._cancel_timer = None
            action()

        self._cancel_timer = self.after(max(0, delay), run)

    def _send(self, endpoint, data, handle, *, authenticated=False):
        generation = self._generation

        def receive(reply):
            if generation == self._generation:
                self._cancel_request = None
                handle(reply)

        self._cancel_request = self.transport.request(
            endpoint, data, self._credential.token if authenticated else None, receive)

    def _pair_started(self, reply, verifier):
        if reply.error:
            self.pairing_failure = "start_rate_limited" if reply.error == "rate_limited" else "start_failed"
            self.pairing_retry_after = reply.retry_after or (60 if reply.error == "rate_limited" else 0)
            if reply.error == "rate_limited" or reply.retry_after:
                self._start_not_before = self.now() + (reply.retry_after or 60)
            detail = ("Sharever is getting too many requests. Wait a minute, then try "
                      "again." if reply.error == "rate_limited"
                      else "Sharever couldn’t create a code right now. Try again in a few minutes.")
            self._publish(ConnectionState.NOT_CONNECTED, detail)
            return
        data = reply.body
        try:
            reference = reply.server_date if reply.server_date is not None else self.wall_time()
            remaining = min(600, timestamp(data["expiresAt"]) - reference)
        except ProtocolError:
            remaining = 0
        if remaining <= 0:
            self.pairing_failure = "expired"
            self._publish(ConnectionState.NOT_CONNECTED, "The code expired. Press Sign in to get a new one.")
            return
        self._pairing = _Pairing(data["pairingId"], verifier, data["userCode"],
                                 self.now() + remaining, data["pollIntervalSec"])
        self._publish(ConnectionState.WAITING, "Enter this code under Your PCs on sharever.app and approve this "
                                               "PC.", data["userCode"])
        self._schedule_poll(self._pairing.interval)

    def _schedule_poll(self, delay):
        self._schedule(min(delay, self._pairing.deadline - self.now()), self._poll)

    POLL_GAP = 4.5   # pair/redeem answers slow_down when asked again within 4 s

    def poll_now(self):
        """Ask for the key at once (this PC's own code was just approved), not before POLL_GAP since the last
        ask, and never past the code's deadline."""
        if self._pairing is None or self.connection.state is not ConnectionState.WAITING:
            return False
        if self._cancel_request is not None:
            return True   # an ask is on its way: its answer schedules the next one
        since = None if self._last_poll is None else self.now() - self._last_poll
        self._schedule_poll(0 if since is None or since >= self.POLL_GAP else self.POLL_GAP - since)
        return True

    def _poll(self):
        pending = self._pairing
        self._last_poll = self.now()
        if self.now() >= pending.deadline:
            self._end_pairing("The code expired. Press Sign in to get a new one.")
            return
        self._send("pair/redeem", {"contract": MAJOR, "pairingId": pending.id, "codeVerifier": pending.verifier},
                   self._pair_redeemed)
        # A hanging request cannot extend the user's approval window.
        self._schedule(pending.deadline - self.now(),
                       lambda: self._end_pairing("The code expired. If you already approved this PC, check Your PCs "
                                                 "on "
                                                 "sharever.app. Then sign in again."))

    def _end_pairing(self, detail, failure="expired"):
        self._stop_pending()
        self._pairing = None
        if self.pairing_failure is None:
            self.pairing_failure = failure
        self._publish(ConnectionState.NOT_CONNECTED, detail)

    def _pair_redeemed(self, reply):
        pending = self._pairing
        if reply.error in ("invalid_grant", "expired", "forbidden", "unauthorized"):
            detail = ("Connect couldn’t get your approval. If you approved this PC, remove the extra entry "
                      "under Your PCs on sharever.app, then sign in again.") if pending.uncertain else (
                      "This sign-in request was declined or is no longer valid. Sign in again to get a new code.")
            self._end_pairing(detail, "refused")
            return
        if reply.error:
            interval = pending.interval
            if reply.error == "slow_down":
                interval += 5
            delay = max(interval, reply.retry_after)
            if reply.error in ("connection_lost", "rate_limited"):
                delay = max(delay, 30 if reply.error == "rate_limited" else 10)
            if reply.error not in ("authorization_pending", "slow_down", "rate_limited", "connection_lost"):
                self._end_pairing("Sharever couldn’t finish setting up this PC. Check Your PCs on sharever.app, then "
                                  "try again.", "failed")
                return
            self._pairing = replace(pending, interval=interval, uncertain=pending.uncertain or reply.error == "connection_lost")
            text = ("Can’t reach Sharever right now. Connect keeps trying until the code expires."
                    if reply.error == "connection_lost" else "Enter this code under Your PCs on sharever.app and "
                                                             "approve this PC.")
            self._publish(ConnectionState.WAITING, text, pending.code)
            self._schedule_poll(delay)
            return
        self._stop_pending()
        self._pairing = None
        data = reply.body
        credential = Credential(data["deviceId"], data["deviceCredential"], data["credentialExpiresAt"],
                                tuple(data["scopes"]), self.agent_version)
        reference = reply.server_date if reply.server_date is not None else self.wall_time()
        try:
            remaining = timestamp(credential.expires_at) - reference
            if remaining <= 0 or "heartbeat" not in credential.scopes:
                raise ProtocolError
            self.store.save(credential)
        except (ProtocolError, CredentialStorageError) as error:
            self.pairing_failure = "save_failed" if isinstance(error, CredentialStorageError) else "failed"
            self._publish(ConnectionState.RECONNECT, "This PC couldn’t save its sign-in. Check Your PCs on "
                                                     "sharever.app, then sign in again.")
            return
        self._credential = credential
        self._expires = self.now() + remaining
        self._retry = 5
        self._rotate_not_before = 0
        self._heartbeat_not_before = 0
        self._publish(ConnectionState.LOST, "Approval received. Checking this PC’s connection.")
        self._heartbeat()

    def _heartbeat(self):
        if self.now() >= self._expires:
            self._require_reconnect("This PC’s sign-in ran out. Sign in again.")
            return
        if self.now() < self._heartbeat_not_before:
            self._schedule(min(self._heartbeat_not_before, self._expires) - self.now(), self._heartbeat)
            return
        capabilities = {"contractMinor": MINOR}
        if self.command_worker_enabled:
            extra = [feature for feature in self.extra_features() if feature in HANDOVER_FEATURES]
            commands = command_types(None if self.admin_refused else self.server_minor)
            self._advertised_admin = len(commands) > len(command_types(None))
            if self._advertised_admin:
                extra.append("worldName")  # v2.3, so it falls back together with the admin commands
            self._advertised_requests = (self.site_minor or 0) >= REQUESTS_MINOR and not self.requests_refused
            if self._advertised_requests:
                extra.extend(V26_FEATURES)
                extra.extend(PRESENCE_FEATURES)   # asks for presenceMode back (Invisible, presence.py)
                capabilities["contractMinor"] = REQUESTS_MINOR   # the highest minor Connect fully speaks then
            self.crew_replicas = (self._advertised_requests and (self.site_minor or 0) >= CREW_MINOR
                                  and not self.crew_refused)
            if self.crew_replicas:
                extra.extend(V27_FEATURES)
                capabilities["contractMinor"] = CREW_MINOR
            self.app_parity = (self.crew_replicas and (self.site_minor or 0) >= PARITY_MINOR
                               and not self.parity_refused)
            if self.app_parity:
                extra.extend(V28_FEATURES)
                capabilities["contractMinor"] = PARITY_MINOR
                if (self.site_minor or 0) >= SITE_FLOOR_MINOR:
                    capabilities["contractMinor"] = min(self.site_minor, SITE_MINOR)
            self.crew_checkpoints = self.app_parity and (self.site_minor or 0) >= CHECKPOINT_SITE_MINOR
            if self.crew_checkpoints:
                extra.extend(V214_FEATURES)
            capabilities |= {"games": {"ark_se": {"branches": ["public"], "commands": list(commands)}},
                             "features": ["worldReport", "commandLease", "deletedWorlds", *extra]}
        else:
            self._advertised_admin = self._advertised_requests = self.crew_replicas = self.app_parity = False
            self.crew_checkpoints = False
        reported = {"capabilities": capabilities}
        worlds = self.reported_worlds()
        if worlds:
            reported["worlds"] = worlds
        if self.crew_replicas:
            try:
                replicas = dict(list(self.reported_replicas().items())[:50])   # the site keeps 50
            except Exception:   # a copy that can't be read now is reported next time
                replicas = {}
            if replicas:
                reported["replicas"] = replicas
        self._beat_seq += 1
        seq = self._beat_seq
        names = self._names_saved

        def done(reply):
            try:
                self._heartbeat_done(reply, names)
            finally:
                self._release_beats(seq, not reply.error)

        self._send("heartbeat", {
            "contract": MAJOR, "agentVersion": self.agent_version,
            "reported": reported,
        }, done, authenticated=True)

    def parity_pending(self):
        """True while sharever.app takes the 2.8 screens but no heartbeat has offered them yet."""
        return (self.command_worker_enabled and not self.app_parity and not self.parity_refused
                and not self.crew_refused and not self.requests_refused
                and (self.site_minor or 0) >= PARITY_MINOR)

    def _heartbeat_done(self, reply, names=None):
        if reply.error in ("unauthorized", "forbidden", "expired"):
            if (getattr(reply, "reason", None) == "expired" and self._credential is not None
                    and not self._credential.rotation_pending):
                self._rotate()   # only the credential ran out: renew it quietly
                return
            self._require_reconnect(refused_text(reply))
            return
        if reply.error in ("invalid_request", "protocol_error") and (
                self._advertised_admin or self._advertised_requests or self.crew_replicas):
            # The site (or Connect's own wire check) refused the newer capabilities. Keep the
            # connection and send older ones right away: the v2.6 features go first, then the admin commands.
            if self.app_parity:
                self.parity_refused = True
            elif self.crew_replicas:
                self.crew_refused = True
            elif self._advertised_requests:
                self.requests_refused = True
            else:
                self.admin_refused = True
            self._heartbeat_not_before = 0
            self._schedule(1, self._heartbeat)
            return
        if reply.error:
            self._connection_lost(reply)
            return
        data = reply.body
        try:
            seconds_left = timestamp(data["credentialExpiresAt"]) - timestamp(data["serverTime"])
            interval = data["nextHeartbeatSec"]
            if interval < 1:
                raise ProtocolError
        except ProtocolError:
            self._connection_lost(reply)
            return
        if seconds_left <= 0:
            self._require_reconnect("This PC’s sign-in ran out. Sign in again.")
            return
        self._expires = self.now() + seconds_left
        self._heartbeat_not_before = self.now() + interval
        self.server_minor = min(MINOR, max(0, data.get("contractMinor", 0)))
        minor = data.get("contractMinor", 0)
        from .social import note_minor
        note_minor(data.get("contractMinor"))
        before, self.site_minor = self.site_minor, minor if type(minor) is int and 0 <= minor < 1000 else 0
        offline = data.get("appearOffline") if self._advertised_requests else None
        # 0.5.0: presenceMode, when the site sends it, says it all. Invisible looks offline to friends but still
        # hosts and joins, so only Offline counts as appearing offline here (presence.py).
        mode = data.get("presenceMode") if self._advertised_requests else None
        mode = mode if mode in ("online", "invisible", "offline") else None
        if mode is not None:
            offline = mode == "offline"
        offline_changed = (type(offline) is bool and offline != self.appear_offline) or mode != self.presence_mode
        self.presence_mode = mode
        if type(offline) is bool and offline != self.appear_offline:
            self.appear_offline = offline
        opt_out = data.get("hostOptOut") if self.crew_replicas else None
        if type(opt_out) is bool and opt_out != self.host_opt_out:
            self.host_opt_out = opt_out
            offline_changed = True   # Settings shows it
        if (self.site_minor != before or offline_changed) and self.connection.state is ConnectionState.CONNECTED:
            self.on_change(self.connection)   # pages gated on the site's contract (Friends) look again
        recovered_rotation = self._credential.rotation_pending
        changed = replace(self._credential, expires_at=data["credentialExpiresAt"], rotation_pending=False)
        if changed != self._credential:
            try:
                self.store.save(changed)
            except CredentialStorageError:
                self._connection_lost(reply, "Connect couldn’t save this PC’s renewed link. It will try again "
                                             "automatically.")
                return
            self._credential = changed
        if recovered_rotation:
            self._rotate_not_before = max(self._rotate_not_before, self.now() + 60)
        self._retry = 5
        self._verified_until = self.now() + interval + AUTHORIZATION_GRACE
        self._publish(ConnectionState.CONNECTED, "This PC is linked to your Sharever account.")
        if names is None or names == self._names_saved:
            self._set_account(account_display_name(data))
        # Only before the credential runs out (0.4.8): sharever.app revokes the old token at once, so a rotation
        # whose answer is lost costs the link and, after a re-link, the device id. An update never rotates.
        rotation_due = seconds_left < 14 * 86400
        if rotation_due and self.now() >= self._rotate_not_before:
            self._rotate()
        elif self.parity_pending():
            # The first answer named a site that takes more than this heartbeat offered: offer it now, not
            # after the interval, so the Worlds list shows at once instead of a stand-in first (0.4.8). At once,
            # not a second later: the window waits for this answer before it shows (build12: ~1 s of the start).
            self._heartbeat_not_before = 0
            self._schedule(0, self._heartbeat)
            self.on_heartbeat(data)
        else:
            self._schedule(min(interval, seconds_left), self._heartbeat)
            if self._state_again:      # the world changed while this heartbeat was on its way
                self._state_again = False
                self._heartbeat_not_before = 0
                self._schedule(REPORT_GAP, self._heartbeat)
                self._state_not_before = self.now() + 2 * REPORT_GAP
            self.on_heartbeat(data)

    def _rotate(self):
        pending = replace(self._credential, rotation_pending=True)
        try:
            self.store.save(pending)
        except CredentialStorageError:
            self._connection_lost(None, "Connect couldn’t save this PC’s renewed link. It will try again "
                                        "automatically.")
            return
        self._credential = pending
        self._send("credential/rotate", {}, self._rotation_done, authenticated=True)

    def _rotation_done(self, reply):
        if reply.error in ("unauthorized", "forbidden", "expired"):
            self._require_reconnect(refused_text(reply))
            return
        if reply.error:
            self._rotate_not_before = self.now() + (reply.retry_after or (3600 if reply.error == "rate_limited" else 60))
            self._connection_lost(reply, "Checking that Sharever renewed this PC’s sign-in…",
                                  honor_retry=reply.error != "rate_limited" or bool(reply.retry_after))
            return
        data = reply.body
        previous = self._credential
        try:
            if (data["deviceId"] != previous.device_id or data["deviceCredential"] == previous.token
                    or timestamp(data["credentialExpiresAt"]) <= (reply.server_date if reply.server_date is not None else self.wall_time())):
                raise ProtocolError
            renewed = Credential(previous.device_id, data["deviceCredential"], data["credentialExpiresAt"],
                                 tuple(data.get("scopes", previous.scopes)), self.agent_version)
            if "heartbeat" not in renewed.scopes:
                raise ProtocolError
            self.store.save(renewed)
        except (ProtocolError, CredentialStorageError):
            self._require_reconnect("Sharever may have renewed this PC’s sign-in, but Connect couldn’t save it. "
                                    "Sign in again.")
            return
        self._credential = renewed
        self._verified_until = 0
        reference = reply.server_date if reply.server_date is not None else self.wall_time()
        self._expires = self.now() + timestamp(renewed.expires_at) - reference
        self._publish(ConnectionState.LOST, "Checking the renewed connection to Sharever.")
        self._heartbeat_not_before = 0   # check it now: not after the interval of the heartbeat before
        self._heartbeat()

    def _connection_lost(self, reply, detail="Connect will reconnect to Sharever "
                                             "automatically.", *, honor_retry=True):
        self._verified_until = 0
        self.server_minor = None
        self.site_minor = 0  # the contract minor sharever.app itself speaks (social/* from 4)
        self.appear_offline = None
        self.presence_mode = None
        self.host_opt_out = None   # contract 2.7: crew worlds kept off this player's PCs
        self._publish(ConnectionState.LOST, detail)
        delay = self._retry
        if reply and honor_retry:
            delay = max(delay, reply.retry_after, 60 if reply.error == "rate_limited" and not reply.retry_after else 0)
        self._retry = min(self._retry * 2, 120)
        self._schedule(min(delay, self._expires - self.now()), self._heartbeat)

    @property
    def has_key(self):
        """True while this PC has a saved key (read at start, or taken while signing in)."""
        return self._credential is not None

    def sign_out(self):
        """Settings > Sign out, once sharever.app was told (or the player chose "on this PC only"): only the
        saved key goes. Saves, server files and settings stay; the window shows Welcome (no banner)."""
        self._require_reconnect(SIGNED_OUT)
        self.signed_out_reason = None

    def _require_reconnect(self, detail):
        self.signed_out_reason = "removed" if detail in (REVOKED, UNLINKED) else "expired" if "ran out" in detail else None
        self._stop_pending()
        self._credential = None
        self._verified_until = 0
        self.server_minor = None
        self.site_minor = 0  # the contract minor sharever.app itself speaks (social/* from 4)
        self.appear_offline = None
        self.presence_mode = None
        self.host_opt_out = None   # contract 2.7: crew worlds kept off this player's PCs
        try:
            self.store.save(None)
        except CredentialStorageError:
            detail += " Connect couldn’t clear the saved connection."
        self.account_display_name = None
        self._publish(ConnectionState.RECONNECT, detail)
