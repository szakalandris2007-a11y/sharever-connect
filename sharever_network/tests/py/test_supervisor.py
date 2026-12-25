import json
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import shutil
import tempfile
import unittest
from unittest import mock

from sharever_network import supervisor as sup_mod
from sharever_network.backend import BackendError, HttpBackend
from sharever_network.client import NetdClient
from sharever_network.supervisor import NetworkSupervisor

FAKE = str(Path(__file__).with_name("fake_netd.py"))
WORLD = "11111111-1111-1111-1111-111111111111"
WORLD2 = "22222222-2222-2222-2222-222222222222"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class FakeBackend:
    def __init__(self, peers=None):
        self.calls = []
        self.peer_list = peers or []
        self.fail = None
        self.lock = threading.Lock()

    def _log(self, *c):
        with self.lock:
            self.calls.append(c)
        if self.fail:
            raise BackendError(self.fail)

    ticket = None

    def announce(self, world_id, role, public_key, endpoints, ports, purpose=None):
        self._log("announce", world_id, role, public_key, tuple(endpoints), tuple(ports))
        return {"ok": True, "relayTicket": self.ticket} if self.ticket else {"ok": True}

    def peers(self, world_id):
        self._log("peers", world_id)
        return list(self.peer_list)

    def leave(self, world_id):
        self._log("leave", world_id)


HOST_PEER = {"deviceId": "d-host", "displayName": "Laptop", "role": "host",
             "publicKey": "Q" * 43 + "=", "endpoints": ["79.1.2.3:51888"], "ports": [7777, 7778, 27015]}
GUEST_PEER = {"deviceId": "d-guest", "displayName": "PC", "role": "guest",
              "publicKey": "G" * 43 + "=", "endpoints": ["79.1.2.4:1165"]}


def make(tmp_path, backend, **kw):
    s = NetworkSupervisor(backend, name="Tester", command=[sys.executable, FAKE], home=tmp_path,
                          api=f"127.0.0.1:{free_port()}", base_port=kw.pop("base_port", 51888), **kw)
    return s


def calls(tmp_path, kind=None):
    p = tmp_path / "calls.jsonl"
    if not p.exists():
        return []
    out = [json.loads(l) for l in p.read_text().splitlines()]
    return [c for c in out if kind is None or c["kind"] == kind]


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    raise AssertionError("condition not reached")


def setenv(key, value):
    _env_patches.append(mock.patch.dict("os.environ", {key: value}))
    _env_patches[-1].start()


