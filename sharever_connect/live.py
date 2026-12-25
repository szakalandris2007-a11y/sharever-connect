"""The live line: sharever.app says "something changed" and Connect reads it at once, instead of at its next look.

A nudge is a kind ("friends", "worlds", ...) and at most a world's or a PC's id: never a name, a setting or who did
it. What changed is always read through the same checked calls as before, so a false nudge can cost one read and
nothing else. Without the line (an older website, a network that blocks it) every page keeps looking on its own
schedule; it only looks less often once a "hello" has come back through the line, and as often as before the moment
the line is lost.

``LiveLine`` runs on its own thread: it asks sharever.app for the account's secret topic, opens one WebSocket
(Supabase Realtime, Phoenix messages) and reports what arrives. ``Live`` is the UI side: it hands nudges to the parts
that read, each at most every few seconds and never losing the last one. The topic is never logged."""

import base64
import hashlib
import json
import logging
import os
import random
import re
import socket
import ssl
import struct
import threading
import time
import urllib.parse

from PySide6.QtCore import QObject, Qt, QTimer, Signal

log = logging.getLogger("sharever_connect.live")

KINDS = ("friends", "worlds", "crews", "members", "commands", "net", "modlists", "account", "reports")
BEAT_EVERY = 25            # seconds between this side's heartbeats (the server drops a silent line after 60)
HELLO_WAIT = 15            # seconds a hello may take to come back
HELLO_EVERY = 15 * 60      # the line is proven again this often
LINE_AGE = 55 * 60         # a line is opened anew after about this long
CONNECT_TIMEOUT = 10
RETRY_FIRST, RETRY_MAX = 2, 120
ABSENT_RETRY = 30 * 60     # sharever.app has no live line yet: ask again this much later
MESSAGE_MAX = 64 * 1024
_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class LineError(Exception):
    """The line can't be opened or was lost."""


class Absent(Exception):
    """sharever.app has no live line (yet)."""


class WebSocket:
    """As much of RFC 6455 as the line needs: text both ways, ping, close. TLS with the system's trust."""

    def __init__(self, url, timeout=CONNECT_TIMEOUT, open_socket=None):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "wss" or not parts.hostname:
            raise LineError("address")
        self.buffer = bytearray()
        self.part = None     # a message that comes in several frames, so far
        self.sock = None
        host, port = parts.hostname, parts.port or 443
        try:
            if open_socket is not None:
                self.sock = open_socket(host, port)
            else:
                raw = socket.create_connection((host, port), timeout)
                try:
                    self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
                except Exception:
                    raw.close()
                    raise
            self.sock.settimeout(timeout)
            self._handshake(host, parts.path + (f"?{parts.query}" if parts.query else ""))
        except LineError:
            self.close()
            raise
        except (OSError, ValueError) as error:
            self.close()
            raise LineError(type(error).__name__) from None

    def _handshake(self, host, target):
        key = base64.b64encode(os.urandom(16))
        self.sock.sendall((f"GET {target or '/'} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key.decode()}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode("ascii"))
        while b"\r\n\r\n" not in self.buffer:
            if len(self.buffer) > 16_384:
                raise LineError("handshake")
            self._more()
        head, _, rest = bytes(self.buffer).partition(b"\r\n\r\n")
        self.buffer = bytearray(rest)
        lines = head.decode("latin-1").split("\r\n")
        headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(":") for line in lines[1:])}
        wanted = base64.b64encode(hashlib.sha1(key + _GUID).digest()).decode()
        if " 101" not in lines[0][:14] or headers.get("sec-websocket-accept") != wanted:
            raise LineError("refused " + lines[0][9:12])

    def _more(self):
        data = self.sock.recv(65_536)
        if not data:
            raise LineError("closed")
        self.buffer += data

    def _frame(self, opcode, data):
        size, mask = len(data), os.urandom(4)
        head = bytes([0x80 | opcode])
        head += (bytes([0x80 | size]) if size < 126 else bytes([0x80 | 126]) + struct.pack(">H", size)
                 if size < 65_536 else bytes([0x80 | 127]) + struct.pack(">Q", size))
        self.sock.sendall(head + mask + bytes(byte ^ mask[i & 3] for i, byte in enumerate(data)))

    def send(self, text):
        try:
            self._frame(0x1, text.encode("utf-8"))
        except OSError as error:
            raise LineError(type(error).__name__) from None

    def _take(self):
        """One whole frame from the buffer: (last, opcode, data), or None while more has to come."""
        have = self.buffer
        if len(have) < 2:
            return None
        size, at = have[1] & 0x7F, 2
        if have[1] & 0x80:
            raise LineError("masked")   # a server never masks
        if size >= 126:
            width = 2 if size == 126 else 8
            if len(have) < 2 + width:
                return None
            size, at = int.from_bytes(have[2:2 + width], "big"), 2 + width
        if size > MESSAGE_MAX:
            raise LineError("too long")
        if len(have) < at + size:
            return None
        frame = bool(have[0] & 0x80), have[0] & 0x0F, bytes(have[at:at + size])
        del have[:at + size]
        return frame

    def receive(self, timeout):
        """The next text message, or None when none came within ``timeout`` seconds."""
        until = time.monotonic() + timeout
        while True:
            frame = self._take()
            if frame is None:
                left = until - time.monotonic()
                if left <= 0:
                    return None
                try:
                    self.sock.settimeout(max(0.01, left))
                    self._more()
                except TimeoutError:
                    continue
                except OSError as error:
                    raise LineError(type(error).__name__) from None
                continue
            last, opcode, data = frame
            if opcode == 0x8:
                raise LineError("closed")
            if opcode == 0x9:
                try:
                    self.sock.settimeout(CONNECT_TIMEOUT)
                    self._frame(0xA, data)
                except OSError as error:
                    raise LineError(type(error).__name__) from None
            elif opcode in (0x0, 0x1, 0x2):
                text = (self.part or b"") + data
                if len(text) > MESSAGE_MAX:
                    raise LineError("too long")
                self.part = None if last else text
                if last:
                    return text.decode("utf-8", "replace")

    def close(self):
        sock, self.sock = self.sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


