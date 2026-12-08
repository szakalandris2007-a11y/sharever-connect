"""Sharever Network for Connect: netd's sessions, driven by hosting and joining.

``NetworkLink`` owns a ``sharever_network.NetworkSupervisor`` (created on first use) and tells it
which worlds this PC carries. netd 0.3 runs several worlds at once, so both can run together:

* host: while a local world is Live, its game ports [game, game + 1, query] are shared.
  The RCON port is never passed (it is not even known here). Save and stop leaves that world.
* guest: while this PC visits a friend's world. When this PC also hosts, the mirror moves to
  free local ports (guest_port_map). Leaving the friend leaves that world only.

netd stops when no world is left, and when Connect exits.

Calls from the UI thread never block: the supervisor works on its own thread, and status
reads (a local HTTP call to netd) run on a small worker whose result is passed to ``publish``.
A failing netd never raises into hosting; it only shows up as ``NetworkStatus.problem``.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

log = logging.getLogger("sharever_connect.network")

# Steam's LAN browser looks for servers on these query ports only.
STEAM_LAN_QUERY_PORTS = range(27015, 27021)
MIRROR_OFFSET = 10000
MAX_MEMBERS = 16
# ARK's default ports: netd (0.4+) keeps guest mirrors off them, so hosting and visiting never collide.
RESERVED_PORTS = (7777, 7778, 27015)
RELAY_RATE = 12 * 125_000         # bytes/s: netd paces file transfers through the relay at 12 Mbit/s
TRANSFER_STATES = ("offered", "waiting", "running", "verifying", "done", "failed", "cancelled")
MAX_TRANSFERS = 16

STATES = ("off", "starting", "running", "restarting", "error")

PROBLEMS = {
    "start": "Sharever Network couldn’t start. Friends on your home network can still join. Restart Connect to try "
             "again.",
    "restarting": "Sharever Network stopped. Reconnecting, usually within a few seconds…",
    "port": "Another program is using a network port the game needs. Connect keeps trying. Closing other game "
            "servers may help.",
    "unauthorized": "Link this PC to Sharever again to use Sharever Network.",
    "forbidden": ("sharever.app doesn’t let this PC into this world. Check on sharever.app that you’re a "
                  "member of it; Connect keeps trying."),
    "not_running": ("Waiting for sharever.app to see the world running. Connect keeps asking; friends can "
                    "join as soon as it does."),
    "offline": "Can’t reach Sharever right now. Your friends stay connected and Connect keeps trying.",
    "rate_limited": "Sharever is busy. Connect tries again in a minute.",
    "backend": "Couldn’t update the list of friends who can connect. Connect keeps trying.",
    "netd": "Sharever Network isn’t answering. Connect keeps trying.",
    "firewall": "Windows Firewall may block direct connections. Your friends can still connect through the Sharever "
                "Relay, a backup route with a slightly higher ping.",
}


@dataclass(frozen=True)
class NetworkMember:
    name: str
    state: str                    # "connected" | "searching" | "reconnecting"
    path: str | None = None       # "direct" | "relay" | None while searching
    ping_ms: int | None = None
    loss_percent: int | None = None
    rating: str = "unknown"       # "good" | "ok" | "poor" | "unknown"
    warnings: tuple = ()          # "relay", "high_ping", "very_high_ping", "packet_loss", "unstable"
    is_host: bool = False         # hosts the world this member is listed under (in WorldNetwork.members)
    device_id: str | None = None  # the member's Sharever device id, when netd knows it
    jitter_ms: int | None = None  # spread of netd's recent pings (slowest minus fastest)


@dataclass(frozen=True)
class WorldNetwork:
    """One world this PC carries on Sharever Network: its own (host) or a friend's (guest)."""

    world: str                    # Sharever world id
    role: str                     # "host" | "guest"
    members: tuple = ()           # NetworkMember in this world
    game_traffic: str | None = None   # "on" | "waiting_for_host" | "error" | None
    active_game_sessions: int = 0
    problem: str = ""             # one short user-facing line, "" when all is well
    members_connected: int = 0
    world_name: str | None = None # the world's name (local world title, or the friend's world as listed)
    host_name: str | None = None  # who hosts it (this PC's name for "host", the friend's for "guest")
    self_path: str | None = None  # guest only: this PC's link to the host, "direct" | "relay"
    self_ping_ms: int | None = None   # guest only: ping to the host
    local_ports: tuple = ()       # guest only: (local, remote) port pairs netd actually mirrors on this PC
    backend_error: str | None = None  # sharever.app's short error code for this world, None when fine

    def local_port(self, remote):
        """The port on this PC that mirrors the friend's ``remote`` port (the same one when not moved)."""
        return next((local for local, far in self.local_ports if far == remote), remote)


