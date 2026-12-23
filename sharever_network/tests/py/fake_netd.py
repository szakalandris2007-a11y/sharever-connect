"""Stand-in for `sharever-netd serve` used by the supervisor tests.

Speaks the same local API and records what it receives in $SHAREVER_NETWORK_HOME/calls.jsonl.
FAKE_NETD_CRASH_AFTER=<s>  exit with code 3 after that many seconds (first run only)
FAKE_NETD_UDP_FREE_FROM=<port>  refuse tunnel ports below it like netd does
"""
import argparse, json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("cmd")
ap.add_argument("--port", type=int, default=51888)
ap.add_argument("--api", default="127.0.0.1:47771")
ap.add_argument("--name", default="Fake")
ap.add_argument("--relay")
ap.add_argument("--reserve-ports")
a = ap.parse_args()
home = Path(os.environ["SHAREVER_NETWORK_HOME"])
home.mkdir(parents=True, exist_ok=True)
calls = home / "calls.jsonl"

def record(kind, body=None):
    with open(calls, "a") as f:
        f.write(json.dumps({"kind": kind, "body": body, "port": a.port, "pid": os.getpid()}) + "\n")

free_from = int(os.environ.get("FAKE_NETD_UDP_FREE_FROM", "0"))
if a.port < free_from:
    print(f"Error: UDP port {a.port}: address already in use", flush=True)
    sys.exit(1)
tok_path = home / "api-token"
if not tok_path.exists():
    tok_path.write_text("ab" * 32 + "\n")
token = tok_path.read_text().strip()
record("start", {"argv": sys.argv[1:]})
# netd's identity.json: made on the first start; a new key after the supervisor set the old one aside.
identity = home / "identity.json"
if not identity.exists():
    identity.write_text(json.dumps({"publicKey": ("N" if (home / "identity.json.replaced").exists() else "K") * 43 + "="}))
public_key = json.loads(identity.read_text())["publicKey"]
sessions = {}

class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def authed(self):
        if self.headers.get("Authorization") != f"Bearer {token}":
            self.send(401, {"error": "unauthorized"}); return False
        return True
    def status(self):
        members = {}
        for w, s in sessions.items():
            for p in s["peers"]:
                m = members.setdefault(p["publicKey"], {"name": p["displayName"], "state": "connected", "path": "direct",
                                                        "worlds": [], "quality": {"pingMs": 30, "rating": "good"}})
                m["worlds"].append(w)
        ss = [{"worldId": s["worldId"], "role": s["role"], "gameTraffic": "on"} for s in sessions.values()]
        return {"version": "fake", "api": int(os.environ.get("FAKE_NETD_API", "3")), "name": a.name, "members": list(members.values()),
                "sessions": ss, "session": ss[-1] if ss else None}
    def do_GET(self):
        if self.path == "/v1/status" and self.authed():
            return self.send(200, self.status())
        if self.path == "/v1/identity" and (home / "hang").exists():
            time.sleep(30); return   # FAKE hang: alive, but the API never answers
        if self.path == "/v1/identity" and self.authed():
            return self.send(200, {"name": a.name, "publicKey": public_key, "address": "10.77.1.2",
                                   "port": a.port, "endpoints": [f"192.168.1.10:{a.port}"]})
    def do_POST(self):
        if not self.authed(): return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        record(self.path, body)
        if self.path == "/v1/transfers/offer":
            return self.send(200, {"sha256": "ab" * 32, "size": 123})
        if self.path == "/v1/transfers/fetch":
            return self.send(202, {"sha256": body["sha256"]})
    def do_PUT(self):
        if self.path == "/v1/session" and self.authed():
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            sessions.pop(body["worldId"], None); sessions[body["worldId"]] = body; record("put", body)
            return self.send(200, self.status())
    def do_DELETE(self):
        from urllib.parse import urlsplit, parse_qs
        u = urlsplit(self.path)
        if u.path == "/v1/session" and self.authed():
            w = parse_qs(u.query).get("worldId", [None])[0]
            if w: sessions.pop(w, None)
            else: sessions.clear()
            record("delete", {"worldId": w})
            return self.send(200, {"ok": True})

host, port = a.api.rsplit(":", 1)
class Server(ThreadingHTTPServer):
    allow_reuse_address = False   # like netd: a second one can't take the API port (Windows would allow it)
    allow_reuse_port = False


try:
    srv = Server((host, int(port)), H)
except OSError as e:
    print(f"Error: local API {a.api} is in use (is Sharever Network already running?): {e}", flush=True)
    sys.exit(1)
crash = float(os.environ.get("FAKE_NETD_CRASH_AFTER", "0"))
if crash and not (home / "crashed").exists():
    def boom():
        time.sleep(crash); (home / "crashed").write_text("1"); record("crash"); os._exit(3)
    threading.Thread(target=boom, daemon=True).start()
srv.serve_forever()
