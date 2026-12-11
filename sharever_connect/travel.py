"""What travels with a save besides its files (0.4.8): the mod versions and the ARK server build it ran with.

The host packs both into the package (world_handoff, "mods" and "serverBuild"). The PC that continues the
world keeps them next to its server files (``studio/travelled-<world id>.json``) when the save arrives:

- a save made with a newer server build than this PC has asks for a server update before the next start
  (``studio/server-update.json``, honoured by world.prepare);
- mods whose Workshop version differs from the one the save was made with are named on the start card
  and in the world's history, so a change after a takeover is never silent.
"""

import json
import logging
import os
from pathlib import Path

log = logging.getLogger("sharever_connect.travel")

MAX_MODS = 256
UPDATE = "server-update.json"


def _state(install):
    return Path(install) / "studio"


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(path.name + ".tmp")
    staged.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    os.replace(staged, path)


def _read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clean_mods(items):
    """[{"id": int, "version": str}] from a prepared receipt or a package, or None when unreadable."""
    if not isinstance(items, (list, tuple)):
        return None
    out = []
    for item in items[:MAX_MODS]:
        if isinstance(item, dict):
            number, version = item.get("id"), item.get("version")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            number, version = item
        else:
            return None
        if type(number) is not int or not 0 < number < 2**63 or not isinstance(version, str) or len(version) > 40:
            return None
        out.append({"id": number, "version": version})
    return out


def world_mods(install, world_id):
    """The mods (id, Workshop version) this PC last prepared for ``world_id``, or None."""
    record = _read(_state(install) / f"prepared-{str(world_id).lower()}.json")
    return clean_mods(record.get("mods")) if record is not None else None


def _number(build):
    return int(build) if isinstance(build, str) and build.isdigit() else None


def arrived(install, package, *, local_build=None):
    """A save of ``package`` is this PC's now: keep what travelled with it, and ask for a server update when
    it was made with a newer build than this PC's server files."""
    try:
        state = _state(install)
        mods = [{"id": number, "version": version} for number, version in (package.mods or ())]
        _write(state / f"travelled-{package.world_id}.json",
               {"serverBuild": package.server_build, "mods": mods if package.mods is not None else None,
                "hostEpoch": package.host_epoch, "seq": package.seq, "sha256": package.sha256,
                "files": [[name, size, digest] for name, size, digest, _ in package.files]})
        wanted, here = _number(package.server_build), _number(local_build)
        if wanted is not None and here is not None and wanted > here:
            current = _read(state / UPDATE)
            if current is None or (_number(current.get("build")) or 0) < wanted:
                _write(state / UPDATE, {"build": package.server_build})
    except OSError:
        log.warning("What travelled with a save couldn’t be kept")


def update_wanted(install, *, current):
    """The server build a save needs when it is newer than ``current``, else None (and the request goes)."""
    path = _state(install) / UPDATE
    record = _read(path)
    wanted = _number(record.get("build")) if record is not None else None
    if wanted is None:
        return None
    here = _number(current)
    if here is not None and here >= wanted:
        path.unlink(missing_ok=True)
        return None
    return record["build"]


def changed_mods(install, world_id, mods):
    """Ids of ``mods`` (as prepared now) whose version differs from the one the arrived save was made with."""
    record = _read(_state(install) / f"travelled-{str(world_id).lower()}.json")
    travelled = clean_mods(record.get("mods")) if record is not None else None
    now = clean_mods(mods)
    if not travelled or now is None:
        return []
    before = {item["id"]: item["version"] for item in travelled}
    return [item["id"] for item in now if item["id"] in before and before[item["id"]] != item["version"]]


def prove(world):
    """Right before the first start after a save arrived (inside the install lock): the world's files must be
    exactly that save's. Logged to the world's history either way. True when proven, False when there is
    nothing to prove (the world never travelled, or it has run here since); PrepareError when they differ."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from . import world_handoff
    from .preparation_io import PrepareError

    if getattr(world, "managed_epoch", None) is not None:
        return False
    world_id = __import__("uuid").UUID(hex=world.key)
    record = _read(_state(world.install) / f"travelled-{world_id}.json")
    files = record.get("files") if record is not None else None
    if not isinstance(files, list) or not files:
        return False
    try:
        expected = SimpleNamespace(files=tuple((str(name), int(size), str(digest), 0) for name, size, digest in files))
    except (TypeError, ValueError):
        return False
    ok = world_handoff.holds(world, expected)
    history = Path(world.install) / "worlds" / world.key / "history.jsonl"
    try:
        with history.open("a", encoding="utf-8") as log_file:
            log_file.write(json.dumps({"event": "pre-start-proof", "ok": ok, "sha256": record.get("sha256"),
                                       "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")},
                                      separators=(",", ":")) + "\n")
    except OSError:
        log.warning("The pre-start check couldn’t be written to the world’s history")
    if not ok:
        raise PrepareError("The save in place isn’t the one Connect checked. Nothing was started: press Start "
                           "again so Connect brings the latest save in once more.")
    return True
