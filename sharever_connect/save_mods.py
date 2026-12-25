"""Which mods a kept save was made with (22 Dec): a small sidecar next to each save copy and backup.

A save copy (world_saves snapshot folder) holds ``mods.json``; a website backup zip ``<name>.zip`` has
``<name>.mods.json`` beside it. Both are

    {"version": 1, "map": "TheIsland", "mods": [{"id": "731604991", "title": "Structures Plus",
                                                 "workshopVersion": "5309...", "enabled": true}, ...]}

in load order. They come from what the host really prepared and applied (studio/prepared-<world id>.json and
studio/applied.json), never from what was only wished for, and hold no paths or names of people. A save made
before this, or of a world without Studio mods, has no sidecar and shows nothing. Restoring never changes mods:
the difference is only told (difference_lines).
"""

import json
import logging
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

NAME = "mods.json"          # inside a snapshot folder
SUFFIX = ".mods.json"       # next to a backup zip: <stem>.mods.json
MAX_MODS = 256
MAX_BYTES = 64 * 1024
_ID = re.compile(r"[1-9][0-9]{0,19}")
_VERSION = re.compile(r"[0-9A-Za-z._-]{1,40}")
_MAP = re.compile(r"[A-Za-z0-9_]{1,64}")


@dataclass(frozen=True)
class Mod:
    id: str
    title: str | None
    version: str | None
    enabled: bool


@dataclass(frozen=True)
class ModSet:
    map: str | None
    mods: tuple    # (Mod, ...) in load order

    @property
    def enabled(self):
        return tuple(item for item in self.mods if item.enabled)


def _title(value):
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())[:60]
    return text or None


def _read_json(path, limit=8 * 1024**2):
    try:
        with Path(path).open("rb") as source:
            data = json.loads(source.read(limit))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _world_id(world):
    try:
        return str(uuid.UUID(hex=world.key))
    except (AttributeError, TypeError, ValueError):
        return None


def installed(world, *, titles=True):
    """The ModSet the host last prepared and applied for ``world``, or None (no Studio world, never prepared).
    ``titles``: read each mod's own name from its installed mod.info (blocking: a worker thread only)."""
    world_id = _world_id(world)
    if world_id is None or not getattr(world, "studio", False):
        return None
    state = Path(world.install) / "studio"
    receipt = _read_json(state / f"prepared-{world_id}.json")
    try:
        plan = receipt["plan"]
        order = [item for item in plan["order"] if isinstance(item, str) and _ID.fullmatch(item)]
        versions = {item["id"]: item.get("version") for item in receipt["mods"] if isinstance(item, dict)}
    except (KeyError, TypeError, AttributeError):
        return None
    # Mods listed for the world but turned off: only from the configuration this PC really applied.
    from .travel import applied_record
    applied = applied_record(world.install, world_id)
    listed = order
    try:
        if applied["plan"]["scope"][0] == world_id and applied["plan"]["order"] == plan["order"]:
            desired = [item for item in applied["desired"] if isinstance(item, str) and _ID.fullmatch(item)]
            if [item for item in desired if item in order] == order:
                listed = desired
    except (KeyError, TypeError, IndexError):
        pass
    name = None
    if titles:
        from .ark_studio import mod_name
        from .workshop_search import shown_title
        name = lambda number: shown_title(number, mod_name(world.install, number))   # noqa: E731
    mods = []
    for number in listed[:MAX_MODS]:
        version = versions.get(number) if number in order else None
        mods.append(Mod(number, name(number) if name else None,
                        version if isinstance(version, str) and _VERSION.fullmatch(version) else None,
                        number in order))
    found = plan.get("map") if isinstance(plan, dict) else None
    return ModSet(found if isinstance(found, str) and _MAP.fullmatch(found) else getattr(world, "map", None),
                  tuple(mods))


def from_package(world, mods):
    """The ModSet of a save that came from another host: the package's (id, version) pairs, all enabled. Titles
    from this PC's installed copies where it has them. None when the package didn't say."""
    if mods is None:
        return None
    from .ark_studio import mod_name
    out = []
    for number, version in tuple(mods)[:MAX_MODS]:
        number = str(number)
        if not _ID.fullmatch(number):
            continue
        out.append(Mod(number, mod_name(world.install, number),
                       version if isinstance(version, str) and _VERSION.fullmatch(version) else None, True))
    return ModSet(getattr(world, "map", None), tuple(out))