FIREWALL_STATES = ("unknown", "ok", "needs_permission", "asking", "declined")


@dataclass(frozen=True)
class NetworkStatus:
    """What the UI shows about Sharever Network. Plain values only; safe to hand to the UI thread.

    A PC can host its own world and visit a friend's at once: ``worlds`` has one entry per world
    (``host`` and ``guest`` pick them out). ``firewall`` says whether the "Sharever Network" rule is
    in place: "needs_permission" or "declined" means the UI may offer HostingJobs.allow_network_firewall();
    the network runs either way (through Sharever's relay when direct links are blocked).
    """

    state: str = "off"            # supervisor state: off | starting | running | restarting | error
    worlds: tuple = ()            # WorldNetwork, oldest first
    members: tuple = ()           # NetworkMember across all worlds, at most 16
    problem: str = ""             # one short user-facing line, "" when all is well
    restarts: int = 0
    firewall: str = "unknown"     # unknown | ok | needs_permission | asking | declined
    # File transfers (host handovers), as dicts: transfer (sha256), world, direction ("send" | "receive"),
    # state (TRANSFER_STATES), bytes, size, error (short, "" when fine). No paths, no peers.
    transfers: tuple = ()
    # sharever.app refused this PC's device token (the PC may have been unlinked on the site).
    unauthorized: bool = False

    @property
    def active(self):
        return self.state != "off"

    def world(self, world_id):
        return next((item for item in self.worlds if item.world == world_id), None)

    @property
    def host(self):
        return next((item for item in self.worlds if item.role == "host"), None)

    @property
    def guest(self):
        return next((item for item in self.worlds if item.role == "guest"), None)


OFF = NetworkStatus()


def guest_port_map(remote_ports, busy):
    """Local ports for a friend's world mirror when this PC already uses some of them.

    ``remote_ports`` is (game, game + 1, query) of the friend's world; ``busy`` holds the
    ports this PC's own world uses. Returns netd's "local=remote,..." text, or None when
    nothing collides. Game ports move up by 10000 (down when that is out of range); the
    query port stays in Steam's LAN range 27015-27020 so the LAN list still finds it.
    """
    game, second, query = remote_ports
    busy = set(busy)
    if not busy & {game, second, query}:
        return None
    local_game = game + MIRROR_OFFSET if game + MIRROR_OFFSET + 1 <= 65535 else game - MIRROR_OFFSET
    taken = busy | {local_game, local_game + 1}
    local_query = next((port for port in STEAM_LAN_QUERY_PORTS if port not in taken), None)
    if local_query is None:
        local_query = query + MIRROR_OFFSET if query + MIRROR_OFFSET <= 65535 else query - MIRROR_OFFSET
    return f"{local_game}={game},{local_game + 1}={second},{local_query}={query}"


def _int(value, low=0, high=100_000):
    return value if type(value) is int and low <= value <= high else None


def _member(item):
    quality = item.get("quality") if isinstance(item.get("quality"), dict) else {}
    path = item.get("path") if item.get("path") in ("direct", "relay") else None
    rating = quality.get("rating") if quality.get("rating") in ("good", "ok", "poor") else "unknown"
    warnings = tuple(str(code)[:32] for code in (quality.get("warnings") or [])[:8] if isinstance(code, str))
    device = item.get("deviceId")
    return NetworkMember(
        name=str(item.get("name") or "Player")[:40],
        state=item.get("state") if item.get("state") in ("connected", "searching", "reconnecting") else "searching",
        path=path, ping_ms=_int(quality.get("pingMs")), loss_percent=_int(quality.get("lossPct"), high=100),
        rating=rating, warnings=warnings, is_host=item.get("role") == "host",
        device_id=device[:64] if isinstance(device, str) and device else None,
        jitter_ms=_int(quality.get("jitterMs")))