class LiveLine:
    """``ask(hello)`` returns {"topic", "url", "key"} from sharever.app, or raises Absent or LineError.
    ``report(kind, world, device)`` gets each nudge, ``state(on)`` whether the line is proven. Both are called on the
    line's own thread."""

    def __init__(self, ask, report, state, *, connect=WebSocket, now=time.monotonic, device=lambda: None):
        self.ask, self.report, self.state, self.connect, self.now = ask, report, state, connect, now
        self.device = device
        self.stopped = threading.Event()
        self.wake = threading.Event()    # try again now (the link came back, the PC woke up)
        self.again = False               # open the line anew: the account has a new topic
        self.on = False
        self.socket = None
        self.reference = 0
        self.thread = None

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.run, name="sharever-live", daemon=True)
            self.thread.start()

    def stop(self):
        self.stopped.set()   # the thread sees it within a second and closes its own socket
        self.wake.set()

    def retry_now(self):
        self.wake.set()

    def reopen(self):
        self.again = True

    def _set(self, on):
        if on != self.on:
            self.on = on
            self.state(on)

    def run(self):
        delay = RETRY_FIRST
        while not self.stopped.is_set():
            opened = self.now()
            try:
                self.once()
                delay, why = 0, ""       # its time was up, or a new topic: open the next one straight away
            except Absent:
                delay, why = ABSENT_RETRY, "Sharever has no live line yet"
            except LineError as error:
                why = str(error)
                delay = RETRY_FIRST if self.now() - opened > 60 else min(RETRY_MAX, max(RETRY_FIRST, delay * 2))
            except Exception as error:   # noqa: BLE001 - the pages look by themselves meanwhile
                why, delay = type(error).__name__, RETRY_MAX
                log.exception("The live line failed")
            finally:
                sock, self.socket = self.socket, None
                if sock is not None:
                    sock.close()
            self._set(False)
            if self.stopped.is_set():
                return
            if why:
                log.info("Live line: %s; next try in about %s s", why, delay)
            if self.wake.wait(delay * random.uniform(0.8, 1.3)):
                self.wake.clear()
                delay = RETRY_FIRST

    def _send(self, topic, event, payload):
        self.reference += 1
        reference = str(self.reference)
        self.socket.send(json.dumps({"topic": topic, "event": event, "payload": payload, "ref": reference,
                                     "join_ref": reference if event == "phx_join" else None}))
        return reference

    def once(self):
        """One line from open to end. Returns when it should simply be opened again."""
        self.again = False
        where = self.ask(False)
        query = urllib.parse.urlencode({"apikey": where["key"], "vsn": "1.0.0"})
        self.socket = self.connect(f"{where['url']}?{query}")
        channel = "realtime:" + where["topic"]
        joining = self._send(channel, "phx_join", {"config": {
            "broadcast": {"ack": False, "self": False}, "presence": {"key": "", "enabled": False},
            "postgres_changes": [], "private": False}})
        start = self.now()
        age = LINE_AGE * random.uniform(0.85, 1.1)
        joined, beat, beat_at = False, None, start
        hello_at = None      # when a hello was asked for that hasn't come back
        proven_at = None
        while not self.stopped.is_set():
            now = self.now()
            if self.again or now - start > age:
                return
            if not joined and now - start > HELLO_WAIT:
                raise LineError("not let in")
            if hello_at is not None and now - hello_at > HELLO_WAIT:
                raise LineError("no hello came back")
            if now - beat_at >= BEAT_EVERY:
                if beat is not None:
                    raise LineError("no heartbeat came back")
                beat, beat_at = self._send("phoenix", "heartbeat", {}), now
            if joined and hello_at is None and (proven_at is None or now - proven_at > HELLO_EVERY):
                hello_at = now
                if self.ask(True)["topic"] != where["topic"]:
                    return
            text = self.socket.receive(1.0)
            if text is None:
                continue
            try:
                message = json.loads(text)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            event, payload = message.get("event"), message.get("payload")
            payload = payload if isinstance(payload, dict) else {}
            if event == "phx_reply":
                fine = payload.get("status") == "ok"
                if message.get("ref") == joining:
                    if not fine:
                        raise LineError("not let in")
                    joined = True
                elif message.get("ref") == beat:
                    beat = None
            elif message.get("topic") == channel and event in ("phx_error", "phx_close"):
                raise LineError("the channel closed")
            elif message.get("topic") == channel and event == "broadcast":
                kind, inner = payload.get("event"), payload.get("payload")
                inner = inner if isinstance(inner, dict) else {}
                if kind == "hello":
                    mine = str(self.device() or "").lower()
                    if hello_at is not None and (not mine or str(inner.get("d") or "").lower() == mine):
                        hello_at, proven_at = None, self.now()
                        if not self.on:
                            log.info("Live line: open")
                            self._set(True)
                            self.report("all", "", "")   # what changed while there was no line
                elif kind == "topic":
                    return
                elif kind in KINDS:
                    self.report(kind, _id(inner.get("w")), _id(inner.get("d")))


