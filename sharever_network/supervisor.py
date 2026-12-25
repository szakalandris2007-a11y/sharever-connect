"""Runs sharever-netd for Sharever Connect and keeps a world's network session alive.

Typical use from Connect::

    net = NetworkSupervisor(backend=HttpBackend(SITE, device_token), name="the owner")
    net.start(world_id, "host", ports=[7777, 7778, 27015])      # world went Live
    net.start(world_id, "guest", ports=[], port_map=None)        # Join
    net.status()                                                 # for the UI
    net.stop()                                                   # Save and stop / leave
    net.close()                                                  # Connect exits

``start`` and ``status`` never block on the network. One background thread:
starts netd without a console window, restarts it with backoff if it dies,
and every cycle announces this PC to sharever.app, fetches the peers and
pushes them to netd. netd is killed with Connect (Windows job object), so a
crashed Connect never leaves it behind.
"""

from __future__ import annotations

import atexit
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Sequence

from .backend import OWNED_BY_YOU, Backend, BackendError
from .client import DEFAULT_API, NetdClient, NetdError, network_home, read_token

STATUS_FRESH = 0.5   # seconds the UI thread reuses netd's last /v1/status answer

log = logging.getLogger("sharever_network")

HOST_INTERVAL = 10.0       # a host must notice newly joining friends quickly
GUEST_INTERVAL_SEARCH = 10.0
GUEST_INTERVAL_STABLE = 30.0
RATE_LIMITED_INTERVAL = 60.0
ERROR_INTERVAL = 15.0
GUEST_WAIT_INTERVAL = 5.0  # a guest the site doesn't let in yet asks again soon: the host is usually seconds away
GUEST_WAIT_CODES = ("forbidden", "not_running", "world_not_running", "not_announced")
LOOK_GAP = 3.0                # look_now at most this often per world: 60 calls a minute are allowed
REANNOUNCE_INTERVAL = 1.0  # sharever.app missed this PC's announce: announce again almost at once
# Right after a world starts, sharever.app may not have its worlds/report yet and answers not_running: the host
# asks again every few seconds for a minute, so a friend who joins at once isn't kept waiting 15 s.
HOST_STARTING_INTERVAL = 3.0
HOST_STARTING_FOR = 60.0
# key_in_use (409): another device announced this PC's network key. netd gets a new key once; if that is
# refused too, the world is asked about slowly: 15 s, then 1 min, then every 5 min.
KEY_IN_USE_BACKOFF = (15.0, 60.0, 300.0)
READY_TIMEOUT = 15.0
HUNG_AFTER = 8             # unanswered identity calls in a row (~16 s) before netd counts as hung
REQUIRED_API = 3           # netd's "api" in /v1/status (targeted offers, probe, requests): an older one is replaced
MAX_BACKOFF = 30.0
STABLE_RESET = 300.0       # running this long resets the restart backoff
BASE_UDP_PORT = 51888
UDP_PORT_TRIES = 10
LOG_MAX_BYTES = 2 * 1024 * 1024


def default_exe() -> Path:
    """INSTALLDIR\\network\\sharever-netd.exe when frozen; <package>/bin/ in development."""
    override = os.environ.get("SHAREVER_NETD_EXE")
    if override:
        return Path(override)
    name = "sharever-netd.exe" if os.name == "nt" else "sharever-netd"
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "network" / name
    return Path(__file__).resolve().parent / "bin" / name


def _validate(world_id: str, role: str, ports: Sequence[int], port_map: str | None) -> list[int]:
    if role not in ("host", "guest"):
        raise ValueError("role must be 'host' or 'guest'")
    if not isinstance(world_id, str) or not world_id or len(world_id) > 64:
        raise ValueError("world_id is required")
    clean = []
    for p in ports or []:
        p = int(p)
        if not 1 <= p <= 65535:
            raise ValueError(f"bad port {p}")
        if p not in clean:
            clean.append(p)
    if role == "host" and not clean:
        raise ValueError("a host must share at least one port")
    if len(clean) > 8:
        raise ValueError("at most 8 ports")
    if port_map is not None and not isinstance(port_map, str):
        raise ValueError("port_map is a string like '17777=7777,27016=27015'")
    return clean if role == "host" else []


# ------------------------------------------------------------------ Windows job object

_job_handle = None


