"""Which of this PC's addresses answer a hosted world's Steam query (A2S_INFO)."""

import socket
from ipaddress import IPv4Address, IPv4Network

import psutil

from .ark_local_protocol import LOOPBACK, ObservationError, query_game

OK, UNREACHABLE, UNKNOWN = "ok", "unreachable", "unknown"
KINDS = ("loopback", "lan", "tailscale")
LAN_NETWORKS = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
TAILSCALE_NETWORK = IPv4Network("100.64.0.0/10")  # Tailscale assigns from the CGNAT range


def addresses():
    """{"lan": [...], "tailscale": [...]} for interfaces that are up. Link-local and loopback are skipped."""
    found = {"lan": set(), "tailscale": set()}
    try:
        stats = psutil.net_if_stats()
        interfaces = psutil.net_if_addrs()
    except (OSError, psutil.Error):
        return {kind: [] for kind in found}
    for name, entries in interfaces.items():
        if name not in stats or not stats[name].isup:
            continue
        for entry in entries:
            if entry.family != socket.AF_INET:
                continue
            try:
                address = IPv4Address(entry.address)
            except ValueError:
                continue
            if address in TAILSCALE_NETWORK:
                found["tailscale"].add(str(address))
            elif any(address in network for network in LAN_NETWORKS):
                found["lan"].add(str(address))
    return {kind: sorted(values) for kind, values in found.items()}


def _answers(host, port, session):
    try:
        reply = query_game(port, host, timeout=0.8)
    except (OSError, ObservationError):
        return False
    return reply.session.partition(" - (v")[0] == session


def reachability(query_port, session, *, loopback_ok=None, found=None):
    """{"loopback"|"lan"|"tailscale": "ok"|"unreachable"|"unknown"}.

    A kind is "ok" when at least one of its addresses answered with this world's
    session name, "unreachable" when none did, "unknown" when this PC has no such address.
    These checks run on this PC: they prove the server listens on the address,
    not that another computer's network can reach it.
    """
    found = addresses() if found is None else found
    result = {"loopback": OK if (loopback_ok if loopback_ok is not None
                                 else _answers(LOOPBACK, query_port, session)) else UNREACHABLE}
    for kind in ("lan", "tailscale"):
        hosts = found.get(kind) or []
        if not hosts:
            result[kind] = UNKNOWN
        else:
            result[kind] = OK if any(_answers(host, query_port, session) for host in hosts) else UNREACHABLE
    return result