def _id(value):
    value = value.lower() if isinstance(value, str) else ""
    return value if _ID.fullmatch(value) else ""


class Gate(QObject):
    """Runs ``work`` at once, but at most every ``gap`` seconds: asked again sooner, it runs once more when the gap
    is over, so the last change is always read. ``work`` returning False means "not now": it is tried again."""

    TRIES = 10

    def __init__(self, work, gap, parent=None, now=time.monotonic):
        super().__init__(parent)
        self.work, self.gap, self.now = work, gap, now
        self.last = None
        self.tries = 0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._run)

    def ask(self):
        self.tries = 0
        if self.timer.isActive():
            return
        wait = 0 if self.last is None else self.last + self.gap - self.now()
        if wait > 0:
            self.timer.start(int(wait * 1000) + 1)
        else:
            self._run()

    def _run(self):
        try:
            done = self.work()
        except Exception:   # noqa: BLE001 - one reader's trouble is not the others'
            log.exception("A live update failed")
            done = None
        if done is False and self.tries < self.TRIES:
            self.tries += 1
            self.timer.start(500)   # it reads already, or something else runs: the change may have missed that read
            return
        self.last = self.now()


class Live(QObject):
    """What the pages see. ``nudged(kind, world id)`` on the UI thread; ``on`` while the line is proven."""

    nudged = Signal(str, str)
    changed = Signal()                        # ``on`` changed
    _came = Signal(str, str, str)
    _state = Signal(bool)

    def __init__(self, client, session, parent=None, *, line=LiveLine):
        super().__init__(parent)
        self.client, self.session = client, session
        self.on = False
        self.closed = False
        self.gates = {}                       # kind -> [Gate]
        self.devices = {}                     # kind -> [callable(world id, device id)], at once and every time
        self._came.connect(self._take, Qt.ConnectionType.QueuedConnection)
        self._state.connect(self._turn, Qt.ConnectionType.QueuedConnection)
        self.line = line(self.ask, self._came.emit, self._state.emit, device=lambda: session.device_id)

    def ask(self, hello):
        """On the line's thread."""
        from .social import SocialError
        try:
            answer = self.client.live_topic(hello)
        except SocialError as error:
            if error.code in ("not_found", "invalid_request"):
                raise Absent from None
            raise LineError(error.code) from None
        if not (str(answer.get("url") or "").startswith("wss://") and answer.get("key") and answer.get("topic")):
            raise LineError("bad answer")
        return answer

    def when(self, kinds, work, gap):
        """Read with ``work`` when one of ``kinds`` changes (and once the line opens), at most every ``gap`` s."""
        gate = Gate(work, gap, self)
        for kind in kinds:
            self.gates.setdefault(kind, []).append(gate)
        return gate

    def at_once(self, kind, work):
        self.devices.setdefault(kind, []).append(work)

    def _take(self, kind, world, device):
        if self.closed:
            return
        kinds = KINDS if kind == "all" else (kind,)
        for work in self.devices.get(kind, ()):
            try:
                work(world, device)
            except Exception:   # noqa: BLE001
                log.exception("A live update failed")
        asked = []
        for name in kinds:
            asked.extend(gate for gate in self.gates.get(name, ()) if gate not in asked)
        for gate in asked:
            gate.ask()
        for name in kinds:
            self.nudged.emit(name, world)

    def _turn(self, on):
        if on != self.on and not self.closed:
            self.on = on
            self.changed.emit()

    def refresh_all(self):
        """F5: read again what every page shows, line or no line."""
        self._take("all", "", "")

    def linked(self, connected):
        """The link to sharever.app came up: open the line now, not after its pause."""
        if connected and not self.closed:
            if self.line.thread is None:
                self.line.start()
            elif not self.on:
                self.line.retry_now()

    def woke(self):
        """This PC slept: the line is dead without having said so."""
        self.line.reopen()
        self.line.retry_now()

    def close(self, leave=False):
        """``leave``: tell sharever.app that Connect closes on this PC, so friends see it now, not in two minutes."""
        if self.closed:
            return
        self.closed = True
        for gates in self.gates.values():
            for gate in gates:
                gate.timer.stop()
        self.line.stop()
        if leave and self.session.device_id is not None:
            def tell():
                try:
                    self.client.live_leave()
                except Exception as error:   # noqa: BLE001 - friends see it two minutes later then
                    log.info("Leaving wasn’t told (%s)", type(error).__name__)

            thread = threading.Thread(target=tell, name="sharever-leave", daemon=True)
            thread.start()
            thread.join(2)