def _bind_to_job(proc: subprocess.Popen) -> None:
    """Kill netd when Connect's process ends, even on a crash (Windows only)."""
    global _job_handle
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("Read", "Write", "Other", "ReadT", "WriteT", "OtherT")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        if _job_handle is None:
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = EXTENDED()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                return
            _job_handle = job  # kept open for Connect's lifetime on purpose
        k32.AssignProcessToJobObject(_job_handle, wintypes.HANDLE(int(proc._handle)))
    except Exception:  # best effort: atexit still stops netd on a normal exit
        log.exception("could not bind netd to a job object")


# ------------------------------------------------------------------ supervisor

class NetworkSupervisor:
    def __init__(
        self,
        backend: Backend,
        name: str | None = None,
        exe: Path | str | None = None,
        command: Sequence[str] | None = None,   # tests: replaces [exe]
        home: Path | str | None = None,
        api: str = DEFAULT_API,
        relay: str | None = None,              # None = netd default; "" disables
        base_port: int = BASE_UDP_PORT,
        extra_args: Sequence[str] = (),
        reserved_ports: Sequence[int] = (),    # game ports this PC hosts on, e.g. (7777, 7778, 27015)
        on_change: Callable[[], None] | None = None,
        strict_hosts: Callable[[], bool] | None = None,   # sharever.app names mayHost on every peer (2.12)
        transfer_root: Path | str | None = None,  # the only folder netd offers files from or saves them into
    ):
        self.backend = backend
        self.strict_hosts = strict_hosts
        self.name = name
        self.command = list(command) if command else [str(exe or default_exe())]
        self.home = Path(home) if home else None
        self.api = api
        self.relay = relay
        self.base_port = base_port
        self.extra_args = list(extra_args)
        if transfer_root is not None:
            root = Path(transfer_root).resolve()
            try:
                root.mkdir(parents=True, exist_ok=True)   # netd refuses nothing for a missing root, but logs it
            except OSError as e:
                log.warning("couldn't create the transfer folder %s: %s", root, e)
            self.extra_args += ["--transfer-root", str(root)]
        self.reserved_ports = sorted({int(p) for p in reserved_ports if 0 < int(p) < 65536})
        self.on_change = on_change

        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._desired: dict[str, dict] = {}       # world id -> session wish, oldest first
        self._peers_seen: dict[str, tuple] = {}   # world id -> (monotonic time, [{deviceId, mayHost}]) last listed
        self._active: set[str] = set()            # worlds netd currently carries
        self._look: set[str] = set()              # worlds to look at again right after their cycle under way
        self._looked: dict[str, float] = {}       # world id -> when look_now last brought a cycle forward
        self._next: dict[str, float] = {}         # world id -> next cycle time
        self._backend_errors: dict[str, str] = {}
        self._tickets: dict[str, str] = {}        # world id -> latest relay ticket
        self._host_since: dict[str, float] = {}   # world id -> when this PC started hosting it (monotonic)
        self._key_renewed = False                 # netd got a new key after a key_in_use, this run
        self._key_refusals: dict[str, int] = {}   # world id -> key_in_use answers since the renewal
        self._gen = 0                             # bumped by every stop(); worker reports what it applied
        self._applied = 0
        self._applied_cv = threading.Condition(self._lock)
        self._closed = False
        self._thread: threading.Thread | None = None

        self._proc: subprocess.Popen | None = None
        self._log_file = None
        self._adopted = False
        self._client: NetdClient | None = None
        self._port_offset = 0
        self._restarts = 0
        self._failures = 0
        self._started_at = 0.0
        self._next_start = 0.0
        self._last_identity: dict | None = None
        self._last_status: dict | None = None
        self._stale_tried = False
        self._silent = 0                  # identity calls in a row that netd didn't answer
        self.recoveries: list[str] = []   # what the supervisor set right, newest last (Diagnostics)

        self.state = "stopped"     # stopped | starting | running | restarting | error
        self.error: str | None = None
        self.backend_error: str | None = None
        atexit.register(self.close)

    # ---------------------------------------------------------------- public API

    def start(self, world_id: str, role: str, ports: Sequence[int] = (), port_map: str | None = None,
              purpose: str | None = None) -> None:
        """Join (or update) one world's network. Other worlds keep running, so a PC can host
        its own world and visit a friend's at once (the visit then needs port_map).
        ``purpose``: a guest's "play" or "sync" (only to copy a save), told to sharever.app.
        Returns at once; progress shows in status()."""
        clean = _validate(world_id, role, ports, port_map)
        with self._lock:
            if self._closed:
                raise RuntimeError("supervisor is closed")
            if world_id not in self._desired and len(self._desired) >= 4:
                raise ValueError("at most 4 worlds at once")
            self._desired.pop(world_id, None)  # re-insert: most recent last
            self._desired[world_id] = {"worldId": world_id, "role": role, "ports": clean, "portMap": port_map,
                                       "purpose": purpose if role == "guest" else None}
            self._next[world_id] = 0.0
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="sharever-network", daemon=True)
                self._thread.start()
        self._wake.set()

    def look_now(self, world_id: str) -> bool:
        """sharever.app says somebody joined, left or moved in this world: ask who is there now instead of at
        the next round. At most every LOOK_GAP seconds, so two PCs can never keep each other busy."""
        now = time.monotonic()
        with self._lock:
            if world_id not in self._desired:
                return False
            at = max(now, self._looked.get(world_id, -LOOK_GAP) + LOOK_GAP)
            self._looked[world_id] = at
            self._next[world_id] = min(self._next.get(world_id, at), at)
            self._look.add(world_id)
        self._wake.set()
        return True

    def stop(self, world_id: str | None = None, wait: bool = True, timeout: float = 8.0) -> bool:
        """Leave one world, or all of them (netd stops when none is left).
        Returns True once that is done."""
        with self._lock:
            if world_id is None:
                self._desired.clear()
            else:
                self._desired.pop(world_id, None)
            self._gen += 1
            gen = self._gen
            running = self._thread is not None and self._thread.is_alive()
        self._wake.set()
        if not running:
            return True
        if not wait:
            return False
        with self._applied_cv:
            return self._applied_cv.wait_for(lambda: self._applied >= gen, timeout)

    def close(self) -> None:
        """Connect is exiting: leave every world, stop netd, end the thread."""
        self.stop(None, wait=True, timeout=5.0)
        with self._lock:
            self._closed = True
        self._wake.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=5.0)
        self._kill_process()

    # ---------------------------------------------------------------- files (host handover)

    def _require_client(self) -> NetdClient:
        with self._lock:
            client = self._client
        if client is None or self.state not in ("running", "starting"):
            raise NetdError("Sharever Network is not running; start() the world first")
        return client

    def ready(self, world_id: str) -> bool:
        """True once netd runs and has joined ``world_id``'s network: only then can a file be offered or
        fetched (0.4.8: copies asked for right after start() failed at once, read as "not online")."""
        with self._lock:
            client = self._client
            wanted = world_id in self._desired
        if client is None or self.state != "running" or not wanted:
            return False
        try:
            raw = client.status()
        except Exception:  # noqa: BLE001 - not ready yet
            return False
        sessions = raw.get("sessions") if isinstance(raw, dict) else None
        return any(isinstance(item, dict) and item.get("worldId") == world_id for item in sessions or [])

    def probe(self, world_id: str, sha256: str, request: bool = False) -> str:
        """Device id of a member that offers ``sha256`` to this PC right now, or ""."""
        with self._lock:
            if world_id not in self._desired:
                raise ValueError("start() this world first")
        return self._require_client().probe(world_id, str(sha256).lower(), request)

    def offer_file(self, world_id: str, path: str | os.PathLike, to: Sequence[str] | None = None) -> dict:
        """Source of a handover: make a snapshot file available to this world's members.
        Returns {"sha256", "size"}; the sha256 is what goes into snapshots/report and
        what the target passes to fetch_file. Blocks while the file is hashed."""
        with self._lock:
            if world_id not in self._desired:
                raise ValueError("start() this world first")
        return self._require_client().offer_file(world_id, str(Path(path).resolve()), list(to) if to else None)

    def fetch_file(self, world_id: str, from_device_id: str | None, sha256: str, size: int,
                   dest_dir: str | os.PathLike) -> Path:
        """Target of a handover: download a member's offered file into dest_dir.
        Returns the final path (dest_dir/<sha256>); it exists only after the checksum passed.
        from_device_id None or "*": any member of the world that offers this sha256.
        Progress: status()["transfers"]; resumes by itself after connection breaks."""
        with self._lock:
            if world_id not in self._desired:
                raise ValueError("start() this world first")
        sha = str(sha256).lower()
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ValueError("sha256 must be 64 hex characters")
        dest = Path(dest_dir).resolve() / sha
        self._require_client().fetch_file(world_id, from_device_id or "*", sha, int(size), str(dest))
        return dest

    def cancel_transfer(self, sha256: str) -> None:
        self._require_client().cancel_transfer(str(sha256).lower())

    def joinable_worlds(self) -> list[dict]:
        """Crew worlds this device may join (from sharever.app). Blocking network call:
        run it off the UI thread. Raises BackendError."""
        fn = getattr(self.backend, "joinable", None)
        if fn is None:
            raise BackendError("not_supported")
        out = []
        for w in fn() or []:
            if isinstance(w, dict) and isinstance(w.get("worldId"), str):
                out.append({
                    "worldId": w["worldId"],
                    "name": str(w.get("name") or "")[:80],
                    "hostDeviceId": w.get("hostDeviceId"),
                    "hostName": str(w.get("hostName") or "")[:40],
                    "running": bool(w.get("running")),
                    "ports": [int(p) for p in (w.get("ports") or []) if isinstance(p, int) and 1 <= p <= 65535][:8],
                })
        return out

    def peers_seen(self, world_id: str, within: float = 180.0) -> list[dict] | None:
        """The world's other PCs as sharever.app last listed them (announced, so online), or None when not
        listed within ``within`` seconds. Each: {deviceId, mayHost (True/False/None)}, and "yours" (True/False: it
        belongs to this PC's account) once sharever.app says so."""
        with self._lock:
            seen = self._peers_seen.get(world_id)
        if seen is None or time.monotonic() - seen[0] > within:
            return None
        return [dict(p) for p in seen[1]]

    def status(self, cached: bool = False) -> dict:
        """/v1/status of netd plus a "supervisor" block. Safe to call from the UI thread."""
        with self._lock:
            client = self._client
            worlds = [{"worldId": w, "role": d["role"], "backendError": self._backend_errors.get(w)}
                      for w, d in self._desired.items()]
            last = worlds[-1] if worlds else None
            sup = {
                "state": self.state,
                "worldId": last["worldId"] if last else None,   # most recent world
                "role": last["role"] if last else None,
                "worlds": worlds,
                "error": self.error,
                "backendError": self.backend_error,
                "restarts": self._restarts,
                "pid": self._proc.pid if self._proc else None,
            }
        st = None
        if client and self.state in ("running", "starting"):
            if cached:
                # The UI thread never waits for netd (0.4.9: during a download each row asked netd itself,
                # many times a second, and the app stuttered until it finished). It gets the last answer,
                # at most STATUS_FRESH old; a fresh one is read on a thread of its own.
                st = self._status_now(client)
            else:
                try:
                    st = client.status()
                    with self._lock:
                        self._last_status, self._status_at = st, time.monotonic()
                except NetdError:
                    st = None
        if st is None:
            st = {"members": [], "session": None, "sessions": []}
        st = dict(st)
        st["supervisor"] = sup
        return st

    def status_cached(self) -> dict:
        """status() that never waits for netd: for the UI thread."""
        return self.status(cached=True)

    def _status_now(self, client) -> dict | None:
        with self._lock:
            last, at, reading = self._last_status, getattr(self, "_status_at", 0.0), getattr(self, "_reading", False)
            stale = time.monotonic() - at >= STATUS_FRESH
            if stale and not reading:
                self._reading = True
        if stale and not reading:
            def read() -> None:
                try:
                    fresh = client.status()
                    with self._lock:
                        self._last_status, self._status_at = fresh, time.monotonic()
                except NetdError:
                    pass
                finally:
                    with self._lock:
                        self._reading = False
            threading.Thread(target=read, name="netd-status", daemon=True).start()
        return last

    # ---------------------------------------------------------------- worker

    def _set(self, state: str | None = None, error: str | None = "", backend_error: str | None = "") -> None:
        changed = False
        with self._lock:
            if state is not None and state != self.state:
                self.state, changed = state, True
            if error != "" and error != self.error:
                self.error, changed = error, True
            if backend_error != "" and backend_error != self.backend_error:
                self.backend_error, changed = backend_error, True
        if changed and self.on_change:
            try:
                self.on_change()
            except Exception:
                log.exception("on_change callback failed")

    def _mark_applied(self, gen: int) -> None:
        with self._applied_cv:
            if gen > self._applied:
                self._applied = gen
            self._applied_cv.notify_all()

    def _run(self) -> None:
        while True:
            with self._lock:
                desired = {w: dict(d) for w, d in self._desired.items()}
                closed, gen = self._closed, self._gen
            if not desired:
                self._leave_and_shutdown()
                self._mark_applied(gen)
                if closed:
                    return
                self._wake.wait()
                self._wake.clear()
                continue

            for w in list(self._active):
                if w not in desired:
                    self._leave_world(w)
            self._mark_applied(gen)

            if not self._process_alive():
                if not self._ensure_process():
                    self._sleep(1.0)
                    continue
                with self._lock:
                    for w in desired:
                        self._next[w] = 0.0

            for w, d in desired.items():
                if time.monotonic() >= self._next.get(w, 0.0):
                    with self._lock:
                        self._look.discard(w)
                    delay = self._cycle(d)
                    with self._lock:
                        if w in self._desired:
                            self._next[w] = time.monotonic() + delay
                            if w in self._look:   # somebody came while this cycle ran: it may have missed them
                                self._next[w] = min(self._next[w], max(time.monotonic(), self._looked.get(w, 0.0)))
            with self._lock:
                soonest = min((self._next.get(w, 0.0) for w in self._desired), default=time.monotonic() + 1.0)
            self._sleep(min(1.0, max(0.05, soonest - time.monotonic())))

    def _sleep(self, seconds: float) -> None:
        if self._wake.wait(seconds):
            self._wake.clear()

    def _cycle(self, d: dict) -> float:
        """One announce -> peers -> push round. Returns seconds until the next one."""
        client = self._client
        assert client is not None
        try:
            ident = client.identity()
        except NetdError as e:
            self._set(error=f"netd: {e}")
            self._silent += 1
            if self._silent >= HUNG_AFTER:
                self._replace_hung()
            return 2.0
        self._silent = 0
        self._last_identity = ident
        world, role = d["worldId"], d["role"]
        if role == "host":
            self._host_since.setdefault(world, time.monotonic())
        said = {"purpose": d["purpose"]} if d.get("purpose") else {}
        try:
            answer = self.backend.announce(world, role, ident["publicKey"], ident.get("endpoints") or [], d["ports"],
                                           **said)
            ticket = answer.get("relayTicket") if isinstance(answer, dict) else None
            if isinstance(ticket, str) and ticket.startswith("SHT1.") and len(ticket) <= 400:
                with self._lock:
                    self._tickets[world] = ticket
            try:
                peers = self.backend.peers(world)
            except BackendError as e:
                if e.code != "not_announced":
                    raise
                # sharever.app doesn't have this PC's announce (yet): announce again and ask once more.
                self.backend.announce(world, role, ident["publicKey"], ident.get("endpoints") or [], d["ports"], **said)
                peers = self.backend.peers(world)
        except BackendError as e:
            self._note_backend(world, role, e)
            self._backend_failed(world, e.code)
            if e.code == "rate_limited":
                return RATE_LIMITED_INTERVAL
            if e.code == "unauthorized":
                # This PC was unlinked (or its credential is gone): nobody keeps a way in through it.
                if self._push(client, d, []):
                    self._active.add(world)
                return ERROR_INTERVAL
            # Keep netd's current peers: an outage of sharever.app must not cut a running game.
            if world not in self._active and self._push(client, d, []):
                self._active.add(world)
            if e.code == "not_announced":
                return REANNOUNCE_INTERVAL
            if e.code == "key_in_use":
                return self._key_in_use(world)
            if (role == "host" and e.code in ("not_running", "world_not_running")
                    and time.monotonic() - self._host_since.get(world, 0.0) < HOST_STARTING_FOR):
                return HOST_STARTING_INTERVAL
            if role == "guest" and e.code in GUEST_WAIT_CODES:
                return GUEST_WAIT_INTERVAL
            return ERROR_INTERVAL
        except Exception as e:  # a custom backend raised something unexpected
            log.exception("network backend failed")
            self._backend_failed(world, f"backend: {e.__class__.__name__}")
            return ERROR_INTERVAL
        self._backend_failed(world, None)
        self._key_refusals.pop(world, None)
        with self._lock:
            getattr(self, "_noted", {}).pop(world, None)
        if not self._push(client, d, peers):
            return 2.0
        self._active.add(world)
        if role == "host":
            return HOST_INTERVAL
        st = self._last_status or {}
        connected = any(m.get("state") == "connected" and world in (m.get("worlds") or [world])
                        for m in st.get("members") or [])
        return GUEST_INTERVAL_STABLE if connected else GUEST_INTERVAL_SEARCH

    def _key_in_use(self, world: str) -> float:
        """sharever.app says another device announced this PC's network key (a Windows image copied to a second
        PC, or an old install still running next to a restored one). The first time, netd gets a new key:
        it is stopped before identity.json is set aside, so the old key isn't in use here any more, and the
        run loop starts it again with a fresh one. Refused again, the world is asked about slowly and the
        status says why (network_link: PROBLEMS["key_in_use"])."""
        if not self._key_renewed:
            self._key_renewed = True
            self._renew_identity()
            return 0.0
        refusals = self._key_refusals[world] = self._key_refusals.get(world, 0) + 1
        return KEY_IN_USE_BACKOFF[min(refusals, len(KEY_IN_USE_BACKOFF)) - 1]

    def _renew_identity(self) -> None:
        log.warning("sharever.app says another PC uses this PC's network key; giving netd a new one")
        if self._adopted:
            self._adopted, self._client = False, None
            self._stop_stale()
        else:
            self._kill_process()
        home = self.home or network_home()
        current = home / "identity.json"
        try:
            if current.exists():
                os.replace(current, home / "identity.json.replaced")   # kept DPAPI-protected, never read again
        except OSError:
            log.warning("Couldn't set the old network key aside")
        with self._lock:
            self._active.clear()
            for key in self._next:
                self._next[key] = 0.0
        self._next_start = 0.0
        self.recoveries = (self.recoveries + ["Another PC used this PC's network key, so it got a new one "
                                              "(code N05)"])[-5:]

    def _note_backend(self, world: str, role: str, error: BackendError) -> None:
        """One line in netd.log when sharever.app starts refusing a world: which call, which answer.
        No world ids, names or addresses, so the log can go into a problem report."""
        key = (error.code, error.path, error.status)
        with self._lock:
            noted = getattr(self, "_noted", None)
            if noted is None:
                noted = self._noted = {}
            if noted.get(world) == key:
                return
            noted[world] = key
            handle = self._log_file
        if handle is None:
            return
        line = (f"[{time.strftime('%H:%M:%S')}] sharever.app answered {error.code}"
                f"{f' (HTTP {error.status})' if error.status else ''} to {error.path or 'a call'} as {role}\n")
        try:
            handle.write(line.encode("utf-8"))
            handle.flush()
        except (OSError, ValueError):
            pass

    def _backend_failed(self, world: str, code: str | None) -> None:
        with self._lock:
            if code:
                self._backend_errors[world] = code
            else:
                self._backend_errors.pop(world, None)
            first = next((c for w, c in self._backend_errors.items() if w in self._desired), None)
        self._set(backend_error=first)

    def _push(self, client: NetdClient, d: dict, peers: list[dict]) -> bool:
        session = {"worldId": d["worldId"], "role": d["role"], "peers": [_peer(p) for p in peers][:16]}
        if d["role"] == "host":
            session["ports"] = d["ports"]
        if d.get("portMap"):
            session["portMap"] = d["portMap"]
        with self._lock:
            ticket = self._tickets.get(d["worldId"])
        if ticket:
            session["relayTicket"] = ticket
        try:
            strict = bool(self.strict_hosts()) if self.strict_hosts is not None else False
        except Exception:  # never break the session over it: the old rule stays
            strict = False
        if strict:
            # Contract 2.12: every peer carries mayHost, so netd refuses saves to a peer without it.
            session["strictHosts"] = True
        with self._lock:
            self._peers_seen[d["worldId"]] = (time.monotonic(), [
                {"deviceId": str(p.get("deviceId", ""))[:64], "mayHost": p.get("mayHost"),
                 **({"yours": p[OWNED_BY_YOU]} if isinstance(p.get(OWNED_BY_YOU), bool) else {}),
                 **({"purpose": p["purpose"]} if p.get("purpose") in ("play", "sync") else {})}
                for p in peers if isinstance(p, dict)][:16])
        try:
            st = client.put_session(session)
        except NetdError as e:
            self._set(error=f"netd: {e}")
            return False
        with self._lock:
            self._last_status, self._status_at = st, time.monotonic()
        errors = [s.get("error") for s in (st or {}).get("sessions") or [] if s.get("error")]
        self._set(state="running", error="; ".join(errors) or None)
        return True

    def _leave_world(self, world: str) -> None:
        if self._client:
            try:
                self._client.delete_session(world)
            except NetdError:
                pass
        try:
            self.backend.leave(world)
        except Exception:
            pass  # the row expires after 2 minutes anyway
        self._active.discard(world)
        self._host_since.pop(world, None)
        self._key_refusals.pop(world, None)
        with self._lock:
            self._backend_errors.pop(world, None)
            self._next.pop(world, None)
            self._tickets.pop(world, None)

    def _leave_and_shutdown(self) -> None:
        for w in list(self._active):
            self._leave_world(w)
        self._kill_process()
        with self._lock:
            self._client = None
            self._last_status = None
            self._adopted = False
        self._set(state="stopped", error=None, backend_error=None)

    # ---------------------------------------------------------------- process

    def _process_alive(self) -> bool:
        if self._adopted:
            try:
                self._client.status()  # type: ignore[union-attr]
                return True
            except (NetdError, AttributeError):
                self._adopted = False
                self._client = None
                return False
        p = self._proc
        if p is None:
            return False
        if p.poll() is None:
            if self._failures and time.monotonic() - self._started_at > STABLE_RESET:
                self._failures = 0
            return True
        log.warning("sharever-netd exited with code %s", p.returncode)
        self._proc = None
        self._client = None
        self._active.clear()  # netd lost its sessions; they are pushed again
        self._restarts += 1
        self._failures += 1
        self._next_start = time.monotonic() + min(MAX_BACKOFF, 2 ** (self._failures - 1))
        self._set(state="restarting", error=f"netd stopped (exit {p.returncode}); restarting")
        return False

    def _ensure_process(self) -> bool:
        if time.monotonic() < self._next_start:
            return False
        home = self.home or network_home()
        home.mkdir(parents=True, exist_ok=True)
        self._set(state="starting" if self._restarts == 0 else "restarting")
        port = self.base_port + self._port_offset
        args = self.command + ["serve", "--port", str(port), "--api", self.api] + self.extra_args
        if self.reserved_ports:
            args += ["--reserve-ports", ",".join(map(str, self.reserved_ports))]
        if self.name:
            args += ["--name", self.name]
        if self.relay is not None:
            args += ["--relay", self.relay]
        env = dict(os.environ)
        if self.home:
            env["SHAREVER_NETWORK_HOME"] = str(self.home)
        log_path = home / "netd.log"
        try:
            if log_path.exists() and log_path.stat().st_size > LOG_MAX_BYTES:
                log_path.replace(home / "netd.log.1")
            if self._log_file:
                self._log_file.close()
            self._log_file = open(log_path, "ab")
            log_start = self._log_file.tell()
            flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=self._log_file,
                                    stderr=subprocess.STDOUT, env=env, creationflags=flags,
                                    preexec_fn=_die_with_parent if sys.platform.startswith("linux") else None)
        except OSError as e:
            self._fail(f"cannot start sharever-netd ({Path(args[0]).name}): {e} (code N01)")
            return False
        _bind_to_job(proc)
        self._proc, self._started_at = proc, time.monotonic()

        deadline = time.monotonic() + READY_TIMEOUT
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                tail = _tail(log_path, log_start)
                self._proc = None
                if "UDP port" in tail and self._port_offset < UDP_PORT_TRIES - 1:
                    self._port_offset += 1  # another program holds the tunnel port
                    return False
                if "local API" in tail and self._try_adopt(home):
                    return True
                if "local API" in tail and not self._stale_tried and self._stop_stale():
                    self._stale_tried = True   # once per start: the port is free now, start the current one
                    return False
                last = tail.strip().splitlines()[-1] if tail.strip() else "no output"
                self._fail(f"sharever-netd stopped at start (exit code {proc.returncode}): {last[:200]} (code N01)")
                return False
            token = read_token(home)
            if token:
                client = NetdClient(self.api, token)
                try:
                    level = int((client.status() or {}).get("api") or 0)
                    if level < REQUIRED_API or proc.poll() is not None:
                        # The answer came from an older netd that still holds the API port, not from the one
                        # just started (that one exits with "local API … in use"): wait for it to say so.
                        time.sleep(0.1)
                        continue
                    with self._lock:
                        self._client = client
                    self._stale_tried = False
                    self._set(state="starting", error=None)
                    return True
                except NetdError:
                    pass
            time.sleep(0.1)
        self._kill_process()
        self._fail(f"sharever-netd did not become ready in {READY_TIMEOUT:.0f} s (code N05)")
        return False

    def _try_adopt(self, home: Path) -> bool:
        """A netd from an earlier Connect run still owns the API: use it if our token works."""
        token = read_token(home)
        if not token:
            return False
        client = NetdClient(self.api, token)
        try:
            client.identity()
            level = int((client.status() or {}).get("api") or 0)
        except (NetdError, TypeError, ValueError):
            return False
        if level < REQUIRED_API:
            # An older netd (e.g. left running across an update) lacks what this Connect asks of it: copies
            # would fail with errors that read like "the other PC isn't online". Replace it.
            log.warning("an older sharever-netd is running (api %s, need %s); replacing it", level, REQUIRED_API)
            return False
        log.info("using the sharever-netd that is already running (api %s)", level)
        with self._lock:
            self._client, self._adopted = client, True
        self._set(state="starting", error=None)
        return True

    def _replace_hung(self) -> None:
        """netd runs but stopped answering its API: stop it, and the run loop starts a fresh one."""
        log.warning("sharever-netd stopped answering; restarting it")
        self._silent = 0
        if self._adopted:
            self._adopted, self._client = False, None
            self._stop_stale()
        else:
            self._kill_process()
        with self._lock:
            self._active.clear()
        self.recoveries = (self.recoveries + ["Sharever Network stopped answering and was restarted (code N04)"])[-5:]

    def _stop_stale(self) -> bool:
        keep = self._proc.pid if self._proc else None
        try:
            stopped = stop_stale_netd(self.api, Path(self.command[0]).name if self.command else "sharever-netd.exe",
                                      keep)
        except Exception:   # noqa: BLE001
            log.exception("couldn't look for a stale sharever-netd")
            return False
        if stopped:
            self._next_start = 0.0
            self.recoveries = (self.recoveries + [f"Replaced an older Sharever Network that was still running "
                                                  f"(code N02)"])[-5:]
        return bool(stopped)

    def _fail(self, message: str) -> None:
        log.warning(message)
        self._failures += 1
        self._next_start = time.monotonic() + min(MAX_BACKOFF, 2 ** (self._failures - 1))
        self._set(state="error", error=message)

    def _kill_process(self) -> None:
        p = self._proc
        self._proc = None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(3)
        if self._log_file:
            self._log_file.close()
            self._log_file = None


