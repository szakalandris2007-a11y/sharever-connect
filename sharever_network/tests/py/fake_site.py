"""Minimal stand-in for sharever.app's network/* routes (same rules as connect_network_peers)."""
import base64, hashlib, hmac, json, os, sys, time, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
rows, lock = {}, threading.Lock()  # (world, device) -> row
KEY = bytes.fromhex(os.environ["RELAY_KEY"]) if os.environ.get("RELAY_KEY") else None


def ticket(pub, world, ttl=7200):
    """Same format sharever.app mints (see netd/ticket.go)."""
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    body = json.dumps({"v": 1, "k": pub, "w": world, "exp": int(time.time()) + ttl}, separators=(",", ":")).encode()
    return "SHT1." + b64(body) + "." + b64(hmac.new(KEY, body, hashlib.sha256).digest())

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        dev = (self.headers.get("Authorization") or "").removeprefix("Device ")
        if not dev: return self.send(401, {"error": "unauthorized"})
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        w, now = body["worldId"], time.time()
        with lock:
            if self.path.endswith("network/announce"):
                rows[(w, dev)] = dict(body, deviceId=dev, at=now)
                return self.send(200, {"ok": True, **({"relayTicket": ticket(body["publicKey"], w)} if KEY else {})})
            if self.path.endswith("network/leave"):
                rows.pop((w, dev), None); return self.send(200, {"ok": True})
            me = rows.get((w, dev))
            if not me or now - me["at"] > 120: return self.send(403, {"error": "forbidden"})
            want = "guest" if me["role"] == "host" else "host"
            peers = [{"deviceId": r["deviceId"], "role": r["role"], "displayName": r["deviceId"], "publicKey": r["publicKey"],
                      "endpoints": r["endpoints"], "ports": r["ports"]}
                     for (rw, d), r in rows.items() if rw == w and d != dev and r["role"] == want and now - r["at"] < 120]
            return self.send(200, {"peers": peers})

ThreadingHTTPServer((sys.argv[1], int(sys.argv[2])), H).serve_forever()