_env_patches = []


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        fast = {k: 0.3 for k in ("HOST_INTERVAL", "GUEST_INTERVAL_SEARCH", "GUEST_INTERVAL_STABLE",
                                 "ERROR_INTERVAL", "RATE_LIMITED_INTERVAL")}
        fast["MAX_BACKOFF"] = 0.5
        for k, v in fast.items():
            p = mock.patch.object(sup_mod, k, v)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        while _env_patches:
            _env_patches.pop().stop()
        # Windows keeps netd.log locked for a moment after the fake netd exits;
        # retry briefly instead of failing on a handle that is about to close.
        deadline = time.monotonic() + 5
        while True:
            try:
                shutil.rmtree(self.tmp)
                break
            except FileNotFoundError:
                break
            except PermissionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        self._td.cleanup()

    def test_host_session_flow(self):
        tmp_path = self.tmp
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "host", ports=[7777, 7778, 27015])
            wait_for(lambda: s.status()["supervisor"]["state"] == "running")
            put = calls(tmp_path, "put")[-1]["body"]
            assert put["worldId"] == WORLD and put["role"] == "host" and put["ports"] == [7777, 7778, 27015]
            assert put["peers"][0]["publicKey"] == GUEST_PEER["publicKey"]
            ann = [c for c in b.calls if c[0] == "announce"][0]
            assert ann[1:3] == (WORLD, "host") and ann[3] == "K" * 43 + "=" and ann[5] == (7777, 7778, 27015)
            argv = calls(tmp_path, "start")[0]["body"]["argv"]
            assert argv[0] == "serve" and "--name" in argv and "Tester" in argv
            st = s.status()
            assert st["members"][0]["name"] == "PC" and st["session"]["role"] == "host"
            # It keeps cycling (host interval) so new friends appear.
            n = len(calls(tmp_path, "put"))
            wait_for(lambda: len(calls(tmp_path, "put")) > n)
        finally:
            s.close()

    def test_relay_ticket_is_passed_to_netd(self):
        tmp_path = self.tmp
        b = FakeBackend(peers=[HOST_PEER])
        b.ticket = "SHT1.payload.sig"
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "guest")
            wait_for(lambda: calls(tmp_path, "put"))
            assert calls(tmp_path, "put")[-1]["body"]["relayTicket"] == "SHT1.payload.sig"
            b.ticket = "not-a-ticket"  # junk from a misbehaving site is ignored, the last good one stays
            n = len(calls(tmp_path, "put"))
            wait_for(lambda: len(calls(tmp_path, "put")) > n)
            assert calls(tmp_path, "put")[-1]["body"]["relayTicket"] == "SHT1.payload.sig"
        finally:
            s.close()

    def test_file_offer_and_fetch_go_to_netd(self):
        tmp_path = self.tmp
        s = make(tmp_path, FakeBackend(peers=[HOST_PEER]))
        try:
            with self.assertRaises(ValueError):
                s.offer_file(WORLD, tmp_path / "x")  # no session yet
            s.start(WORLD, "guest")
            wait_for(lambda: s.status()["supervisor"]["state"] == "running")
            snap = tmp_path / "snap.zip"
            snap.write_bytes(b"data")
            assert s.offer_file(WORLD, snap) == {"sha256": "ab" * 32, "size": 123}
            assert calls(tmp_path, "/v1/transfers/offer")[-1]["body"] == {"worldId": WORLD, "path": str(snap.resolve())}
            dest = s.fetch_file(WORLD, "d-host", "CD" * 32, 456, tmp_path / "in")
            assert dest == (tmp_path / "in").resolve() / ("cd" * 32)
            body = calls(tmp_path, "/v1/transfers/fetch")[-1]["body"]
            assert body == {"worldId": WORLD, "from": "d-host", "sha256": "cd" * 32, "size": 456, "destPath": str(dest)}
            s.fetch_file(WORLD, None, "ef" * 32, 7, tmp_path / "in")
            assert calls(tmp_path, "/v1/transfers/fetch")[-1]["body"]["from"] == "*"
            with self.assertRaises(ValueError):
                s.fetch_file(WORLD, "d-host", "nothex", 1, tmp_path)
        finally:
            s.close()

    def test_reserved_ports_reach_netd(self):
        s = make(self.tmp, FakeBackend(peers=[HOST_PEER]), reserved_ports=[27015, 7777, 7778, 7777])
        try:
            s.start(WORLD, "guest")
            wait_for(lambda: calls(self.tmp, "start"))
            argv = calls(self.tmp, "start")[-1]["body"]["argv"]
            i = argv.index("--reserve-ports")
            assert argv[i + 1] == "7777,7778,27015"
        finally:
            s.close()

    def test_joinable_worlds(self):
        b = FakeBackend()
        b.joinable = lambda: [{"worldId": WORLD, "name": "Hardcore Island", "hostDeviceId": "d1", "hostName": "Laptop",
                               "running": True, "ports": [7777, 7778, 27015, 99999]}, {"bogus": 1}]
        s = make(self.tmp, b)
        try:
            assert s.joinable_worlds() == [{"worldId": WORLD, "name": "Hardcore Island", "hostDeviceId": "d1",
                                            "hostName": "Laptop", "running": True, "ports": [7777, 7778, 27015]}]
        finally:
            s.close()

    def test_guest_gets_port_map_and_no_ports(self):
        tmp_path = self.tmp
        b = FakeBackend(peers=[HOST_PEER])
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "guest", ports=[7777], port_map="17777=7777,27016=27015")
            wait_for(lambda: calls(tmp_path, "put"))
            put = calls(tmp_path, "put")[-1]["body"]
            assert put["role"] == "guest" and "ports" not in put and put["portMap"] == "17777=7777,27016=27015"
            assert put["peers"][0]["ports"] == [7777, 7778, 27015]
            ann = [c for c in b.calls if c[0] == "announce"][0]
            assert ann[5] == ()  # guests never announce ports
        finally:
            s.close()

    def test_stop_leaves_and_kills(self):
        tmp_path = self.tmp
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(tmp_path, b)
        s.start(WORLD, "host", ports=[7777])
        wait_for(lambda: s.status()["supervisor"]["state"] == "running")
        pid = s.status()["supervisor"]["pid"]
        assert s.stop() is True
        assert calls(tmp_path, "delete")
        assert ("leave", WORLD) in b.calls
        st = s.status()
        assert st["supervisor"]["state"] == "stopped" and st["supervisor"]["pid"] is None
        with self.assertRaises(Exception):
            NetdClient(s.api, "x" * 64, timeout=0.5).status()
        s.close()
        assert pid

    def test_restart_after_crash_pushes_session_again(self):
        tmp_path = self.tmp
        setenv("FAKE_NETD_CRASH_AFTER", "1.0")
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "host", ports=[7777])
            wait_for(lambda: calls(tmp_path, "crash"))
            wait_for(lambda: len(calls(tmp_path, "start")) == 2)
            wait_for(lambda: s.status()["supervisor"]["state"] == "running")
            pids = {c["pid"] for c in calls(tmp_path, "put")}
            assert len(pids) == 2  # the new process got the session too
            assert s.status()["supervisor"]["restarts"] == 1
        finally:
            s.close()

    def _old_netd(self, api, level):
        import os, subprocess
        env = dict(os.environ, SHAREVER_NETWORK_HOME=str(self.tmp), FAKE_NETD_API=str(level))
        proc = subprocess.Popen([sys.executable, FAKE, "serve", "--api", api, "--port", "51999"], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        host, port = api.rsplit(":", 1)

        def listening():
            with socket.socket() as probe:
                return probe.connect_ex((host, int(port))) == 0

        wait_for(listening)
        return proc

    @unittest.skipUnless(sys.platform == "win32", "stopping a stale netd is Windows-only")
    def test_an_older_netd_left_running_across_an_update_is_replaced(self):
        """final8 laptop: an older Sharever Network kept the local API; Connect must not use it."""
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(self.tmp, b)
        old = self._old_netd(s.api, level=2)
        try:
            s.start(WORLD, "host", ports=[7777])
            wait_for(lambda: s.status()["supervisor"]["state"] == "running", timeout=30)
            assert old.wait(10) is not None                       # the old one is gone
            starts = calls(self.tmp, "start")
            assert len({c["pid"] for c in starts}) >= 2           # the old one, then the current one(s)
            assert {c["pid"] for c in calls(self.tmp, "put")} <= {starts[-1]["pid"]}   # only the new one serves
            assert s.status()["api"] == 3
            assert any("code N02" in r for r in s.recoveries)
        finally:
            s.close()

    def test_a_current_netd_left_running_is_used(self):
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(self.tmp, b)
        old = self._old_netd(s.api, level=3)
        try:
            s.start(WORLD, "host", ports=[7777])
            wait_for(lambda: s.status()["supervisor"]["state"] == "running", timeout=30)
            assert old.poll() is None                            # adopted, not stopped
            assert s.recoveries == []
        finally:
            s.close()
            old.kill()

    def test_a_netd_that_stops_answering_is_restarted(self):
        mock.patch.object(sup_mod, "HUNG_AFTER", 2).start()
        self.addCleanup(mock.patch.stopall)
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(self.tmp, b)
        try:
            s.start(WORLD, "host", ports=[7777])
            wait_for(lambda: s.status()["supervisor"]["state"] == "running")
            (self.tmp / "hang").write_text("1")                   # alive, but its API never answers
            wait_for(lambda: any("code N04" in r for r in s.recoveries), timeout=60)
            (self.tmp / "hang").unlink()
            wait_for(lambda: len({c["pid"] for c in calls(self.tmp, "start")}) == 2, timeout=30)
            wait_for(lambda: s.status()["supervisor"]["state"] == "running", timeout=30)
        finally:
            s.close()

    def test_busy_udp_port_moves_to_next(self):
        tmp_path = self.tmp
        setenv("FAKE_NETD_UDP_FREE_FROM", "51890")
        s = make(tmp_path, FakeBackend())
        try:
            s.start(WORLD, "host", ports=[7777])
            wait_for(lambda: calls(tmp_path, "start"))
            assert calls(tmp_path, "start")[0]["port"] == 51890
        finally:
            s.close()

    def test_backend_outage_keeps_running_session(self):
        tmp_path = self.tmp
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "host", ports=[7777])
            wait_for(lambda: s.status()["supervisor"]["state"] == "running")
            b.fail = "network"
            wait_for(lambda: s.status()["supervisor"]["backendError"] == "network")
            time.sleep(0.8)
            assert calls(tmp_path, "put")[-1]["body"]["peers"], "an outage must not drop the friends"
            assert not calls(tmp_path, "delete")
            b.fail = None
            wait_for(lambda: s.status()["supervisor"]["backendError"] is None)
        finally:
            s.close()

    def test_not_announced_announces_again_at_once(self):
        tmp_path = self.tmp

        class Forgetful(FakeBackend):
            missed = 1

            def peers(self, world_id):
                self._log("peers", world_id)
                if self.missed:
                    self.missed -= 1
                    raise BackendError("not_announced", 409, "network/peers")
                return list(self.peer_list)

        b = Forgetful(peers=[HOST_PEER])
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "guest")
            wait_for(lambda: calls(tmp_path, "put") and calls(tmp_path, "put")[-1]["body"]["peers"])
            kinds = [c[0] for c in b.calls[:4]]
            assert kinds == ["announce", "peers", "announce", "peers"], kinds
            assert s.status()["supervisor"]["backendError"] is None
        finally:
            s.close()

    def test_guest_waits_while_the_world_is_not_running(self):
        tmp_path = self.tmp
        b = FakeBackend(peers=[HOST_PEER])
        b.fail = "not_running"
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "guest")
            wait_for(lambda: s.status()["supervisor"]["backendError"] == "not_running")
            b.fail = None
            wait_for(lambda: s.status()["supervisor"]["backendError"] is None)
        finally:
            s.close()

    def test_unlinked_pc_drops_every_peer(self):
        tmp_path = self.tmp
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "host", ports=[7777])
            wait_for(lambda: s.status()["supervisor"]["state"] == "running")
            assert calls(tmp_path, "put")[-1]["body"]["peers"]
            b.fail = "unauthorized"
            wait_for(lambda: s.status()["supervisor"]["backendError"] == "unauthorized")
            assert wait_for(lambda: not calls(tmp_path, "put")[-1]["body"]["peers"]), "an unlinked PC keeps nobody in"
        finally:
            s.close()

    def test_http_backend_never_follows_a_redirect(self):
        seen = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                seen.append((self.path, self.headers.get("Authorization")))
                self.rfile.read(int(self.headers["Content-Length"]))
                if self.path.startswith("/elsewhere"):
                    b = b'{"peers": []}'
                    self.send_response(200)
                elif self.path.endswith("network/peers"):
                    b = b""
                    self.send_response(307)
                    self.send_header("Location", "/elsewhere")
                else:
                    b = b""
                    self.send_response(401)
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            hb = HttpBackend(f"http://127.0.0.1:{srv.server_port}", lambda: "shvd_" + "0" * 64)
            with self.assertRaises(BackendError) as cm:
                hb.peers(WORLD)
            assert cm.exception.status == 307
            assert [p for p, _ in seen] == ["/api/public/connect/v1/network/peers"]   # the credential stayed put
            with self.assertRaises(BackendError) as cm:
                hb.leave(WORLD)
            assert cm.exception.code == "unauthorized"   # a bare 401 still says what it is
        finally:
            srv.shutdown()
            srv.server_close()

    def test_host_and_visit_at_once(self):
        tmp_path = self.tmp
        b = FakeBackend(peers=[GUEST_PEER])
        s = make(tmp_path, b)
        try:
            s.start(WORLD, "host", ports=[7777, 7778, 27015])
            wait_for(lambda: s.status()["supervisor"]["state"] == "running")
            b.peer_list = [HOST_PEER]  # the friend's world (fake site answers the same list to both)
            s.start(WORLD2, "guest", port_map="17777=7777,27016=27015")
            wait_for(lambda: len(s.status()["sessions"]) == 2)
            assert [w["worldId"] for w in s.status()["supervisor"]["worlds"]] == [WORLD, WORLD2]
            assert ("announce", WORLD2, "guest", "K" * 43 + "=", ("192.168.1.10:51888",), ()) in b.calls
            # Leaving the friend's world keeps my own world shared.
            assert s.stop(WORLD2) is True
            assert ("leave", WORLD2) in b.calls and ("leave", WORLD) not in b.calls
            assert calls(tmp_path, "delete")[-1]["body"] == {"worldId": WORLD2}
            st = s.status()
            assert [x["worldId"] for x in st["sessions"]] == [WORLD] and st["supervisor"]["state"] == "running"
            assert len(calls(tmp_path, "start")) == 1  # netd kept running
            n = len(calls(tmp_path, "put"))
            wait_for(lambda: len(calls(tmp_path, "put")) > n)
            assert calls(tmp_path, "put")[-1]["body"]["worldId"] == WORLD
        finally:
            s.close()
        assert ("leave", WORLD) in b.calls

    def test_at_most_four_worlds(self):
        s = make(self.tmp, FakeBackend())
        try:
            for i in range(4):
                s.start(f"w{i}", "guest")
            with self.assertRaises(ValueError):
                s.start("w4", "guest")
            s.start("w3", "guest")  # updating a known world is fine
        finally:
            s.close()

    def test_missing_exe_reports_error(self):
        tmp_path = self.tmp
        s = NetworkSupervisor(FakeBackend(), exe=tmp_path / "nope.exe", home=tmp_path, api=f"127.0.0.1:{free_port()}")
        try:
            s.start(WORLD, "host", ports=[7777])
            wait_for(lambda: s.status()["supervisor"]["state"] == "error")
            assert "cannot start" in s.status()["supervisor"]["error"]
        finally:
            s.close()

    def test_validation(self):
        tmp_path = self.tmp
        s = make(tmp_path, FakeBackend())
        for args in [(WORLD, "boss", [7777]), ("", "host", [7777]), (WORLD, "host", []), (WORLD, "host", [70000]),
                     (WORLD, "host", list(range(1, 10)))]:
            with self.assertRaises(ValueError):
                s.start(*args)
        s.close()

    def test_status_carries_the_token_and_needs_one(self):
        from unittest.mock import patch
        from sharever_network.client import NetdError
        seen = []

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b"{}"

        client = NetdClient("127.0.0.1:47771", "t" * 43)
        with patch.object(client._opener, "open", lambda req, timeout=None: seen.append(req) or Resp()):
            client.status()
        self.assertEqual(seen[0].get_header("Authorization"), "Bearer " + "t" * 43)
        with self.assertRaises(NetdError):
            NetdClient("127.0.0.1:47771").status()      # no token: never asks

    def test_client_refuses_remote_api(self):
        tmp_path = self.tmp
        with self.assertRaises(ValueError):
            NetdClient("192.168.1.5:47771")

    def test_http_backend(self):
        tmp_path = self.tmp
        seen = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, self.headers.get("Authorization"), body))
                if self.path.endswith("network/peers"):
                    code, out = 200, {"peers": [HOST_PEER]}
                elif body.get("worldId") == "forbidden":
                    code, out = 403, {"error": "forbidden"}
                elif body.get("worldId") == "copied":
                    code, out = 409, {"error": "conflict", "reason": "key_in_use"}
                else:
                    code, out = 200, {"ok": True}
                b = json.dumps(out).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            hb = HttpBackend(f"http://127.0.0.1:{srv.server_port}", lambda: "shvd_" + "0" * 64)
            hb.announce(WORLD, "guest", "K" * 43 + "=", ["1.2.3.4:5"], [7777])
            assert hb.peers(WORLD) == [HOST_PEER]
            hb.leave(WORLD)
            with self.assertRaises(BackendError) as cm:
                hb.leave("forbidden")
            assert cm.exception.code == "forbidden" and cm.exception.status == 403
            with self.assertRaises(BackendError) as cm:
                hb.announce("copied", "host", "K" * 43 + "=", [], [7777])
            assert cm.exception.code == "key_in_use" and cm.exception.status == 409
            # "play" or "sync" and only for a guest, else no key at all: the site refuses any other value, null too
            for role, purpose in (("guest", "sync"), ("guest", "play"), ("guest", "other"), ("guest", None),
                                  ("host", "play")):
                hb.announce(WORLD, role, "K" * 43 + "=", [], [7777], purpose)
            said = [body.get("purpose", "no key") for path, _auth, body in seen if path.endswith("announce")][-5:]
            assert said == ["sync", "play", "no key", "no key", "no key"], said
            del seen[3:]
            path, auth, body = seen[0]
            assert path == "/api/public/connect/v1/network/announce" and auth == "Device shvd_" + "0" * 64
            assert body["ports"] == []  # guests never send ports
            assert "purpose" not in body
            assert [p for p, _, _ in seen[1:3]] == ["/api/public/connect/v1/network/peers", "/api/public/connect/v1/network/leave"]
        finally:
            srv.shutdown()
            srv.server_close()
        with self.assertRaises(BackendError) as cm:
            HttpBackend("http://127.0.0.1:9", lambda: None).peers(WORLD)
        assert cm.exception.code == "unauthorized"


