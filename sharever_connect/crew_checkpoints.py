"""Crew checkpoints (contract 2.14, docs/server-change-crew-checkpoints.md): while a web world runs here with Crash
protection on, its newest good save goes to the crew PCs every 30 minutes as a checkpoint. It is never the world's
final save. When the host PC dies, the crew can continue from it with Clear and start here.

All of it is switched on only by sharever.app: a site that speaks 2.14 or newer (CHECKPOINT_SITE_MINOR), to which
the heartbeat advertises crewCheckpoints. With an older site nothing changes. This module holds the switch and
reads the optional ``checkpoint`` field sharever.app lists a world with.
"""

import logging
import re
from datetime import datetime

from .device_protocol import CHECKPOINT_SITE_MINOR

log = logging.getLogger("sharever_connect.crew_checkpoints")

MAX_SEQ = 2**53 - 1


def enabled(device):
    """True when sharever.app takes crew checkpoints: it speaks 2.14+ and the heartbeat advertised them."""
    try:
        minor = getattr(device, "site_minor", 0)
        return (getattr(device, "crew_checkpoints", False) is True and type(minor) is int
                and minor >= CHECKPOINT_SITE_MINOR)
    except Exception:   # noqa: BLE001 - a switch never breaks anything
        return False


def _when(value):
    """An ISO time with a zone as epoch seconds, or None."""
    if not isinstance(value, str) or not 1 <= len(value) <= 40:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.timestamp() if parsed.tzinfo is not None else None


def read(world):
    """The world's newest crew checkpoint as sharever.app lists it: {"seq", "savedAt" (epoch seconds), and
    "hostLastSeenAt", "hostDeviceId", "sizeBytes", "sha256", "hostEpoch" only when sent and valid}, or None.
    Never invents a field."""
    info = world.get("checkpoint") if isinstance(world, dict) else None
    if not isinstance(info, dict):
        return None
    seq, saved = info.get("seq"), _when(info.get("savedAt"))
    if type(seq) is not int or not 1 <= seq <= MAX_SEQ or saved is None:
        return None
    out = {"seq": seq, "savedAt": saved}
    seen = _when(info.get("hostLastSeenAt"))
    if seen is not None and seen >= saved:
        out["hostLastSeenAt"] = seen
    host = info.get("hostDeviceId")
    if isinstance(host, str) and 1 <= len(host) <= 64:
        out["hostDeviceId"] = host
    size = info.get("sizeBytes")
    if type(size) is int and 1 <= size <= 68719476736:
        out["sizeBytes"] = size
    sha = info.get("sha256")   # which package it is, so a stale checkpoint kept here is never taken for it
    if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha):
        out["sha256"] = sha
    epoch = info.get("hostEpoch")
    if type(epoch) is int and 1 <= epoch <= MAX_SEQ:
        out["hostEpoch"] = epoch
    return out


def line(info):
    """"Last checkpoint: 14:30, 25 minutes before the host went quiet." in local time; what isn't known is left
    out. "" without a checkpoint."""
    if not info:
        return ""
    text = "Last checkpoint: " + datetime.fromtimestamp(info["savedAt"]).strftime("%H:%M")
    seen = info.get("hostLastSeenAt")
    if seen is not None:
        minutes = int((seen - info["savedAt"]) // 60)
        if minutes < 1:
            text += ", just before the host went quiet"
        else:
            text += f", {minutes} minute{'s' if minutes != 1 else ''} before the host went quiet"
    return text + "."