def attach(live, window):
    """Connect the line to everything that reads from sharever.app."""
    ctx = window.ctx
    ctx.live = live
    session, hosting, feed = live.session, ctx.hosting, ctx.friends
    device = lambda: str(session.device_id or "").lower()   # noqa: E731

    if feed is not None:
        feed.live = lambda: live.on
        live.when(("friends",), feed.friends_changed, 4)
        live.when(("crews",), feed.crews_changed, 4)

        def account():
            session.report_now()   # the heartbeat's answer carries the name and how friends see this player
            feed.load_profile()

        live.when(("account",), account, 5)
    web = next((view.web for view in getattr(window, "views", ()) if getattr(view, "web", None) is not None), None)
    if web is not None:
        web.live = lambda: live.on
        live.when(("worlds", "crews"), web.read_again, 4)

        def first():
            """The list is read as soon as the link is up, so Worlds is full the first time it opens."""
            return None if web.loaded_at or web.loading else False if not web.available else web.read_again()

        ready = Gate(first, 0, live)
    if hosting is not None and callable(getattr(hosting, "refresh_crew_worlds", None)):
        def joinable():
            return False if not hosting.refresh_crew_worlds(force=True) and hosting.crew_fetching else None

        live.when(("worlds",), joinable, 5)

    def work_waits(_world, target):
        jobs = getattr(ctx.crew, "jobs", None)
        worker = getattr(jobs, "worker", None)
        if target and target != device():
            return   # another PC of this account
        if target and worker is not None:
            worker.fetch_now()
        else:
            session.report_now()   # a handover, or anything from before the line: the heartbeat brings it

    live.at_once("commands", work_waits)
    live.at_once("all", work_waits)

    def look(world, source):
        link = getattr(hosting, "network", None)
        supervisor = getattr(link, "supervisor", None)
        if world and source != device() and callable(getattr(supervisor, "look_now", None)):
            supervisor.look_now(world)

    live.at_once("net", look)
    if ctx.device is not None:
        from .device_session import ConnectionState

        def linked(connection):
            live.linked(connection.state is ConnectionState.CONNECTED)
            if web is not None and connection.state is ConnectionState.CONNECTED:
                ready.ask()

        ctx.device.changed.connect(linked)
        live.linked(ctx.device.connection.state is ConnectionState.CONNECTED)
    return live
