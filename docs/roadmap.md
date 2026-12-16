# Sharever Connect roadmap

Status as of 2026-12-04. Each phase ships only when it has been proven on real
machines, not only in tests.

## Phase 1 — Local hosting (done)

Prepare, host and join an ARK: Survival Evolved world on this PC and on the LAN.

## Phase 2 — Router port forwarding (dropped)

Dropped on 2026-12-04. UPnP and manual port forwarding were built and tested
live on a Telekom Sagemcom router: the router silently kept stale UPnP
mappings that overrode correct manual rules, so a host at home stayed
unreachable from a mobile hotspot. Router setup is too much to ask of players.
The UPnP code was removed; it remains in git history (commits 225eb1e,
a610c5f, 71069fc).

## Phase 3 — Sharever Network (next, main path)

It must work for every player without router changes, so the relay is part of
the design from the start and a direct connection is only an optimization.

Sharever's own virtual LAN, so friends can play as if they were on the same
network without touching their routers. Built into Connect; no third-party
VPN (Hamachi, ZeroTier, Tailscale) is integrated or required.

Design goals:

- Encrypted WireGuard tunnels over the signed Wintun adapter, run by a small
  Windows service installed with Connect.
- sharever.app introduces the members of a world to each other; only members
  receive each other's keys.
- Direct connections through NAT (hole punching), with a Sharever relay as
  fallback.
- ARK's LAN server list works over the network. Fallback: Connect adds the
  world to the player's ARK favorites.
- Only the world's ARK ports are reachable over the virtual adapter, nothing
  else on the PC.
- The network exists only while a world runs.

It is developed as a separate package (`sharever_network`) with its own tests
and a command-line tool, so it can be built and proven on its own before
Connect uses it.

Milestones:

1. Prototype: two PCs over a WireGuard tunnel; prove the ARK LAN list.
2. Windows service, adapter firewall, `sharever_network` API.
3. Coordination on sharever.app (needs approval for web changes).
4. Hole punching, tested on several ISPs and a mobile network.
5. Relay server.
6. Connect integration ("Play over Sharever Network") and installer.
