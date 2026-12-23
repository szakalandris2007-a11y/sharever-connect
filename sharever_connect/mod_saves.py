"""Mods that keep their settings in a save of their own (20 Dec, ark-mod-settings-v1.json "modSave").

Awesome SpyGlass! writes ShooterGame/Saved/SaveGames/AwesomeSpyGlassServerSettingsV2.sav from the INI on its
first start, then ignores the INI: settings changed in the game live in that file. It is world state, but ARK
keeps it beside the server files, shared by every world on the install. So Connect:

- keeps a copy in the world's own folder (``mod-saves/``) after each confirmed save (``keep``);
- puts the world's copy back before the world starts, moving any other world's file aside, never deleting it
  (``put_back``);
- sends the world's copy with its save to the next host (``for_package`` / ``from_package``), inside the
  package's metadata, which Connect versions before this one ignore.
"""

import base64
import hashlib
import json
import logging
import time
from pathlib import Path, PurePosixPath

log = logging.getLogger("sharever_connect.mod_saves")

DESCRIPTOR = Path(__file__).resolve().parent / "assets" / "ark-mod-settings-v1.json"
STASH = "mod-saves"
OWNERS = "sharever-mod-saves.json"
MAX_BYTES = 96 * 1024          # each, raw: the package metadata stays far below its 256 KB limit
MAX_FILES = 4
_NAMES = None


def names():
    """The mod save file names Connect looks after (from the descriptor), e.g. {"AwesomeSpyGlassServerSettingsV2.sav"}."""
    global _NAMES
    if _NAMES is None:
        found = set()
        try:
            mods = json.loads(DESCRIPTOR.read_text(encoding="utf-8")).get("mods") or {}
        except (OSError, ValueError):
            mods = {}
        for mod in mods.values():
            path = PurePosixPath(str(((mod.get("modSave") or {}) if isinstance(mod, dict) else {}).get("file") or ""))
            if path.parent == PurePosixPath("ShooterGame/Saved/SaveGames") and plain(path.name):
                found.add(path.name)
        _NAMES = frozenset(found)
    return _NAMES


_OWNERS_OF = None


def owners():
    """The Workshop ids of the mods that keep data in a save of their own (the descriptor's "modSave")."""
    global _OWNERS_OF
    if _OWNERS_OF is None:
        try:
            mods = json.loads(DESCRIPTOR.read_text(encoding="utf-8")).get("mods") or {}
        except (OSError, ValueError):
            mods = {}
        _OWNERS_OF = frozenset(str(key) for key, mod in mods.items()
                               if isinstance(mod, dict) and isinstance(mod.get("modSave"), dict))
    return _OWNERS_OF


def plain(name):
    return (isinstance(name, str) and 0 < len(name) <= 80 and name.endswith(".sav")
            and all(ch.isalnum() or ch in "_-." for ch in name) and not name.startswith("."))


def live_folder(install):
    return Path(install) / "server" / "ShooterGame" / "Saved" / "SaveGames"


def stash_folder(world):
    return Path(world.directory) / STASH


def _owners(install):
    try:
        value = json.loads((live_folder(install) / OWNERS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in value.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(value, dict) else {}


def _write(path, data):
    from .ark_studio import _atomic
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic(path, data)


def _set_owner(install, name, key):
    owners = _owners(install)
    owners[name] = key
    _write(live_folder(install) / OWNERS, json.dumps(owners, sort_keys=True).encode("utf-8"))


def keep(world):
    """After a confirmed save: copy the live mod saves into the world's folder. Returns the names kept."""
    kept = []
    for name in sorted(names()):
        live = live_folder(world.install) / name
        try:
            data = live.read_bytes() if live.is_file() and live.stat().st_size <= MAX_BYTES else None
        except OSError:
            data = None
        if data is None:
            continue
        stash = stash_folder(world) / name
        try:
            if not stash.is_file() or stash.read_bytes() != data:
                _write(stash, data)
            _set_owner(world.install, name, world.key)
            kept.append(name)
        except OSError:
            log.warning("A mod’s own settings save couldn’t be kept with the world")
    return kept


def put_back(world, now=time.time):
    """Before a start: this world's mod saves go live. Another world's file is moved aside (that world keeps its
    own copy), never deleted. A file nobody claimed stays: it may hold this world's settings from before."""
    owners = _owners(world.install)
    for name in sorted(names()):
        live = live_folder(world.install) / name
        stash = stash_folder(world) / name
        owner = owners.get(name)
        try:
            mine = stash.read_bytes() if stash.is_file() else None
            there = live.read_bytes() if live.is_file() else None
        except OSError:
            log.warning("A mod’s own settings save couldn’t be checked before the start")
            continue
        if mine is None and (there is None or owner in (None, world.key)):
            continue
        if there is not None and there != mine:
            aside = Path(world.install) / "studio" / "mod-saves-replaced"
            aside.mkdir(parents=True, exist_ok=True)
            target = aside / f"{int(now())}-{(owner or 'unclaimed')[:32]}-{name}"
            _write(target, there)
            live.unlink()
            log.info("Moved another world’s mod settings save aside before the start")
        if mine is not None and there != mine:
            _write(live, mine)
        if mine is not None:
            _set_owner(world.install, name, world.key)
        elif owner is not None:
            owners_now = _owners(world.install)
            owners_now.pop(name, None)
            _write(live_folder(world.install) / OWNERS, json.dumps(owners_now, sort_keys=True).encode("utf-8"))


def for_package(world):
    """[{"name", "sha256", "data"}] from the world's folder, for its package's metadata."""
    out = []
    for name in sorted(names())[:MAX_FILES]:
        stash = stash_folder(world) / name
        try:
            data = stash.read_bytes() if stash.is_file() and stash.stat().st_size <= MAX_BYTES else None
        except OSError:
            data = None
        if data:
            out.append({"name": name, "sha256": hashlib.sha256(data).hexdigest(),
                        "data": base64.b64encode(data).decode("ascii")})
    return out


def clean(items):
    """A package's "modSaves", checked: ((name, bytes), ...) or None when absent or damaged."""
    if not isinstance(items, list) or not items or len(items) > MAX_FILES:
        return None
    out = []
    for item in items:
        if not isinstance(item, dict) or set(item) != {"name", "sha256", "data"} or not plain(item["name"]):
            return None
        try:
            data = base64.b64decode(item["data"], validate=True)
        except (ValueError, TypeError):
            return None
        if not 0 < len(data) <= MAX_BYTES or hashlib.sha256(data).hexdigest() != item["sha256"]:
            return None
        out.append((item["name"], data))
    if len({name.casefold() for name, _ in out}) != len(out):
        return None
    return tuple(out)


def from_package(world, items):
    """Store a package's mod saves in the world's folder; ``put_back`` makes them live at the next start."""
    for name, data in items or ():
        if name in names():
            _write(stash_folder(world) / name, data)
