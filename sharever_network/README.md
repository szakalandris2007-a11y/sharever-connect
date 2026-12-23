# Sharever Network

Sharever's own virtual LAN for game worlds. Crew members' PCs join a private
encrypted network (10.77.0.0/16) so a world hosted on one PC appears in every
member's in-game **LAN** list, as if everyone sat in the same room.

## How it works

- **Tunnel:** WireGuard (embedded `wireguard-go`), one key pair per Windows user.
- **Adapter:** Wintun, shown in Windows as *Sharever Network*.
- **Addresses:** each member's address is derived from their public key (10.77.x.y), so no server is needed yet.
- **LAN discovery:** WireGuard drops broadcasts. `FanoutTUN` (netd/fanout.go) turns every
  broadcast this PC sends into the overlay (Steam's LAN browser queries 255.255.255.255:27015-27020)
  into one unicast copy per member, keeping the source address and port. The server answers
  the game directly, and the game lists the server under its Sharever Network address.
- **Connecting:** each side advertises its LAN addresses and its internet address (STUN).
  Both sides send WireGuard handshakes to each other at the same time, which opens the
  home routers (UDP hole punching). WireGuard then follows address changes on its own.
- **Firewall:** while running, one inbound rule allows overlay-to-overlay traffic and one allows
  the tunnel port for `sharever-netd.exe`. Both are removed on exit.

Connect uses the driverless mirror below: sharever.app introduces the members of a world to each other, and Sharever
Relay carries the tunnel where home routers can't be crossed directly.

## Two modes, one transport

| | `--mode mirror` (driverless, what Connect uses) | `--mode lan` (virtual adapter) |
| --- | --- | --- |
| Install | nothing, no administrator rights | Wintun driver, administrator |
| How the game sees the world | a mirror on the friend's own PC answers the LAN search and carries game traffic through the tunnel; the host forwards it to the world on 127.0.0.1 | a real 10.77.x.y network card; broadcasts are fanned out to members |
| Scope | only the shared world's ports | every program can use the overlay |

Both use the same WireGuard tunnel, hole punching and Sharever Relay.

Host PC: `sharever-netd up --mode mirror --share 7777,7778,27015`
Friend PC: `sharever-netd up --mode mirror --mirror <host 10.77.x.y> --ports 7777,7778,27015`

## Sharever Relay

`sharever-netd relay --listen :3478 --auth-key-file /path/auth.key` runs the fallback relay and a STUN responder
on a small Linux server. The key (hex, shared with sharever.app) is required: only members with a valid
sharever.app ticket may use the relay. Without it the relay refuses to start; `--insecure-open` runs it open
for local development only. `relay-deploy/install.sh` installs the key root-only and the service reads it
through systemd `LoadCredential`.
Members start with `--relay host:3478`. It only forwards already-encrypted WireGuard packets between
registered members (per-member rate limit). The lab test `MODE=symnat` proves it: a mobile-carrier style NAT
that blocks direct links still connects through the relay.

## Layout

| Path | Purpose |
| --- | --- |
| `netd/` | Go source of `sharever-netd` (tunnel, fan-out, STUN, codes, Windows adapter setup) |
| `tests/two_machines.sh` | Linux lab: two simulated PCs on one LAN (`MODE=lan`), each behind its own NAT router (`MODE=nat`), or behind a symmetric NAT with relay (`MODE=symnat`); `NETMODE=lan` or `mirror` |
| `windows/` | Start script and Wintun download with signature check |

## Build

```
cd netd
go test ./...
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o ../dist/sharever-netd.exe .
```

## Try it on two Windows PCs

1. Copy `sharever-netd.exe`, `Start-Sharever-Network.cmd` and `Setup-Wintun.ps1` into one folder on each PC.
2. Double-click `Start-Sharever-Network.cmd` and accept the administrator prompt. The first start downloads `wintun.dll`.
3. Each PC prints a code starting with `SHN1.`. Paste the other PC's code, press Enter twice.
4. Wait for `Connected to ...`.
5. Without ARK: run `sharever-netd test-server` on one PC and `sharever-netd probe` on the other.
6. With ARK: start the world on the host, then **Join ARK → LAN** on the other PC.

If a home router blocks the direct link, forward UDP 51888 to the host PC and start with
`Start-Sharever-Network.cmd --public <public IP>:51888`.

## Control API for Connect (`serve` mode)

`sharever-netd serve [--name NAME]` is the background mode Connect starts. It needs no
administrator rights (driverless mirror), keeps one tunnel for the whole process life and is driven
over `http://127.0.0.1:47771`. Requests with an `Origin` header are refused (no web page can use it).
Control calls need `Authorization: Bearer <token>`; the token is in `api-token` next to `identity.json`
(`%APPDATA%\Sharever\Network`), readable only by the Windows user.

| Call | Token | Purpose |
|---|---|---|
| `GET /v1/status` | yes | state, session, members with path (direct/relay), ping, loss, rating, warnings |
| `GET /v1/identity` | yes | `publicKey`, overlay `address`, current `endpoints` (LAN + public via relay STUN, refreshed every 25 s) |
| `PUT /v1/session` | yes | add or update one world: `{worldId, role: host\|guest, ports (host), portMap? (guest), tag?, peers[]}` |
| `DELETE /v1/session[?worldId=…]` | yes | leave one world (or all): removes its peers and stops its share/mirror, ports are freed |
| `POST /v1/transfers/offer` | yes | `{worldId, path}` → `{sha256, size}`: members of that world may now download the file |
| `POST /v1/transfers/fetch` | yes | `{worldId, from, sha256, size, destPath}`: download (resumes, sha256-checked); `from="*"` = any member offering it |
| `DELETE /v1/transfers/{sha256}` | yes | withdraw an offer or cancel a download |

With `serve --transfer-root <folder>` (Connect passes its save-copy folder), `path` and `destPath` must be
inside that folder, and no link or junction below it is followed.

Up to 4 worlds run at once, e.g. hosting your own world while visiting a friend's. A friend who is in
two of them is one tunnel peer listed with both `worlds`. Status has `sessions[]` (one per world) and,
for compatibility, `session` = the newest one.

Flow in Connect, every ~30 s while a world is open:
1. `GET /v1/identity` → sharever.app `POST /api/public/connect/v1/network/announce` (device token).
2. sharever.app `POST .../network/peers` → `PUT /v1/session` with those peers (idempotent: peers
   that stay keep their link, new ones are added, missing ones removed).
3. On leave: `DELETE /v1/session` and `.../network/leave`.

Peer objects are exactly what `network/peers` returns (`deviceId, displayName, role, publicKey, endpoints, ports`).
Warnings: `relay`, `high_ping` (≥150 ms), `very_high_ping` (≥250 ms), `packet_loss` (≥15 %), `unstable`
(jitter ≥80 ms). Rating: `good`, `ok`, `poor`, `unknown`. `session.gameTraffic`: `on`, `waiting_for_host`, `error`
(with `error`, e.g. a port already in use; it retries every second).

`PUT /v1/session` may carry `relayTicket` (from sharever.app's peers answer); netd sends it to the relay, which
then forwards only between members of the same world. `status.relayRejected` = the relay refused (no/expired ticket).

Links: candidates are tried in turn (public, LAN, relay). A link that came up on the relay keeps probing the
friend's direct endpoints every 10 s and switches to direct when one answers; if a switched direct path goes
quiet for 15 s it falls back to the relay. Guest mirrors without a `portMap` move aside from ports this PC
hosts on and from `serve --reserve-ports 7777,7778,27015` (game ports → +10000, query port stays in
27015–27020 for the LAN list); `sessions[].localPorts` shows the ports actually used.

File transfer (world handover, backup copies): TCP inside the tunnel on port 47780, content-addressed by
sha256, only between members sharing the offer's world. Over the relay it is paced to 12 Mbit/s so game
traffic keeps its share (relay limit 20 Mbit/s per member); direct paths run at full speed.
Transfers show in `status.transfers[]` (`direction, state, bytes, size, error, served`).

Lab: `tests/serve_lab.sh` (MODE=nat or symnat) plays Connect and sharever.app against two NATed PCs and a relay.

## Python package for Connect (`sharever_network`)

```python
from sharever_network import NetworkSupervisor, HttpBackend

net = NetworkSupervisor(HttpBackend("https://sharever.app", get_device_token), name=display_name)
net.start(world_id, "host", ports=[7777, 7778, 27015])   # world is Live (never pass the RCON port)
net.start(world_id, "guest", port_map="17777=7777,17778=7778,27016=27015")  # Join; port_map only if this PC also hosts
net.offer_file(world_id, path)          # -> {"sha256", "size"}; members of the world may download it
net.fetch_file(world_id, None, sha, size, dest_dir)  # -> dest_dir/<sha>; None = from any member holding it
net.cancel_transfer(sha)
net.joinable_worlds()                    # crew worlds from sharever.app (blocking, run off the UI thread)
net.status()   # netd /v1/status + "supervisor": {state, worlds[], worldId/role (newest), error, backendError, restarts, pid}
net.stop(world_id)  # leave one world (e.g. the visit); the others keep running
net.stop()     # leave every world: DELETE session, network/leave, netd stopped
net.close()    # Connect exits (also registered with atexit)
```

- `start`/`status` never block on the network; one daemon thread does the work. `on_change` callback fires on state changes.
- netd runs without a console window, is bound to a Windows job object (dies with Connect, even on a crash),
  restarts with backoff (1 s … 30 s), moves to the next UDP port (51888…51897) if one is taken, and adopts a
  netd left over from an earlier run when its token still works. Log: `netd.log` in the network folder.
- Cycle: host every 10 s (new friends appear fast), guest every 10 s until connected, then 30 s.
  A sharever.app outage keeps the current friends connected; `backendError` shows `network`, `forbidden`, `rate_limited`, …
- Exe lookup: `SHAREVER_NETD_EXE`, else `INSTALLDIR\network\sharever-netd.exe` when frozen, else `sharever_network/bin/`
  (dev build: `cd sharever_network/netd && go build -o ../bin/sharever-netd.exe .`).
- `NetworkSupervisor(..., reserved_ports=(7777, 7778, 27015))` on a PC that can host: visits never take those ports.
- Relay tickets from sharever.app are passed to netd automatically.
- `backend` can be any object with `announce/peers/leave` (e.g. one built on Connect's own agent API client).
- Tests: `python -m unittest` from the repo root picks up `sharever_network/tests/py` (fake netd process + fake site);
  `PYROOT=<dir containing sharever_network> tests/supervisor_lab.sh` runs the real netd across two NATs (Linux, root).

## Packaging notes

- Firewall (set up by Connect with one administrator prompt, never by the MSI): one inbound rule, program `[INSTALLDIR]network\sharever-netd.exe`, protocol UDP, any local
  and remote port, all profiles (Domain, Private, Public), action allow, name "Sharever Network". No TCP rule and no
  outbound rule are needed. Friends' PCs are often on the Public profile, so Private-only is not enough.
- Files netd writes, per Windows user, in `%APPDATA%\Sharever\Network\`: `identity.json` (key pair: this PC's
  identity on the network), `api-token`, `netd.log`, `netd.log.1`. Uninstall can remove the whole folder.
  (`lan` mode only, not used by Connect: Windows firewall rules named "Sharever Network", removed on exit.)

## Third-party components

- wireguard-go (MIT), golang.org/x/* (BSD-3-Clause), gVisor (Apache-2.0), downloaded Wintun (prebuilt-binaries license, redistributable unmodified with an application).