class PurposeTests(unittest.TestCase):
    """Why a guest is there goes with every announce, also the second one after not_announced."""

    setUp = SupervisorTests.setUp
    tearDown = SupervisorTests.tearDown

    def test_the_purpose_goes_with_each_announce(self):
        said = []

        class Site(FakeBackend):
            def announce(self, *args, **more):
                said.append(more.get("purpose"))
                return super().announce(*args, **more)

            def peers(self, world_id):
                if len(said) == 1:
                    raise BackendError("not_announced", 409)
                return super().peers(world_id)

        s = make(self.tmp, Site())
        try:
            s.start(WORLD, "guest", purpose="sync")
            wait_for(lambda: len(said) >= 2, timeout=8)
            count = len(said)
            s.start(WORLD, "guest", purpose="play")
            wait_for(lambda: said[count:].count("play") >= 1, timeout=8)
        finally:
            s.close()
        assert set(said[:2]) == {"sync"}, said


class AnnounceAnswers(FakeBackend):
    """A fake sharever.app whose announce answers come from a list (then ok)."""

    def __init__(self, answers, **kw):
        super().__init__(**kw)
        self.answers = list(answers)

    def announce(self, world_id, role, public_key, endpoints, ports, purpose=None):
        self._log("announce", world_id, role, public_key, tuple(endpoints), tuple(ports))
        with self.lock:
            answer = self.answers.pop(0) if self.answers else None
        if answer is not None:
            raise BackendError(answer, 409 if answer == "key_in_use" else 404)
        return {"ok": True}


