"""Runs sharever-netd for Sharever Connect and keeps a world's network session alive.

Typical use from Connect::

    net = NetworkSupervisor(backend=HttpBackend(SITE, device_token), name="Zoë")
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

from .backend import Backend, BackendError
from .client import DEFAULT_API, NetdClient, NetdError, network_home, read_token

log = logging.getLogger("sharever_network")

HOST_INTERVAL = 10.0       # a host must notice newly joining friends quickly
GUEST_INTERVAL_SEARCH = 10.0
GUEST_INTERVAL_STABLE = 30.0
RATE_LIMITED_INTERVAL = 60.0
ERROR_INTERVAL = 15.0
GUEST_WAIT_INTERVAL = 5.0  # a guest the site doesn't let in yet asks again soon: the host is usually seconds away
GUEST_WAIT_CODES = ("forbidden", "not_running", "world_not_running", "not_announced")
REANNOUNCE_INTERVAL = 1.0  # sharever.app missed this PC's announce: announce again almost at once
READY_TIMEOUT = 15.0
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
    ):
        self.backend = backend
        self.name = name
        self.command = list(command) if command else [str(exe or default_exe())]
        self.home = Path(home) if home else None
        self.api = api
        self.relay = relay
        self.base_port = base_port
        self.extra_args = list(extra_args)
        self.reserved_ports = sorted({int(p) for p in reserved_ports if 0 < int(p) < 65536})
        self.on_change = on_change

        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._desired: dict[str, dict] = {}       # world id -> session wish, oldest first
        self._active: set[str] = set()            # worlds netd currently carries
        self._next: dict[str, float] = {}         # world id -> next cycle time
        self._backend_errors: dict[str, str] = {}
        self._tickets: dict[str, str] = {}        # world id -> latest relay ticket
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

        self.state = "stopped"     # stopped | starting | running | restarting | error
        self.error: str | None = None
        self.backend_error: str | None = None
        atexit.register(self.close)

    # ---------------------------------------------------------------- public API

    def start(self, world_id: str, role: str, ports: Sequence[int] = (), port_map: str | None = None) -> None:
        """Join (or update) one world's network. Other worlds keep running, so a PC can host
        its own world and visit a friend's at once (the visit then needs port_map).
        Returns at once; progress shows in status()."""
        clean = _validate(world_id, role, ports, port_map)
        with self._lock:
            if self._closed:
                raise RuntimeError("supervisor is closed")
            if world_id not in self._desired and len(self._desired) >= 4:
                raise ValueError("at most 4 worlds at once")
            self._desired.pop(world_id, None)  # re-insert: most recent last
            self._desired[world_id] = {"worldId": world_id, "role": role, "ports": clean, "portMap": port_map}
            self._next[world_id] = 0.0
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="sharever-network", daemon=True)
                self._thread.start()
        self._wake.set()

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

    def offer_file(self, world_id: str, path: str | os.PathLike) -> dict:
        """Source of a handover: make a snapshot file available to this world's members.
        Returns {"sha256", "size"}; the sha256 is what goes into snapshots/report and
        what the target passes to fetch_file. Blocks while the file is hashed."""
        with self._lock:
            if world_id not in self._desired:
                raise ValueError("start() this world first")
        return self._require_client().offer_file(world_id, str(Path(path).resolve()))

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

    def status(self) -> dict:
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
            try:
                st = client.status()
                with self._lock:
                    self._last_status = st
            except NetdError:
                st = None
        if st is None:
            st = {"members": [], "session": None, "sessions": []}
        st = dict(st)
        st["supervisor"] = sup
        return st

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
                    delay = self._cycle(d)
                    with self._lock:
                        if w in self._desired:
                            self._next[w] = time.monotonic() + delay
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
            return 2.0
        self._last_identity = ident
        world, role = d["worldId"], d["role"]
        try:
            answer = self.backend.announce(world, role, ident["publicKey"], ident.get("endpoints") or [], d["ports"])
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
                self.backend.announce(world, role, ident["publicKey"], ident.get("endpoints") or [], d["ports"])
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
            if role == "guest" and e.code in GUEST_WAIT_CODES:
                return GUEST_WAIT_INTERVAL
            return ERROR_INTERVAL
        except Exception as e:  # a custom backend raised something unexpected
            log.exception("network backend failed")
            self._backend_failed(world, f"backend: {e.__class__.__name__}")
            return ERROR_INTERVAL
        self._backend_failed(world, None)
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
            st = client.put_session(session)
        except NetdError as e:
            self._set(error=f"netd: {e}")
            return False
        with self._lock:
            self._last_status = st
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
            self._fail(f"cannot start sharever-netd ({args[0]}): {e}")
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
                self._fail(f"sharever-netd stopped at start: {tail.strip().splitlines()[-1] if tail.strip() else proc.returncode}")
                return False
            token = read_token(home)
            if token:
                client = NetdClient(self.api, token)
                try:
                    client.status()
                    with self._lock:
                        self._client = client
                    self._set(state="starting", error=None)
                    return True
                except NetdError:
                    pass
            time.sleep(0.1)
        self._kill_process()
        self._fail("sharever-netd did not become ready")
        return False

    def _try_adopt(self, home: Path) -> bool:
        """A netd from an earlier Connect run still owns the API: use it if our token works."""
        token = read_token(home)
        if not token:
            return False
        client = NetdClient(self.api, token)
        try:
            client.identity()
        except NetdError:
            return False
        log.info("using the sharever-netd that is already running")
        with self._lock:
            self._client, self._adopted = client, True
        self._set(state="starting", error=None)
        return True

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
    return out


def _tail(path: Path, start: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(start)
            return f.read()[-4000:].decode("utf-8", "replace")
    except OSError:
        return ""
