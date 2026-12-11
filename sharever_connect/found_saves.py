"""Saves of sharever.app worlds found on this PC that Connect no longer knows about.

After Connect was removed and installed again (0.4.8: the laptop and TEST2), or after a PC was
removed on sharever.app, a world's save can still sit in the ARK server's Saved folder, in the folder
Connect made for it (``Sharever-<world id>``, with Connect's ``sharever-world.json`` marker), while
sharever.app no longer knows that this PC holds it. Connect finds those folders, so the player can
continue the world from that save. Nothing here repacks, moves or changes a save: the start that
follows loads the folder as it is.
"""

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

SLOT = re.compile(r"Sharever-([0-9a-f]{32})")
MARKER = "sharever-world.json"


def scan(install, known=()):
    """{world id: {"key", "map", "savedAt" (ISO), "size"}} for each world folder with a map save in
    ``install``'s Saved folder whose key isn't in ``known`` (the worlds Connect already keeps)."""
    if install is None:
        return {}
    saved = Path(install) / "server" / "ShooterGame" / "Saved"
    found = {}
    try:
        folders = list(saved.iterdir())
    except OSError:
        return {}
    known = set(known)
    for folder in folders:
        match = SLOT.fullmatch(folder.name)
        if match is None or match[1] in known or not folder.is_dir() or folder.is_symlink():
            continue
        try:
            marker = json.loads((folder / MARKER).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(marker, dict) or marker.get("id") != match[1] or not isinstance(marker.get("map"), str):
            continue
        save = folder / f"{marker['map']}.ark"
        try:
            info = save.stat()
            size = sum(path.stat().st_size for path in folder.iterdir() if path.is_file())
        except OSError:
            continue
        if info.st_size <= 0:
            continue
        found[str(uuid.UUID(hex=match[1]))] = {
            "key": match[1], "map": marker["map"], "size": size,
            "savedAt": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(),
        }
    return found


def describe(found, now=None):
    """"from Dec 9, 09:28 · 34 MB" for the card."""
    when = ""
    try:
        moment = datetime.fromisoformat(found["savedAt"]).astimezone()
        today = datetime.fromtimestamp(now).astimezone().date() if now is not None else datetime.now().date()
        when = (f"from today, {moment:%H:%M}" if moment.date() == today
                else f"from {moment:%b} {moment.day}, {moment:%H:%M}")
    except (KeyError, TypeError, ValueError):
        pass
    size = found.get("size") or 0
    amount = f"{size / 1024**3:.1f} GB" if size >= 1024**3 else f"{max(1, round(size / 1024**2))} MB"
    return " · ".join(part for part in (when, amount) if part)