# netd calls a link "unstable" when its last 12 pings (one minute) differ by 80 ms or more, so one slow
# ping, say while ARK loads a map, marks a steady 20 ms link for a minute. Connect shows it only once
# it has lasted longer than that window: then it's more than a single spike.
UNSTABLE_HOLD = 75


def steady_warnings(status, since, now):
    """``status`` with "unstable" kept only for members that have reported it for UNSTABLE_HOLD seconds.

    ``since`` maps a member (device id or name) to when its current "unstable" run began; returns the
    status and the updated map."""
    seen = {}

    def keep(member):
        if "unstable" not in member.warnings:
            return member
        key = member.device_id or member.name
        start = seen[key] = since.get(key, now)
        if now - start >= UNSTABLE_HOLD:
            return member
        warnings = tuple(code for code in member.warnings if code != "unstable")
        # netd marks a jittery link "ok" rather than "good"; undo that too while the spike is ignored.
        steady = (member.rating == "ok" and member.ping_ms is not None and member.ping_ms < 150
                  and (member.loss_percent or 0) < 5)
        return replace(member, warnings=warnings, rating="good" if steady else member.rating)

    worlds = tuple(replace(world, members=tuple(keep(member) for member in world.members))
                   for world in status.worlds)
    return replace(status, worlds=worlds, members=tuple(keep(member) for member in status.members)), seen


def summarize(raw):
    """NetworkStatus from NetworkSupervisor.status(). Unknown or malformed fields are dropped.

    Reads the per-world lists (supervisor "worlds", netd "sessions", member "worlds") and falls back
    to the single "worldId"/"session" fields of a one-world status.
    """
    raw = raw if isinstance(raw, dict) else {}
    sup = raw.get("supervisor") if isinstance(raw.get("supervisor"), dict) else {}
    state = sup.get("state")
    state = "off" if state in (None, "stopped") else state if state in STATES else "error"

    wanted = [item for item in sup.get("worlds") or [] if isinstance(item, dict)] if isinstance(
        sup.get("worlds"), list) else ([{"worldId": sup.get("worldId"), "role": sup.get("role"),
                                         "backendError": sup.get("backendError")}] if sup.get("worldId") else [])
    wanted = [item for item in wanted
              if isinstance(item.get("worldId"), str) and item.get("role") in ("host", "guest")][:4]
    newest = wanted[-1]["worldId"] if wanted else None

    sessions = {}
    listed = raw.get("sessions") if isinstance(raw.get("sessions"), list) else (
        [raw["session"]] if isinstance(raw.get("session"), dict) else [])
    for session in listed:
        if isinstance(session, dict):
            key = session.get("worldId") if isinstance(session.get("worldId"), str) else newest
            sessions[key] = session

    members, member_worlds, member_roles = [], [], []
    for item in (raw.get("members") or [])[:MAX_MEMBERS]:
        if not isinstance(item, dict):
            continue
        members.append(_member(item))
        worlds = item.get("worlds")
        member_worlds.append({w for w in worlds if isinstance(w, str)} if isinstance(worlds, list) else None)
        roles = item.get("roles")
        member_roles.append({w: r for w, r in roles.items() if isinstance(w, str) and r in ("host", "guest")}
                            if isinstance(roles, dict) else None)

    worlds = []
    for item in wanted:
        world = item["worldId"]
        session = sessions.get(world) or {}
        traffic = session.get("gameTraffic") if session.get("gameTraffic") in ("on", "waiting_for_host", "error") else None
        own = tuple(replace(member, is_host=_hosts(member, world, item["role"], where, roles))
                    for member, where, roles in zip(members, member_worlds, member_roles)
                    if where is None or world in where)
        host = next((member for member in own if member.is_host), None) if item["role"] == "guest" else None
        worlds.append(WorldNetwork(
            world=world, role=item["role"], members=own, game_traffic=traffic,
            active_game_sessions=_int(session.get("activeGameSessions")) or 0,
            problem=_world_problem(traffic, item.get("backendError"), item["role"]) if state == "running" else "",
            members_connected=sum(member.state == "connected" for member in own),
            host_name=host.name if host is not None else None,
            self_path=host.path if host is not None and host.state == "connected" else None,
            self_ping_ms=host.ping_ms if host is not None and host.state == "connected" else None,
            local_ports=_local_ports(session.get("localPorts")) if item["role"] == "guest" else (),
            backend_error=_code(item.get("backendError")) if state == "running" else None))

    return NetworkStatus(
        state=state, worlds=tuple(worlds), members=tuple(members),
        problem=_problem(state, sup, worlds), restarts=_int(sup.get("restarts")) or 0,
        transfers=_transfers(raw.get("transfers")),
        unauthorized="unauthorized" in {sup.get("backendError"), *(item.get("backendError") for item in wanted)})


