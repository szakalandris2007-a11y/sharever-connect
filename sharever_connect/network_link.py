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
from dataclasses import dataclass, field, replace
from pathlib import Path

log = logging.getLogger("sharever_connect.network")

# Steam's LAN browser looks for servers on these query ports only.
STEAM_LAN_QUERY_PORTS = range(27015, 27021)
MIRROR_OFFSET = 10000
MAX_MEMBERS = 16
# ARK's default ports: netd (0.4+) keeps guest mirrors off them, so hosting and visiting never collide.
RESERVED_PORTS = (7777, 7778, 27015)
RELAY_RATE = 12 * 125_000         # bytes/s: netd paces file transfers through the relay at 12 Mbit/s
COPY_QUIET = ("forbidden", "not_running", "world_not_running")   # refusals of one world, not of the network
TRANSFER_STATES = ("offered", "waiting", "running", "verifying", "done", "failed", "cancelled")
MAX_TRANSFERS = 16

STATES = ("off", "starting", "running", "restarting", "error")

PROBLEMS = {
    "start": "Sharever Network couldn’t start. Friends on your home network can still join. Restart Connect to try "
             "again.",
    "restarting": "Sharever Network stopped. Reconnecting, usually within a few seconds…",
    "port": "Another program uses a port the game needs. Connect keeps trying. Closing other game servers may help.",
    "unauthorized": "Sign in to Sharever again to use Sharever Network.",
    "forbidden": ("Sharever doesn’t let this PC into this world. Ask its owner whether you’re still invited. "
                  "Connect keeps trying."),
    "not_running": ("Almost there: friends can join as soon as Sharever sees the world running."),
    "key_in_use": ("Another PC uses this PC’s network identity. If you copied Windows from another PC, close "
                   "Connect there."),
    "offline": "Can’t reach Sharever right now. Your friends stay connected and Connect keeps trying.",
    "rate_limited": "Sharever is busy. Connect tries again in a minute.",
    "backend": "Couldn’t update the list of friends who can connect. Connect keeps trying.",
    "netd": "Sharever Network isn’t answering. Connect keeps trying.",
    "firewall": "Windows Firewall may block direct connections. Friends can still join, with a slightly higher "
                "ping.",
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
    copy: bool = False            # joined only to copy a save (role "guest" in netd): never a visit
    # Packets carried for this world since it was joined, None when netd doesn't say. It grows all the time, so it
    # never makes two statuses differ (the pages would be told at every read).
    game_packets: int | None = field(default=None, compare=False)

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
        """The friend's world this PC visits: never a session joined only to copy a save (final9: a save
        offer showed on Home as "Visiting a friend's world", and Leave world did nothing)."""
        return next((item for item in self.worlds if item.role == "guest" and not item.copy), None)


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


def open_ark_port_map(remote_ports, own):
    """(port map, whether ARK can list the world) for an ARK that is already open.

    ARK's LAN search asks only the query ports 27015-27020, so the mirror has to answer on one of them. The open game
    itself may hold one (after a single-player or own hosted game): the mirror then takes the next free one."""
    busy = set(own) | ports_in_use()
    query = remote_ports[2]
    if query not in STEAM_LAN_QUERY_PORTS:
        busy.add(query)
    ports = guest_port_map(remote_ports, busy)
    local = query if ports is None else int(ports.rsplit(",", 1)[1].split("=")[0])
    return ports, local in STEAM_LAN_QUERY_PORTS


def ports_in_use():
    """UDP ports programs on this PC hold now, Sharever Network's own left out (it frees them as it moves on)."""
    import psutil

    names, used = {}, set()
    try:
        for item in psutil.net_connections("udp4"):
            if item.pid not in names:
                try:
                    names[item.pid] = psutil.Process(item.pid).name().casefold() if item.pid else ""
                except psutil.Error:
                    names[item.pid] = ""
            if item.laddr and not names[item.pid].startswith("sharever-netd"):
                used.add(item.laddr.port)
    except (psutil.Error, OSError):
        return set()
    return used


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
            game_packets=_int(session.get("gamePackets"), high=2**63),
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
    if backend == "key_in_use":
        return PROBLEMS["key_in_use"]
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


def default_factory(token, name=lambda: None, strict_hosts=lambda: False, transfer_root=None):
    """Build the real supervisor: netd from the install folder, sharever.app as the backend.
    ``strict_hosts``: True once sharever.app speaks contract 2.12 (mayHost on every peer)."""

    def build(on_change):
        from sharever_network import HttpBackend, NetworkSupervisor

        from . import SITE_ORIGIN
        from .http_reuse import KeepAlive

        opener = KeepAlive()   # it asks every few seconds while friends connect: not a new connection each time

        if transfer_root is not None:   # netd offers and saves files only inside Connect's handover folder
            Path(transfer_root).mkdir(parents=True, exist_ok=True)
        try:
            return NetworkSupervisor(HttpBackend(SITE_ORIGIN, token, opener=opener), name=name() or None,
                                     on_change=on_change, reserved_ports=RESERVED_PORTS, strict_hosts=strict_hosts,
                                     transfer_root=transfer_root)
        except TypeError:   # an older Sharever Network package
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

    from . import SITE_ORIGIN
    from .http_reuse import KeepAlive

    try:
        backend = HttpBackend(SITE_ORIGIN, token, opener=KeepAlive())
    except TypeError:   # an older Sharever Network package
        backend = HttpBackend(SITE_ORIGIN, token)

    def read():
        return backend.joinable()

    return read


LINGER = 5 * 60   # seconds a world joined only for a copy stays joined after it
HOLD_TURN = 60    # seconds each held save gets in Sharever Network when there are more of them than free slots
READY_WAIT = 45   # seconds Sharever Network gets to start and join a world before a copy gives up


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

    def offer_file(self, world_id, path, to=None):
        """Offer ``path`` to the world's PCs that may host it, or only to the device ids in ``to``."""
        if to:
            return self.link._supervisor().offer_file(world_id, str(path), to=list(to))
        return self.link._supervisor().offer_file(world_id, str(path))

    def wait_ready(self, world_id, timeout=READY_WAIT, cancelled=lambda: False, sleep=time.sleep,
                   now=time.monotonic):
        """Wait until Sharever Network runs and has joined ``world_id``'s network, after open_world.

        "ready", "cancelled" or "timeout". A copy asked for before that failed at once, and Connect said
        the other PC "isn't online" (0.4.8, laptop and PC: every 2 minutes, 5–20 ms after netd started)."""
        started = now()
        while True:
            if cancelled():
                return "cancelled"
            supervisor = self.link.supervisor
            ready = getattr(supervisor, "ready", None)
            try:
                if supervisor is not None and (not callable(ready) or ready(world_id)):
                    return "ready"
            except Exception:   # noqa: BLE001 - not ready yet
                pass
            if now() - started >= timeout:
                return "timeout"
            sleep(0.5)

    def probe(self, world_id, sha256, request=False):
        """The device id of a PC that sends ``sha256`` to this PC right now, or "" (nothing moves).
        ``request``: also ask the PCs that have it to send it here (Start pressed on this PC)."""
        supervisor = self.link.supervisor
        probe = getattr(supervisor, "probe", None)
        return str(probe(world_id, sha256, request) or "") if callable(probe) else ""

    def requests(self):
        """Requests from crew PCs for a save this PC doesn't send them yet: [{sha256, deviceId, worlds}]."""
        status = self.status() or {}
        return [item for item in status.get("requests") or [] if isinstance(item, dict)
                and isinstance(item.get("sha256"), str) and isinstance(item.get("deviceId"), str)]

    def members(self, world_id):
        """The world's other PCs Sharever Network knows now: [{deviceId, name, connected, mayHost}], with "yours"
        (True/False) on the ones sharever.app said it about."""
        status = self.status() or {}
        listed = {str(p.get("deviceId")): p for p in (self.peers_seen(world_id) or []) if isinstance(p, dict)}
        out = []
        for item in status.get("members") or []:
            if not isinstance(item, dict) or world_id not in (item.get("worlds") or []) or not item.get("deviceId"):
                continue
            device = str(item["deviceId"])
            seen = listed.get(device) or {}
            out.append({"deviceId": device, "name": str(item.get("name") or "")[:40],
                        "connected": item.get("state") == "connected", "mayHost": seen.get("mayHost"),
                        **({"yours": seen["yours"]} if isinstance(seen.get("yours"), bool) else {})})
        return out

    def fetch_file(self, world_id, from_device_id, sha256, size, dest_dir):
        """Content-addressed: any member offering this SHA-256 may serve it (``from_device_id`` None)."""
        remember = getattr(self.link, "remember_fetch", None)
        if callable(remember):
            remember(world_id, from_device_id or "*", sha256, size, dest_dir)
        return self.link._supervisor().fetch_file(world_id, from_device_id or "*", sha256, size, str(dest_dir))

    def open_world(self, world_id, held=False):
        """Join ``world_id``'s network only to copy files (crew hosting pulls the latest save). False
        when it can't now (Connect visits another world). ``held``: only so a request for a stopped world's
        save can reach this PC; such a session yields to everything else (K1, 0.4.9)."""
        return self.link.copy_world(world_id, held=held)

    def joined(self, world_id):
        """True while Sharever Network carries ``world_id`` for this PC now."""
        return world_id in self.link.applied

    def visiting(self):
        return self.link.guest_session is not None

    def close_world(self, world_id):
        """Leave the world's network after LINGER seconds, not at once: a copy tried again soon finds Sharever
        Network running and joined (0.4.8: netd stopped and started again every 2 minutes)."""
        later = getattr(self.link, "end_copy_later", None)
        if callable(later):
            later(world_id, LINGER)
        else:
            self.link.end_copy(world_id)

    def leave_world(self, world_id):
        """Leave the world's network now: the world is gone from the account, so nothing more can be copied there."""
        self.link.end_copy(world_id)

    def cancel_transfer(self, sha256):
        supervisor = self.link.supervisor
        if supervisor is not None and callable(getattr(supervisor, "cancel_transfer", None)):
            supervisor.cancel_transfer(sha256)

    def status(self):
        supervisor = self.link.supervisor
        if supervisor is None:
            return {}
        cached = getattr(supervisor, "status_cached", None)
        if callable(cached) and threading.current_thread() is threading.main_thread():
            return cached()   # 0.4.9: the UI thread never waits for netd (rows asked it many times a second)
        return supervisor.status()

    def peers_seen(self, world_id):
        """The world's other PCs sharever.app listed lately ({deviceId, mayHost}), or None when unknown."""
        supervisor = self.link.supervisor
        seen = getattr(supervisor, "peers_seen", None)
        try:
            return seen(world_id) if callable(seen) else None
        except Exception:   # noqa: BLE001
            return None


MAX_SESSIONS = 4   # Sharever Network's own limit (netd engine.go maxSessions): host, visit and copies together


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
        # Worlds joined only to copy crew saves (no game ports), in the order they were opened. Several at
        # once: a stopped world's save waiting for its crew used to hold the only copy session for hours,
        # and every other world's copy then "waited for a visit" that wasn't there (0.4.8: Test3 and test5).
        self.copy_sessions = []
        self.held = set()           # copy sessions only for a held save: they yield to all else, in turns
        self.turn = None            # the HOLD_TURN slot the held sessions were last chosen in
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
        self.lingering = {}         # world -> threading.Timer: copy sessions left joined for LINGER seconds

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
        """Leave the friend's world. Returns True when there was a visit to leave."""
        had = self.guest_session is not None
        self.guest_session = None
        self._apply()
        if self.status is not None and self.status.worlds:
            self._publish(self._mark_copies(self.status))   # the card goes at once, not at the next read
        return had

    @property
    def guest(self):
        return self.guest_session is not None

    @property
    def guest_world(self):
        return self.guest_session[0] if self.guest_session is not None else None

    def copy_world(self, world, held=False):
        """Join a world's network only for file copies, never next to a visit (a second guest session would
        need its own port map; visiting that same world already gives the copy its way in).

        ``held``: only so that a request for a stopped world's held save can reach this PC. Such sessions
        never take a slot from hosting, a visit or a real copy: they share what is left, in turns of
        HOLD_TURN seconds when there are more of them. Returns whether the world is joined (or joining) now."""
        if self.guest_session is not None and self.guest_session[0] == world:
            return True
        with self.lock:
            if world in self.copy_sessions:
                timer = self.lingering.pop(world, None)
                if timer is not None:
                    timer.cancel()   # used again: it stays
                if not held:
                    self.held.discard(world)   # a real copy now: it keeps its place
            elif self.guest_session is not None:
                return False   # a visit's port map stays alone with it
            else:
                taken = 1 if self.host_session is not None and self.host_session[0] != world else 0
                active = [w for w in self.copy_sessions if w not in self.held]
                if not held and taken + len(active) >= MAX_SESSIONS and self.lingering:
                    oldest = next((w for w in active if w in self.lingering), None)
                    if oldest is not None:   # a session only kept joined just in case makes room
                        self.lingering.pop(oldest).cancel()
                        self.copy_sessions.remove(oldest)
                        active.remove(oldest)
                if not held and taken + len(active) >= MAX_SESSIONS:
                    return False
                self.copy_sessions.append(world)
                if held:
                    self.held.add(world)
        self._apply()
        return world in self._wanted()

    def tick(self):
        """Give the next held saves their turn when there are more of them than free slots."""
        if self.closed or not self.held:
            return
        turn = int(time.monotonic() // HOLD_TURN)
        if turn != self.turn and len(self.held) > self._free_for_held():
            self._apply()

    def _free_for_held(self):
        taken = (self.host_session is not None) + sum(1 for w in self.copy_sessions if w not in self.held)
        return max(0, MAX_SESSIONS - taken)

    @property
    def copy_session(self):
        """The oldest world joined only for copies, or None (kept for callers that know one)."""
        return self.copy_sessions[0] if self.copy_sessions else None

    def visiting(self):
        """True while this PC visits a friend's world (copies of other worlds wait until it leaves)."""
        return self.guest_session is not None

    def restart(self):
        """Reset Connect state: Sharever Network stops and starts again with the sessions wanted now."""
        log.info("Sharever Network restarts (reset)")
        for timer in list(self.lingering.values()):
            timer.cancel()
        self.lingering.clear()
        if self.supervisor is not None:
            try:
                self.supervisor.stop(wait=True)
            except Exception:   # noqa: BLE001
                log.warning("Sharever Network didn't stop cleanly for the reset")
        self.applied = {}
        self.failed = False
        self._apply()

    def end_copy_later(self, world, delay):
        """Leave ``world``'s copy session after ``delay`` seconds unless it is used again meanwhile."""
        timer = self.lingering.pop(world, None)
        if timer is not None:
            timer.cancel()
        if world not in self.copy_sessions or self.closed:
            self.end_copy(world)
            return
        timer = threading.Timer(delay, lambda: self._linger_over(world, timer))
        timer.daemon = True
        self.lingering[world] = timer
        timer.start()

    def _linger_over(self, world, timer):
        with self.lock:
            if self.lingering.get(world) is not timer:
                return
            self.lingering.pop(world, None)
        self.end_copy(world)

    def end_copy(self, world):
        timer = self.lingering.pop(world, None)
        if timer is not None:
            timer.cancel()
        with self.lock:
            present = world in self.copy_sessions
            if present:
                self.copy_sessions.remove(world)
            self.held.discard(world)
        if present:
            self._apply()

    def _wanted(self):
        """world -> (role, ports, port_map). Hosting and visiting run side by side."""
        wanted = {}
        if self.guest_session is None:
            sessions = list(self.copy_sessions)
            for world in sessions:
                if world not in self.held:
                    wanted[world] = ("guest", (), None)
            held = [w for w in sessions if w in self.held]
            room = self._free_for_held()
            if held and room:
                turn = int(time.monotonic() // HOLD_TURN)
                self.turn = turn
                if len(held) > room:   # more held saves than slots: each gets its turn
                    start = (turn * room) % len(held)
                    held = (held[start:] + held[:start])[:room]
                for world in held:
                    wanted[world] = ("guest", (), None)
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
                        # Only a visit is play: a session that just copies a save says so.
                        visit = self.guest_session is not None and self.guest_session[0] == world
                        why = {"purpose": "play" if visit else "sync"} if role == "guest" else {}
                        supervisor.start(world, role, ports=list(ports) if role == "host" else [], port_map=port_map,
                                         **why)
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
            self._publish(self._mark_copies(NetworkStatus(state="error", worlds=worlds, problem=PROBLEMS["start"]))
                          if wanted else OFF)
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
        status = self._mark_copies(status)
        if status.transfers:
            status = replace(status, transfers=self._settle_transfers(status.transfers))
        status, self.unstable_since = steady_warnings(status, self.unstable_since, time.monotonic())
        self._publish(status)

    def _mark_copies(self, status):
        """A guest session is a visit only while this PC really visits that world (guest_session).

        A session that only copies saves and is refused is no problem of the player's: the world was just deleted or
        left (28 Dec, 0.5.9: "Ask its owner whether you’re still invited" three minutes after deleting one's own
        world). The copy itself says when it didn't go out. What concerns the whole network still counts."""
        visit = self.guest_session[0] if self.guest_session is not None else None
        worlds, silenced = [], set()
        for world in status.worlds:
            if world.role == "guest" and world.world != visit:
                refused = world.backend_error in COPY_QUIET and bool(world.problem)
                if refused:
                    silenced.add(world.problem)
                world = replace(world, copy=True, problem="" if refused else world.problem)
            worlds.append(world)
        problem = status.problem
        if problem in silenced:   # the network repeats its first world's problem
            problem = next((world.problem for world in worlds if world.problem), "")
        return replace(status, worlds=tuple(worlds), problem=problem)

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
