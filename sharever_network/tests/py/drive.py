"""Plays Connect in the lab: runs NetworkSupervisor with the real netd until stdin closes."""
import json, logging, sys, time
from sharever_network import HttpBackend, NetworkSupervisor
logging.basicConfig(level=logging.INFO)
netd, home, device, role, relay, site = sys.argv[1:7]
s = NetworkSupervisor(HttpBackend(site, lambda: device), name=device, exe=netd, home=home, relay=relay)
s.start("11111111-1111-1111-1111-111111111111", role, ports=[7777, 7778, 27015] if role == "host" else [])
for line in sys.stdin:
    cmd = line.strip()
    if cmd == "status":
        print(json.dumps(s.status()), flush=True)
    elif cmd.startswith("host "):          # host <world> <port,port>
        _, w, ports = cmd.split()
        s.start(w, "host", ports=[int(p) for p in ports.split(",")]); print("ok", flush=True)
    elif cmd.startswith("visit "):         # visit <world> <portMap>
        _, w, pm = cmd.split()
        s.start(w, "guest", port_map=pm); print("ok", flush=True)
    elif cmd.startswith("leave "):
        print("left" if s.stop(cmd.split()[1]) else "leave-timeout", flush=True)
    elif cmd.startswith("offer "):         # offer <world> <path>
        _, w, path = cmd.split()
        print(json.dumps(s.offer_file(w, path)), flush=True)
    elif cmd.startswith("fetch "):         # fetch <world> <from> <sha> <size> <dir>
        _, w, frm, sha, size, d = cmd.split()
        print(s.fetch_file(w, frm, sha, int(size), d), flush=True)
    elif cmd == "quit":
        break
    elif cmd == "stop":
        print("stopped" if s.stop() else "stop-timeout", flush=True)
s.close()
print("closed", flush=True)