def _code(value):
    """A backend error code as a short plain word (never free text from a reply), or None."""
    if isinstance(value, str) and value and len(value) <= 40 and value.replace("_", "").isalnum():
        return value
    return "backend" if value else None


def _local_ports(text):
    """netd's "local=remote,..." text as ((local, remote), ...); () when missing or malformed."""
    pairs = []
    for part in text.split(",")[:8] if isinstance(text, str) else ():
        local, _, remote = part.partition("=")
        if local.isdigit() and remote.isdigit() and 0 < int(local) < 65536 and 0 < int(remote) < 65536:
            pairs.append((int(local), int(remote)))
    return tuple(pairs)


def _transfers(items):
    transfers = []
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict):
            continue
        sha, world = item.get("sha256"), item.get("worldId")
        if not (isinstance(sha, str) and len(sha) == 64 and isinstance(world, str) and len(world) <= 64):
            continue
        size, done = item.get("size"), item.get("bytes")
        error = item.get("error")
        transfers.append({
            "transfer": sha.lower(), "world": world,
            "direction": item.get("direction") if item.get("direction") in ("send", "receive") else "receive",
            "state": item.get("state") if item.get("state") in TRANSFER_STATES else "running",
            "bytes": done if type(done) is int and done >= 0 else 0,
            "size": size if type(size) is int and size >= 0 else 0,
            "error": "Couldn’t move the world file. Connect tries again." if isinstance(error, str) and error else "",
        })
        if len(transfers) == MAX_TRANSFERS:
            break
    return tuple(transfers)


def _hosts(member, world, own_role, where, roles):
    """Whether ``member`` hosts ``world``, this PC's own world or a visited one.

    A per-world "roles" map decides when netd gives one. Otherwise the member's single role counts in a
    visited world it is in, and in this PC's own world only when the member is in no other world (a
    crew member who hosts elsewhere and visits here is a guest here).
    """
    if roles is not None and world in roles:
        return roles[world] == "host"
    if not member.is_host or (where is not None and world not in where):
        return False
    return own_role == "guest" or where is None or where == {world}


def _world_problem(traffic, backend, role=None):
    if traffic == "error":
        return PROBLEMS["port"]
    if backend == "unauthorized":
        return PROBLEMS["unauthorized"]
    if backend == "forbidden":
        return PROBLEMS["forbidden"]
    if backend == "not_announced":
        return ""   # sharever.app hasn't seen this PC's announce yet: netd announces again at once
    if backend in ("not_running", "world_not_running"):
        return PROBLEMS["not_running"]
    if backend in ("network", "server_error"):
        return PROBLEMS["offline"]
    if backend == "rate_limited":
        return PROBLEMS["rate_limited"]
    if backend:
        return PROBLEMS["backend"]
    return ""


def _problem(state, sup, worlds):
    if state == "off":
        return ""
    if state == "error":
        return PROBLEMS["start"]
    if state == "restarting":
        return PROBLEMS["restarting"]
    first = next((world.problem for world in worlds if world.problem), "")
    if first:
        return first
    if not worlds and sup.get("backendError"):
        return _world_problem(None, sup.get("backendError"))
    if sup.get("error"):
        return PROBLEMS["netd"]
    return ""


