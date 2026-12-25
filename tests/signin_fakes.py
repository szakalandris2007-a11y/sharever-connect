"""Fakes the sign-in and account tests share: a clock, sharever.app's pairing side, its account calls, a worker."""
import json
from datetime import datetime, timezone

from sharever_connect.device_protocol import decode_reply
from sharever_connect.device_session import DeviceSession
from sharever_connect.signin_flow import SignInFlow
from sharever_connect.social import SocialError
from tests.fake_keys import FakeKeys

EMAIL = "player@example.test"
CODE = "K7QM-3XWP"
DEVICE_ID = "51a2315e-1400-4b79-9caa-3d68b48fe620"
PAIR_ID = "010d414d-f430-4524-9c54-21eb9ad834b1"
DEVICE_KEY = "shvd_" + "c" * 64
TIME = 1_800_000_000
HEADERS = {"content-type": "application/json", "cache-control": "no-store", "x-sharever-contract": "2"}


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def refused(code, status=409, **more):
    """A SocialError as account_service raises it."""
    error = SocialError(code, status)
    error.suggestion, error.devices = more.get("suggestion", ""), more.get("devices", ())
    return error


class Clock:
    """Many timers at once, for DeviceSession and the flow together."""

    def __init__(self):
        self.tick = 0.0
        self.timers = []

    def after(self, delay, action):
        timer = [self.tick + delay, action]
        self.timers.append(timer)

        def cancel():
            if timer in self.timers:
                self.timers.remove(timer)

        return cancel

    def advance(self, seconds):
        end = self.tick + seconds
        while True:
            due = sorted((t for t in self.timers if t[0] <= end), key=lambda t: t[0])
            if not due:
                break
            timer = due[0]
            self.timers.remove(timer)
            self.tick = max(self.tick, timer[0])
            timer[1]()
        self.tick = end


class FakeDeviceSide(FakeKeys):
    """Transport and store for DeviceSession."""

    def __init__(self):
        self.requests = []
        self.credential = None
        self.fail_writes = False

    def request(self, endpoint, body, token, done):
        entry = [endpoint, body, token, done]
        self.requests.append(entry)

        def cancel():
            entry[3] = None

        return cancel


class Runner:
    """``run`` that holds the work until the test lets it finish (as a worker thread would)."""

    def __init__(self, clock=None):
        self.pending = []
        self.clock = clock

    def __call__(self, work, done):
        self.pending.append((work, done))

    def finish_all(self):
        while self.pending:
            work, done = self.pending.pop(0)
            try:
                result, error = work(), None
            except Exception as caught:   # noqa: BLE001
                result, error = None, caught
            done(result, error)
        if self.clock is not None:
            self.clock.advance(0)   # what the UI thread runs next (an ask scheduled "at once")


class FakeService:
    """account_service: records the calls; ``errors[name]`` is raised (a list: one per call, None for a success)."""

    def __init__(self):
        self.calls = []
        self.errors = {}
        self.ready = True   # accounts by name are switched on at sharever.app
        self.backup_answer = {"kind": "none", "hint": "", "pcs": 1}

    def _call(self, name, *what):
        self.calls.append((name, *what))
        error = self.errors.get(name)
        if isinstance(error, list):
            error = error.pop(0) if error else None
        if error is not None:
            raise error

    def named(self, name):
        return [call for call in self.calls if call[0] == name]

    def reach(self):
        self._call("reach")
        return self.ready

    def create(self, pairing, name):
        self._call("create", pairing.id, name)

    def enter(self, pairing, email):
        self._call("enter", pairing.id, email)

    def enter_code(self, pairing, code, remove=None):
        self._call("enter_code", pairing.id, code, remove)

    def backup(self):
        self._call("backup")
        return dict(self.backup_answer)

    def send_code(self, purpose):
        self._call("send_code", purpose)

    def backup_start(self, email, old_code=None):
        self._call("backup_start", email, old_code)

    def backup_confirm(self, code):
        self._call("backup_confirm", code)
        self.backup_answer = {"kind": "email", "hint": "p•••@example.test", "pcs": 1}

    def delete(self, name, code=None):
        self._call("delete", name, code)

    def preview_pc(self, code):
        self._call("preview", code)
        return "Laptop"

    def approve_pc(self, code):
        self._call("approve", code)


class FlowFixture:
    """A sign-in flow on fakes: ``self.flow``, ``self.service``, ``self.device`` and the pairing's answers."""

    def make_flow(self, reason=None, account=None):
        self.clock, self.side, self.service = Clock(), FakeDeviceSide(), FakeService()
        self.device = DeviceSession(self.side, self.side, self.clock.after, agent_version="0.5.6",
                                    monotonic=lambda: self.clock.tick, wall_time=lambda: TIME + self.clock.tick,
                                    device_name="Test PC")
        self.run_work, self.opened, self.done = Runner(self.clock), [], []
        self.flow = SignInFlow(self.service, self.device, self.run_work, self.clock.after,
                               now=lambda: self.clock.tick, reason=reason, account=account,
                               open_url=lambda url: self.opened.append(url) or True)
        self.flow.on_done = lambda: self.done.append(True)
        return self.flow

    def asked(self, endpoint):
        return [entry for entry in self.side.requests if entry[0] == endpoint]

    def reply(self, endpoint, status, data, headers=None):
        entry = self.side.requests[-1]
        assert entry[0] == endpoint, entry[0]
        entry[3](decode_reply(endpoint, status, HEADERS | (headers or {}), json.dumps(data).encode(),
                              TIME + self.clock.tick))

    def started(self, expires=600, code=CODE):
        self.reply("pair/start", 200, {"pairingId": PAIR_ID, "userCode": code,
                                       "expiresAt": stamp(TIME + self.clock.tick + expires), "pollIntervalSec": 5})
        self.run_work.finish_all()

    def redeemed(self):
        self.reply("pair/redeem", 200, {"deviceId": DEVICE_ID, "deviceCredential": DEVICE_KEY,
                                        "credentialExpiresAt": stamp(TIME + 90 * 86400),
                                        "scopes": ["heartbeat", "commands:read", "commands:report"]})