def to_json(modset):
    mods = []
    for item in modset.mods:
        entry = {"id": item.id}
        if item.title:
            entry["title"] = item.title
        if item.version:
            entry["workshopVersion"] = item.version
        entry["enabled"] = item.enabled
        mods.append(entry)
    return {"version": 1, **({"map": modset.map} if modset.map else {}), "mods": mods}


def parse(data):
    """A ModSet from a sidecar's dict, or None when it isn't one."""
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("mods"), list):
        return None
    found = data.get("map")
    mods = []
    for item in data["mods"][:MAX_MODS]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not _ID.fullmatch(item["id"]):
            return None
        version = item.get("workshopVersion")
        mods.append(Mod(item["id"], _title(item.get("title")),
                        version if isinstance(version, str) and _VERSION.fullmatch(version) else None,
                        item.get("enabled") is not False))
    return ModSet(found if isinstance(found, str) and _MAP.fullmatch(found) else None, tuple(mods))


def write(path, modset):
    """Write ``modset`` to ``path`` atomically: a .tmp beside it, flushed to disk, then one rename. A crash
    leaves either the whole old file, the whole new one, or none (a stale .tmp is swept at start)."""
    path = Path(path)
    data = json.dumps(to_json(modset), ensure_ascii=True, separators=(",", ":")).encode("ascii")
    staged = path.with_name(path.name + ".tmp")
    try:
        _write_staged(staged, data)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def _write_staged(staged, data):
    with staged.open("wb") as target:
        target.write(data)
        target.flush()
        os.fsync(target.fileno())


def read(path):
    """The ModSet in sidecar ``path``, or None (none there, or unreadable)."""
    return parse(_read_json(path, MAX_BYTES))


def keep(path, modset):
    """write(), but never failing the save or backup it goes with. True when written."""
    if modset is None:
        return False
    try:
        write(path, modset)
        return True
    except OSError as error:
        log.warning("The mods a save was made with couldn’t be noted: %s", type(error).__name__)
        return False


def for_backup(zip_path):
    """The sidecar path of a backup zip."""
    zip_path = Path(zip_path)
    return zip_path.with_name(zip_path.stem + SUFFIX)


# Words -----------------------------------------------------------------------------------------------------------
def name_of(item):
    """Its Workshop name, else the one noted with the save (older notes hold the mod's folder name)."""
    from .workshop_search import shown_title
    return shown_title(item.id, item.title) or f"Mod {item.id}"


def chip_text(modset):
    count = len(modset.enabled)
    return "No mods" if not count else f"{count} mod" + ("" if count == 1 else "s")


def _names(items, most=4):
    shown = ", ".join(name_of(item) for item in items[:most])
    return shown + (f" and {len(items) - most} more" if len(items) > most else "")


def difference_lines(saved, current):
    """Short lines on how the world's mods now differ from those ``saved`` was made with ([] when the same, or
    when either is unknown). Informs only: restoring never changes mods."""
    if saved is None or current is None:
        return []
    before = {item.id: item for item in saved.enabled}
    now = {item.id: item for item in current.enabled}
    gone = [item for item in saved.enabled if item.id not in now]
    added = [item for item in current.enabled if item.id not in before]
    moved = [item for item in saved.enabled if item.id in now and item.version and now[item.id].version
             and item.version != now[item.id].version]
    lines = []
    if gone:
        lines.append(f"This save used {len(gone)} mod{'' if len(gone) == 1 else 's'} that "
                     f"{'isn’t' if len(gone) == 1 else 'aren’t'} in the world now: {_names(gone)}")
    if moved:
        lines.append(f"{len(moved)} mod{' has' if len(moved) == 1 else 's have'} a different version now: "
                     f"{_names(moved)}")
    if added:
        lines.append(f"{len(added)} mod{' was' if len(added) == 1 else 's were'} added since: {_names(added)}")
    return lines