def default_factory(token, name=lambda: None):
    """Build the real supervisor: netd from the install folder, sharever.app as the backend."""

    def build(on_change):
        from sharever_network import HttpBackend, NetworkSupervisor

        from . import SITE_ORIGIN

        return NetworkSupervisor(HttpBackend(SITE_ORIGIN, token), name=name() or None, on_change=on_change,
                                 reserved_ports=RESERVED_PORTS)

    return build


def crew_source(token):
    """The crew's joinable worlds (network/joinable) through Sharever Network's backend, or None while the
    installed package has no such call. Blocking; HostingJobs runs it on its own thread."""
    try:
        from sharever_network import HttpBackend
    except ImportError:
        return None
    if not callable(getattr(HttpBackend, "joinable", None)):
        return None

    def read():
        from . import SITE_ORIGIN

        return HttpBackend(SITE_ORIGIN, token).joinable()

    return read


class HandoverTransport:
    """Host handover file transfer through Sharever Network (handover.py's Transport).

    Calls run on handover threads; the supervisor (and netd) start on first use.
    """

    METHODS = ("offer_file", "fetch_file")

    def __init__(self, link):
        self.link = link

    @classmethod
    def available(cls, supervisor_class):
        return all(callable(getattr(supervisor_class, name, None)) for name in cls.METHODS)

    def offer_file(self, world_id, path):
        return self.link._supervisor().offer_file(world_id, str(path))

    def fetch_file(self, world_id, from_device_id, sha256, size, dest_dir):
        """Content-addressed: any member offering this SHA-256 may serve it (``from_device_id`` None)."""
        remember = getattr(self.link, "remember_fetch", None)
        if callable(remember):
            remember(world_id, from_device_id or "*", sha256, size, dest_dir)
        return self.link._supervisor().fetch_file(world_id, from_device_id or "*", sha256, size, str(dest_dir))

    def open_world(self, world_id):
        """Join ``world_id``'s network only to copy files (crew hosting pulls the latest save). False
        when it can't now (Connect visits another world)."""
        return self.link.copy_world(world_id)

    def close_world(self, world_id):
        self.link.end_copy(world_id)

    def cancel_transfer(self, sha256):
        supervisor = self.link.supervisor
        if supervisor is not None and callable(getattr(supervisor, "cancel_transfer", None)):
            supervisor.cancel_transfer(sha256)

    def status(self):
        supervisor = self.link.supervisor
        return supervisor.status() if supervisor is not None else {}