class AnnounceTimingTests(unittest.TestCase):
    """The host's announce right after a world starts, and an announce key another PC uses (20 Dec)."""

    setUp = SupervisorTests.setUp
    tearDown = SupervisorTests.tearDown

    def announces(self, b):
        with b.lock:
            return [c for c in b.calls if c[0] == "announce"]

    def test_a_just_started_host_asks_again_every_few_seconds_then_slows_down(self):
        patches = [mock.patch.object(sup_mod, "ERROR_INTERVAL", 30.0),
                   mock.patch.object(sup_mod, "HOST_STARTING_INTERVAL", 0.2)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        b = AnnounceAnswers(["not_running"] * 3)
        s = make(self.tmp, b)
        try:
            s.start(WORLD, "host", ports=[7777, 7778, 27015])
            wait_for(lambda: len(self.announces(b)) >= 4, timeout=8)
            wait_for(lambda: s.status()["supervisor"].get("backendError") is None, timeout=5)
        finally:
            s.close()
        # Long after the start the same answer waits the normal interval.
        b2 = AnnounceAnswers(["not_running"] * 3)
        with mock.patch.object(sup_mod, "HOST_STARTING_FOR", 0.0):
            s2 = make(self.tmp, b2)
            try:
                s2.start(WORLD, "host", ports=[7777, 7778, 27015])
                wait_for(lambda: len(self.announces(b2)) >= 1, timeout=8)
                time.sleep(1.0)
                assert len(self.announces(b2)) == 1, self.announces(b2)
            finally:
                s2.close()

    def test_key_in_use_gets_netd_a_new_key_once_and_announces_with_it(self):
        b = AnnounceAnswers(["key_in_use"])
        s = make(self.tmp, b)
        try:
            s.start(WORLD, "host", ports=[7777, 7778, 27015])
            wait_for(lambda: any(c[3] == "N" * 43 + "=" for c in self.announces(b)), timeout=10)
            keys = [c[3] for c in self.announces(b)]
            assert keys[0] == "K" * 43 + "=" and keys[-1] == "N" * 43 + "=", keys
            starts = [c for c in calls(self.tmp, "start")]
            assert len({c["pid"] for c in starts}) == 2, "the old netd stopped, a fresh one runs the new key"
            assert (self.tmp / "identity.json.replaced").exists()
            wait_for(lambda: s.status()["supervisor"].get("backendError") is None, timeout=5)
            assert any("N05" in line for line in s.recoveries)
        finally:
            s.close()

    def test_key_in_use_again_backs_off_and_says_why(self):
        from sharever_connect.network_link import PROBLEMS, _world_problem
        b = AnnounceAnswers(["key_in_use"] * 10)
        with mock.patch.object(sup_mod, "KEY_IN_USE_BACKOFF", (0.3, 60.0, 300.0)):
            s = make(self.tmp, b)
            try:
                s.start(WORLD, "host", ports=[7777, 7778, 27015])
                wait_for(lambda: len(self.announces(b)) >= 3, timeout=10)
                time.sleep(1.5)
                count = len(self.announces(b))
                assert count == 3, f"one renewal, one quick retry, then a minute's wait: {count}"
                assert len({c["pid"] for c in calls(self.tmp, "start")}) == 2, "a new key only once"
                assert s.status()["supervisor"].get("backendError") == "key_in_use"
            finally:
                s.close()
        assert _world_problem(None, "key_in_use") == PROBLEMS["key_in_use"]
        assert "copied Windows" in PROBLEMS["key_in_use"]


if __name__ == "__main__":
    unittest.main()
