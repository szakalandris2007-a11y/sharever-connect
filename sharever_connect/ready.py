"""The ready-ticket: this PC is ready to host a crew world right now (0.4.8 two-phase takeover).

"Get ready to host" (views.ready_host) does everything a takeover needs that doesn't need the host
role: find the latest save, copy it here, verify it, put it in place, and check the server files, the
mods, the password and this PC. When every step passed it writes a ticket::

    studio/ready-<world id>.json
    {"version": 1, "worldId", "sha256", "epoch", "revision", "mods": {id: version}, "savedAt", "at"}

The row then says "Ready to host ✓ · save from 22:14", and Start only claims the host and lets
sharever.app's prepare, apply and start run: the prepare finds the mods checked minutes ago
(``fresh_mods``) and doesn't ask Steam again.

A ticket goes stale when sharever.app lists a newer save, the world's settings revision changed, or
the mods were checked more than ``FRESH_SECONDS`` ago. A stale ticket is only ignored: Start then
does every check itself, as before.
"""

import json
import re
import time
from datetime import datetime
from pathlib import Path

FRESH_SECONDS = 30 * 60
NO_TICKET = "Not checked yet"
NEW_SAVE = "There’s a newer save"
NEW_SETTINGS = "The world’s settings changed"
OLD_CHECK = "Checked over 30 minutes ago"

_SHA = re.compile(r"[a-f0-9]{64}")
_MOD = re.compile(r"[1-9][0-9]{0,19}")
_WORLD = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def ticket_path(install, world_id):
    return Path(install) / "studio" / f"ready-{str(world_id).lower()}.json"


def write_ticket(install, world_id, *, sha256, epoch, revision, mods, saved_at, now=None):
    from .ark_worlds import write_record

    path = ticket_path(install, world_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_record(path, {"version": 1, "worldId": str(world_id).lower(), "sha256": sha256, "epoch": epoch,
                        "revision": revision, "mods": dict(mods or {}),
                        "savedAt": saved_at if isinstance(saved_at, str) else None,
                        "at": time.time() if now is None else now})


def clear_ticket(install, world_id):
    try:
        ticket_path(install, world_id).unlink(missing_ok=True)
    except OSError:
        pass


def read_ticket(install, world_id):
    """The world's ticket, or None (none, unreadable, or not this world's)."""
    try:
        data = json.loads(ticket_path(install, world_id).read_bytes()[:64 * 1024])
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("worldId") != str(world_id).lower():
        return None
    sha, mods = data.get("sha256"), data.get("mods")
    if ((sha is not None and not (isinstance(sha, str) and _SHA.fullmatch(sha)))
            or not isinstance(mods, dict) or len(mods) > 64
            or not all(isinstance(k, str) and _MOD.fullmatch(k) and isinstance(v, str) and 0 < len(v) <= 40
                       for k, v in mods.items())
            or type(data.get("at")) not in (int, float)
            or (data.get("epoch") is not None and type(data.get("epoch")) is not int)
            or (data.get("revision") is not None and type(data.get("revision")) is not int)):
        return None
    return data


def stale_reason(ticket, *, latest_sha=None, revision=None, now=None):
    """Why the ticket can't be used now, or None while it's fresh."""
    now = time.time() if now is None else now
    if ticket is None:
        return NO_TICKET
    if latest_sha and ticket.get("sha256") != str(latest_sha).lower():
        return NEW_SAVE
    if revision is not None and ticket.get("revision") is not None and ticket["revision"] != revision:
        return NEW_SETTINGS
    if not 0 <= now - ticket["at"] < FRESH_SECONDS:
        return OLD_CHECK
    return None


def fresh_mods(install, world_id, now=None):
    """{mod id: version} the ticket checked less than FRESH_SECONDS ago, else {}."""
    ticket = read_ticket(install, world_id)
    if ticket is None or stale_reason(ticket, now=now) is not None:
        return {}
    return dict(ticket["mods"])


def _local(saved_at):
    moment = datetime.fromisoformat(saved_at.replace("Z", "+00:00")).astimezone()
    return moment.year, moment.month, moment.day, moment.hour, moment.minute


def ready_text(ticket, local=_local):
    """"Ready to host ✓ · save from 22:14" for the row."""
    when = ticket.get("savedAt") if ticket else None
    if isinstance(when, str):
        try:
            _, _, _, hour, minute = local(when)
            return f"Ready to host ✓ · save from {hour:02d}:{minute:02d}"
        except (ValueError, TypeError, OverflowError):
            pass
    return "Ready to host ✓"