class NetworkLink:
    def __init__(self, factory, publish=lambda status: None, firewall=None):
        """``firewall``: a network_firewall.FirewallRule (or None). Its state is checked once, without
        a prompt, the first time a session is wanted; only allow_firewall() asks Windows for the rule."""
        self.factory = factory
        self.publish = publish
        self.firewall = firewall
        self.firewall_state = "unknown"
        self.firewall_checked = False
        self.lock = threading.Lock()
        self.supervisor = None
        self.host_session = None    # (world, ports) while a local world is Live
        self.guest_session = None   # (world, ports, port_map) while visiting a friend's world
        self.copy_session = None    # world joined only to copy a crew save (no game ports)
        self.applied = {}           # world -> (role, ports, port_map) the supervisor was given
        self.status = OFF
        self.failed = False
        self.closed = False
        self.quiet = False          # closing, uninstalling or upgrading: failed copies are not news
        self.fetches = {}           # sha256 -> fetch_file arguments, to ask again after a failure
        self.copy_failures = {}     # (sha256, direction) -> failures seen while Connect ran normally
        self.copy_states = {}       # (sha256, direction) -> netd's last state, to count each failure once
        self.reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sharever-network-status")
        self.unstable_since = {}    # member -> when netd began calling its link unstable (reader thread)

    # Copies -----------------------------------------------------------------------------------
    def remember_fetch(self, world_id, from_device_id, sha256, size, dest_dir):
        self.fetches[str(sha256).lower()] = (world_id, from_device_id, sha256, size, str(dest_dir))

    def quiet_transfers(self):
        """Connect is closing, being removed or upgraded: copies that break now are cancelled quietly
        and start again the next time Connect runs."""
        self.quiet = True

    def _settle_transfers(self, transfers):
        """A copy that fails is retried once before anyone hears of it.

        netd reports "failed" for things that clear up by themselves (a file still locked by the game
        or antivirus, a folder that was moved or deleted meanwhile, a broken connection). The first
        failure of a copy is shown as "waiting" and the fetch is asked for again when Connect started
        it; only a second failure while Connect runs normally stays "failed". While Connect is closing,
        being removed or upgraded, a failed copy is "cancelled" with no error."""
        settled = []
        for item in transfers:
            key = (item["transfer"], item["direction"])
            state, before = item["state"], self.copy_states.get(key)
            self.copy_states[key] = state
            if state == "done":
                self.copy_failures.pop(key, None)
            if state != "failed":
                settled.append(item)
                continue
            if self.quiet or self.closed:
                settled.append({**item, "state": "cancelled", "error": ""})
                continue
            if before != "failed":  # a new failure, not the same one read again
                self.copy_failures[key] = self.copy_failures.get(key, 0) + 1
                if self.copy_failures[key] == 1:
                    self._fetch_again(item)
            if self.copy_failures.get(key, 0) < 2:
                settled.append({**item, "state": "waiting", "error": ""})
            else:
                settled.append(item)
        return tuple(settled)

    def _fetch_again(self, item):
        arguments = self.fetches.get(item["transfer"]) if item["direction"] == "receive" else None
        if arguments is None or self.supervisor is None:
            return  # a sender offers again on its own; netd keeps offering what it shares
        try:
            self.supervisor.fetch_file(*arguments)
        except Exception as error:  # noqa: BLE001 - the next status read shows what happened
            log.warning("A world copy could not be asked for again (%s)", type(error).__name__)

    # Sessions ---------------------------------------------------------------------------------
    def host(self, world, game, query):
        self.host_session = (world, (game, game + 1, query))
        self._apply()

    def stop_host(self):
        self.host_session = None
        self._apply()

    def join(self, world, remote_ports, port_map=None):
        self.guest_session = (world, tuple(remote_ports), port_map)
        self._apply()

    def leave(self):
        self.guest_session = None
        self._apply()

    @property
    def guest(self):
        return self.guest_session is not None

    @property
    def guest_world(self):
        return self.guest_session[0] if self.guest_session is not None else None

    def copy_world(self, world):
        """Join a world's network only for file copies. One at a time, and never next to a visit: a
        second guest session would need its own port map. Visiting that same world already gives the copy
        its way in."""
        if self.guest_session is not None and self.guest_session[0] == world:
            return True
        if self.guest_session is not None or self.copy_session not in (None, world):
            return False
        self.copy_session = world
        self._apply()
        return True

    def end_copy(self, world):
        if self.copy_session == world:
            self.copy_session = None
            self._apply()

    def _wanted(self):
        """world -> (role, ports, port_map). Hosting and visiting run side by side."""
        wanted = {}
        if self.copy_session is not None and self.guest_session is None:
            wanted[self.copy_session] = ("guest", (), None)
        if self.host_session is not None:
            world, ports = self.host_session
            wanted[world] = ("host", ports, None)
        if self.guest_session is not None:
            world, ports, port_map = self.guest_session
            wanted[world] = ("guest", ports, port_map)
        return wanted

    def _apply(self):
        wanted = {} if self.closed else self._wanted()
        if wanted == self.applied and not self.failed:
            return
        try:
            if not wanted:
                if self.supervisor is not None:
                    self.supervisor.stop(wait=False)  # no world left: netd stops
            else:
                self._check_firewall()
                supervisor = self._supervisor()
                for world in self.applied:
                    if world not in wanted:
                        supervisor.stop(world, wait=False)  # leave this world only
                for world, session in wanted.items():
                    if self.applied.get(world) != session or self.failed:
                        role, ports, port_map = session
                        # A guest passes no ports of its own: netd mirrors the host's ports (portMap moves them).
                        supervisor.start(world, role, ports=list(ports) if role == "host" else [], port_map=port_map)
                        self.applied[world] = session
            self.applied = dict(wanted)
            self.failed = False
        except Exception as error:  # netd or its package must never break hosting or joining
            log.warning("Sharever Network could not change its sessions (%s)", type(error).__name__)
            self.failed = bool(wanted)
            if not self.failed:
                self.applied = {}
            worlds = tuple(WorldNetwork(world=world, role=role, problem=PROBLEMS["start"])
                           for world, (role, _ports, _map) in wanted.items())
            self._publish(NetworkStatus(state="error", worlds=worlds, problem=PROBLEMS["start"]) if wanted else OFF)
            return
        if not wanted:
            self._publish(OFF)
        else:
            self.refresh()

    # Firewall ---------------------------------------------------------------------------------
    def _check_firewall(self):
        """Once per Connect run, without blocking and without a prompt: is the rule in place?"""
        if self.firewall is None or self.firewall_checked:
            return
        self.firewall_checked = True

        def check():
            try:
                state = self.firewall.state()
            except Exception as error:
                log.warning("Sharever Network firewall check failed (%s)", type(error).__name__)
                state = "unknown"
            with self.lock:
                if self.firewall_state not in ("asking", "ok"):
                    self.firewall_state = state if state in FIREWALL_STATES else "unknown"
            self.refresh()

        threading.Thread(target=check, name="sharever-network-firewall", daemon=True).start()

    def allow_firewall(self):
        """Ask Windows for the "Sharever Network" rule (one UAC prompt), on its own thread.

        Call it only after the UI has explained why. Returns False when there is nothing to ask
        (no firewall support, already asking, or the rule is already in place). A decline leaves
        ``firewall`` at "declined"; calling again asks again.
        """
        if self.firewall is None or self.closed:
            return False
        with self.lock:
            if self.firewall_state in ("asking", "ok"):
                return False
            self.firewall_state = "asking"
        self.firewall_checked = True
        self._republish()

        def ask():
            try:
                allowed = bool(self.firewall.allow())
            except Exception as error:
                log.warning("Sharever Network firewall rule could not be added (%s)", type(error).__name__)
                allowed = False
            with self.lock:
                self.firewall_state = "ok" if allowed else "declined"
            self._republish()
            self.refresh()

        threading.Thread(target=ask, name="sharever-network-firewall", daemon=True).start()
        return True

    def _republish(self):
        self._publish(self.status)

    def _supervisor(self):
        if self.supervisor is None:
            self.supervisor = self.factory(self.refresh)
        return self.supervisor

    # Status -----------------------------------------------------------------------------------
    def refresh(self):
        """Read the supervisor's status on the reader thread and publish it. Never blocks."""
        if self.closed or self.supervisor is None or self.failed:
            return
        supervisor = self.supervisor
        try:
            self.reader.submit(self._read, supervisor)
        except RuntimeError:  # shut down
            pass

    def _read(self, supervisor):
        try:
            status = summarize(supervisor.status())
        except Exception as error:
            log.warning("Sharever Network status could not be read (%s)", type(error).__name__)
            status = NetworkStatus(state="error", problem=PROBLEMS["netd"])
        applied = dict(self.applied)
        if not applied and status.state != "off":
            status = OFF  # stopped meanwhile; the old sessions are on their way out
        else:
            # A world that was just left may still show for a moment.
            status = replace(status, worlds=tuple(world for world in status.worlds if world.world in applied))
        if status.transfers:
            status = replace(status, transfers=self._settle_transfers(status.transfers))
        status, self.unstable_since = steady_warnings(status, self.unstable_since, time.monotonic())
        self._publish(status)

    def _publish(self, status):
        with self.lock:
            firewall = self.firewall_state
        if status.active and not status.problem and firewall == "declined":
            status = replace(status, problem=PROBLEMS["firewall"])
        status = replace(status, firewall=firewall)
        self.status = status
        try:
            self.publish(status)
        except Exception:
            log.exception("Sharever Network status could not be shown")

    def close(self):
        """Connect exits: leave every world and stop netd (waits a few seconds at most)."""
        self.quiet = True
        self.closed = True
        self.host_session = self.guest_session = None
        self.reader.shutdown(wait=False, cancel_futures=True)
        if self.supervisor is not None:
            try:
                self.supervisor.close()
            except Exception:
                log.exception("Sharever Network did not close cleanly")
        self.applied = {}