def _die_with_parent() -> None:
    """Linux development: the same guarantee as the Windows job object."""
    try:
        import ctypes
        import signal
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


def _peer(p: dict) -> dict:
    out = {
        "deviceId": str(p.get("deviceId", ""))[:64],
        "displayName": str(p.get("displayName") or "Player")[:40],
        "role": p.get("role", ""),
        "publicKey": p.get("publicKey", ""),
        "endpoints": [str(e) for e in (p.get("endpoints") or [])][:8],
    }
    ports = [int(x) for x in (p.get("ports") or []) if isinstance(x, int) and 1 <= x <= 65535][:8]
    if ports:
        out["ports"] = ports
    if isinstance(p.get("mayHost"), bool):   # who may host the world: netd serves saves only to them
        out["mayHost"] = p["mayHost"]
    return out


def _listener_pid(port: int) -> int | None:
    """The process that listens on 127.0.0.1:``port`` (TCP), or None. Windows only."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    iphlp = ctypes.WinDLL("iphlpapi")
    size = wintypes.DWORD(0)
    iphlp.GetExtendedTcpTable(None, ctypes.byref(size), False, 2, 3, 0)   # AF_INET, TCP_TABLE_OWNER_PID_LISTENER
    buf = ctypes.create_string_buffer(size.value + 4096)
    size = wintypes.DWORD(len(buf))
    if iphlp.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 3, 0) != 0:
        return None
    count = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0]
    rows = ctypes.cast(ctypes.addressof(buf) + 4, ctypes.POINTER(wintypes.DWORD * 6))
    for i in range(count):
        state, _addr, local_port, _raddr, _rport, pid = rows[i]
        if ((local_port & 0xFF) << 8 | (local_port >> 8) & 0xFF) == port:
            return int(pid)
    return None


def _image_name(pid: int) -> str:
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        name = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(name))
        if not k32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
            return ""
        return Path(name.value).name
    finally:
        k32.CloseHandle(handle)


def stop_stale_netd(api: str, exe_name: str, keep: int | None = None) -> int:
    """Stop the sharever-netd that holds this PC's local API (``api``, host:port) while Connect doesn't
    drive it: left from an older version or an earlier run, e.g. across an update. Only that one process,
    and only when its program is ``exe_name``. netd keeps no data of its own: game traffic and copies resume
    once the current one runs. Returns how many were stopped (0 or 1). Windows only."""
    if os.name != "nt":
        return 0
    import ctypes
    try:
        pid = _listener_pid(int(api.rsplit(":", 1)[1]))
    except (ValueError, IndexError, OSError):
        return 0
    if not pid or pid in (keep, os.getpid()) or _image_name(pid).lower() != exe_name.lower():
        return 0
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.OpenProcess(0x0001 | 0x00100000, False, pid)   # PROCESS_TERMINATE | SYNCHRONIZE
    if not handle:
        return 0   # another Windows user's: not ours to stop
    try:
        if not k32.TerminateProcess(handle, 1):
            return 0
        k32.WaitForSingleObject(handle, 3000)
    finally:
        k32.CloseHandle(handle)
    log.warning("stopped a stale sharever-netd (pid %s) that held the local API", pid)
    return 1


def _tail(path: Path, start: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(start)
            return f.read()[-4000:].decode("utf-8", "replace")
    except OSError:
        return ""
