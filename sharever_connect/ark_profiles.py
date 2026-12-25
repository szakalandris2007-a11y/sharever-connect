"""ARK settings and mod profiles (plan M1, 20 Dec): import, review, a library and the sharever.world file.

One engine for every source. A ZIP, a Game.ini or GameUserSettings.ini, pasted INI text, an ActiveMods line,
Workshop IDs or links, and sharever.world files v1 to v3 all become one ``Profile``:
- the map;
- the mods in load order;
- the general settings Sharever's catalog knows, as text exactly as read;
- the HarvestResourceItemAmountClassMultipliers rows;
- the sections of mods that the mod settings files describe (mod_descriptor);
- any other INI line, kept as text;
- what was left out, and why.

The review screen shows a profile in groups against what the world has now, and ``apply`` takes the groups the
player keeps. Lines Connect reads are never rewritten unless the player changes them: a line keeps the form it
was read in (1 stays 1, True stays True), and the descriptor's write.* form is used only for a new line.

Sharever's server is the one source of a world's INI. Mod sections, resource rows and other lines need its
iniOverrides fields, which only exist once its next release is published (server_features). Until then they
stay in the profile, and ``outgoing`` sends none of them.
"""

import io
import json
import logging
import os
import re
import zipfile
import zlib
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile

from .ark_catalog import SECRETS, catalog, same_value, typed_value
from .ini_safety import is_secret, whole_lines
from .ark_studio_config import Ini, SAFE_INI_SIZE, typed_names
from .mod_descriptor import (ModField, ModInfo, described, games_section, line_infos, section_infos,   # noqa: F401
                             section_name)
from .mod_lines import edited, switch_shows, written   # noqa: F401 - read from here by the views and tests

log = logging.getLogger("sharever_connect.ark_profiles")

ASSETS = Path(__file__).resolve().parent / "assets"
GROUPS_ASSET = ASSETS / "ark-profile-groups-v1.json"

FORMAT = "sharever.world"
VERSION = 3
SUFFIX = ".sharever.world"
KINDS = {"mods": "Mod list", "settings": "Settings profile", "world": "World profile"}
MOD_LIMIT = 200
LINE_LIMIT = 5000               # INI lines a profile keeps as text (mod sections, resources, others)
ZIP_LIMIT = 8 * 1024 ** 2
ZIP_MEMBERS = 64
ZIP_TEXT_LIMIT = 8 * 1024 ** 2   # what a ZIP's INIs and ModID text files may unpack to, all together
NAME_LIMIT = 60
GUS, GAME = "GameUserSettings.ini", "Game.ini"
GAME_SECTION = "/script/shootergame.shootergamemode"
SERVER_SECTION = "ServerSettings"
RESOURCES = "HarvestResourceItemAmountClassMultipliers"
UNTAMEABLE = "PreventDinoTameClassNames"
GATED = "Saved in your profile. The world gets them once Sharever can store them."
MOD_ID = re.compile(r"(?<![0-9])([0-9]{5,12})(?![0-9])")
LINK_ID = re.compile(r"[?&]id=([0-9]{5,12})")
INI_LINE = re.compile(r"^\s*(\[[^\]\r\n]+\]|[+\-.!]?[A-Za-z_][\w.\[\]]*\s*=)", re.MULTILINE)
# Kept by the host PC, never by a profile: ports, names, paths, passwords and mod switches the host sets itself.
HOST_KEYS = frozenset((
    "serveradminpassword", "serverpassword", "spectatorpassword", "rconenabled", "rconport", "port", "queryport",
    "peerport", "multihome", "serverport", "beaconport", "listenport", "altsavedirectoryname",
    "savedirectoryoverride", "configsubdir", "sessionname", "gameport", "gamemodids", "mapmodid",
    "totalconversionmod", "modids",
))


class ImportProblem(ValueError):
    """Why a file or paste can't be read, in words for the player."""


@dataclass(frozen=True)
class Profile:
    kind: str = "world"                 # "mods", "settings" or "world"
    name: str = ""
    map_id: str = ""
    settings: tuple = ()                # ((catalog key, text), ...) in the order read
    mods: tuple = ()                    # ((workshop id, label, enabled), ...) in load order
    resources: tuple = ()               # (text of each HarvestResourceItemAmountClassMultipliers row, ...)
    sections: tuple = ()                # ((mod section, ((key, text), ...)), ...)
    other: tuple = ()                   # ((file, section, key, text), ...) lines with no form in Sharever
    left_out: tuple = ()                # ((what, why), ...)
    source: str = ""                    # what it came from, for the review's title

    @property
    def values(self):
        return dict(self.settings)

    def section(self, name):
        return dict(next((pairs for section, pairs in self.sections if section.casefold() == name.casefold()), ()))

    def empty(self):
        return not (self.map_id or self.settings or self.mods or self.resources or self.sections or self.other)

    def counts(self):
        return {"mods": len(self.mods), "settings": len(self.settings), "resources": len(self.resources),
                "sections": len(self.sections), "fields": sum(len(pairs) for _section, pairs in self.sections),
                "other": len(self.other)}


# The mods Connect knows (mod_descriptor) -----------------------------------------------------------
def mod_infos():
    """{its own section (casefolded): ModInfo} of every mod the mod settings files describe. A mod without a
    section of its own, or with one that another mod has too, is there under its Workshop number."""
    found = {}
    for info in described().values():
        key = info.section.casefold()
        found[key if key and key not in found else info.workshop_id] = info
    return found


def mod_name(workshop_id):
    info = described().get(workshop_id)
    return info.name if info is not None else ""


def field_changed(field, text):
    """Whether a mod field's value counts as Changed: only where the source's default may be the baseline."""
    from .mod_lines import shown
    if not field.baseline or field.default is None:
        return False
    if field.type == "bool":
        return switch_shows(field, text) != ((not field.default) if field.invert else bool(field.default))
    default = field.default
    return shown(field, text) != (tuple(default) if isinstance(default, list) else default)


def field_words(field, text):
    """What a mod's line has, in words: "On", "30 seconds", a choice's label."""
    from .mod_lines import shown
    if field.type == "bool":
        return "On" if switch_shows(field, text) else "Off"
    if field.type == "choice":
        value = shown(field, text)
        return next((name for choice, name in field.choices if choice == value), text)
    return text + (f" {field.unit}" if field.unit else "")


# Reading ----------------------------------------------------------------------------------------
def workshop_ids(text):
    """Workshop IDs in order, once each, from IDs, links, an ActiveMods line or a list."""
    found = []
    for match in re.finditer(r"[?&]id=([0-9]{5,12})|(?<![0-9])([0-9]{5,12})(?![0-9])", str(text or "")[:200_000]):
        mod_id = match.group(1) or match.group(2)
        if mod_id not in found:
            found.append(mod_id)
    return found[:MOD_LIMIT]


def _decode(data):
    if isinstance(data, str):
        return data
    if len(data) > SAFE_INI_SIZE:
        raise ImportProblem("That file is too big for a settings file.")
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\x00" not in text:
            return text
    raise ImportProblem("That file isn’t text Connect can read.")


def read(name, data):
    """A Profile from a file (``name`` is its file name) or a paste (``name`` ""), or raises ImportProblem."""
    name = PurePosixPath(str(name or "").replace("\\", "/")).name
    raw = data if isinstance(data, (bytes, bytearray)) else str(data or "").encode("utf-8")
    if bytes(raw[:4]) == b"PK\x03\x04":
        try:
            return read_zip(name, bytes(raw))
        except ImportProblem:
            raise
        except (zipfile.BadZipFile, zlib.error, EOFError, ValueError, NotImplementedError, RuntimeError,
                OSError) as error:
            # A damaged, password-protected or unusual ZIP: read safely, it only says it can't be opened.
            raise ImportProblem("That ZIP can’t be opened.") from error
    text = _decode(bytes(raw) if not isinstance(data, str) else data)
    stripped = text.strip()
    if not stripped:
        raise ImportProblem("There’s nothing to import yet.")
    if stripped.startswith("{"):
        return read_world_file(stripped, name)
    if INI_LINE.search(stripped):
        return read_ini(text, file_name=name, source=name or "Pasted text")
    ids = workshop_ids(stripped)
    if ids:
        return Profile(kind="mods", mods=tuple((mod_id, mod_name(mod_id), True) for mod_id in ids),
                       source=name or "Workshop IDs")
    raise ImportProblem("Connect couldn’t find settings or Workshop mods in that.")


def read_zip(name, data):
    if len(data) > ZIP_LIMIT:
        raise ImportProblem("That ZIP is too big. Pick the folder’s Game.ini and GameUserSettings.ini instead.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        members = archive.infolist()
    except (zipfile.BadZipFile, ValueError) as error:
        raise ImportProblem("That ZIP can’t be opened.") from error
    if len(members) > ZIP_MEMBERS * 8:
        raise ImportProblem("That ZIP holds too many files.")
    wanted, id_files = {}, []
    for member in members:
        base = PurePosixPath(member.filename.replace("\\", "/")).name
        if member.is_dir() or not base:
            continue
        if base.casefold() in (GUS.casefold(), GAME.casefold()) or base.casefold().endswith(SUFFIX):
            if member.file_size > SAFE_INI_SIZE:
                raise ImportProblem(f"{base} in that ZIP is too big.")
            wanted.setdefault(base.casefold(), member)   # the first of each name (a server folder has one)
        elif wanted_name(base) == "ids" and member.file_size <= SAFE_INI_SIZE and len(id_files) < ZIP_MEMBERS:
            id_files.append(member)   # a ModID text file: its mods, where no ActiveMods line names them
    world = next((m for key, m in wanted.items() if key.endswith(SUFFIX)), None)
    # Only these are unpacked, each at most its stated size (zipfile stops there): their sizes together are
    # capped, or 64 ModID files of 2 MB each would fill memory from a small ZIP.
    opened = [world] if world is not None else \
        [wanted[key] for key in (GUS.casefold(), GAME.casefold()) if key in wanted] + id_files
    if sum(member.file_size for member in opened) > ZIP_TEXT_LIMIT:
        raise ImportProblem("The files in that ZIP are too big together. Pick the folder’s Game.ini and "
                            "GameUserSettings.ini instead.")
    if world is not None:
        return replace(read_world_file(_decode(archive.read(world)), name), source=name or "ZIP")
    texts = [_decode(archive.read(wanted[key])) for key in (GUS.casefold(), GAME.casefold()) if key in wanted]
    names = [base for base in (GUS, GAME) if base.casefold() in wanted]
    profile = None
    for file_name, text in zip(names, texts):
        part = read_ini(text, file_name=file_name, source=name or "ZIP")
        profile = part if profile is None else merge(profile, part)
    for member in id_files:
        ids = workshop_ids(_decode(archive.read(member)))
        if ids:
            part = Profile(kind="mods", mods=tuple((mod_id, mod_name(mod_id), True) for mod_id in ids),
                           source=name or "ZIP")
            profile = part if profile is None else merge(profile, part)
    if profile is None:
        raise ImportProblem("That ZIP has no Game.ini or GameUserSettings.ini.")
    return profile


def _file_for(section, file_name=""):
    if file_name.casefold() in (GUS.casefold(), GAME.casefold()):
        return GUS if file_name.casefold() == GUS.casefold() else GAME
    return GAME if section.casefold() == GAME_SECTION else GUS


def read_ini(text, file_name="", source=""):
    """A Profile from INI text: either file, both pasted together, or only an ActiveMods line."""
    current = catalog()
    known = {(item.section.casefold(), item.key.casefold()): item for item in current.settings.values()}
    by_key = {item.key.casefold(): item for item in current.settings.values()}
    settings, mods, resources, sections, other, left = {}, [], [], {}, [], []
    lines = 0
    for line in Ini(text).lines:
        if line.key is None:
            continue
        lines += 1
        if lines > LINE_LIMIT * 2:
            left.append(("The rest of the file", f"Connect reads up to {LINE_LIMIT * 2} lines."))
            break
        key = line.key.strip()
        plain = key.lstrip("+-.!").strip()
        fold = plain.casefold()
        value = line.value.strip()
        section = line.section or ""
        if fold == "activemods":
            mods.extend(mod_id for mod_id in workshop_ids(value) if mod_id not in mods)
            continue
        if fold in HOST_KEYS or plain in SECRETS or fold.endswith("url") or "password" in fold \
                or is_secret(plain, value):
            left.append((plain, "The host PC keeps this itself."))
            continue
        if re.search(r"https?://", value, re.IGNORECASE):
            left.append((plain, "Web addresses aren’t allowed in a world’s settings."))
            continue
        if fold == RESOURCES.casefold():
            resources.append(value)
            continue
        # A mod's own section: in GameUserSettings.ini unless the mod has it in Game.ini (there its lines are
        # kept with the other lines, which know their file).
        if section_infos(section, GAME) and (not section_infos(section) or file_name.casefold() == GAME.casefold()):
            other.append((GAME, section, key, value))
            continue
        if section_infos(section):
            sections.setdefault(section_name(GUS, section), []).append((plain, value))
            continue
        item = known.get((section.casefold(), fold)) or (by_key.get(fold) if not section else None)
        if item is not None and item.on_form and key == plain:
            settings[item.key] = value                      # the last of repeated lines wins, as in the game
            continue
        if item is not None and not section:                # a list's line pasted without its header
            section = item.section
        other.append((_file_for(section, file_name), section, key, value))
    if len(other) > LINE_LIMIT:
        left.append((f"{len(other) - LINE_LIMIT} other lines", f"A profile keeps up to {LINE_LIMIT} lines."))
        other = other[:LINE_LIMIT]
    profile = Profile(
        kind="world" if settings or sections or resources or other else "mods",
        settings=tuple(settings.items()), mods=tuple((mod_id, mod_name(mod_id), True) for mod_id in mods[:MOD_LIMIT]),
        resources=tuple(resources[:LINE_LIMIT]), sections=tuple((name, tuple(pairs)) for name, pairs in sections.items()),
        other=tuple(other), left_out=tuple(left), source=source)
    if profile.empty():
        raise ImportProblem("Connect found no ARK settings or mods in that.")
    return profile


def read_world_file(text, name=""):
    """A Profile from a sharever.world file, versions 1 to 3 (the site exports v1 and v2)."""
    try:
        doc = json.loads(text)
    except ValueError as error:
        raise ImportProblem("That file isn’t a sharever world file.") from error
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or doc.get("game") not in ("ark_se", None):
        raise ImportProblem("That isn’t a sharever world file.")
    version = doc.get("version")
    if version not in (1, 2, 3):
        raise ImportProblem("That sharever world file is from a newer Sharever. Update Connect, then try again.")
    kind = doc.get("kind") if version == 3 and doc.get("kind") in KINDS else "world"
    from .ark_worlds import MAPS
    map_id = doc.get("mapId") if doc.get("mapId") in MAPS else ""
    if kind == "world" and version < 3 and not map_id:
        raise ImportProblem("That sharever world file names a map Connect doesn’t know.")
    left = []
    settings, lists = [], []
    known = {key.casefold(): key for key in catalog().settings}
    for key, value in (doc.get("settings") or {}).items() if isinstance(doc.get("settings"), dict) else ():
        real = known.get(str(key).casefold())
        if real is None:
            left.append((str(key)[:60], "Sharever doesn’t know this setting yet."))
            continue
        if str(real) in SECRETS:
            left.append((real, "The host PC keeps this itself."))
            continue
        if real == UNTAMEABLE:   # one value up to 0.5.4, a line per creature since
            item = catalog().settings[real]
            lists.extend((item.file, item.section, real, f'"{class_name}"') for class_name in typed_names(value))
            continue
        if not catalog().settings[real].on_form:   # engram points per level and other lists: never one value
            left.append((real, "It is a list of lines, not one value."))
            continue
        text_value = ("True" if value else "False") if isinstance(value, bool) else str(value)
        settings.append((real, text_value))
    mods = []
    for item in doc.get("mods") or () if isinstance(doc.get("mods"), list) else ():
        if isinstance(item, dict) and isinstance(item.get("id"), str) and re.fullmatch(r"[0-9]{5,12}", item["id"]):
            if all(mod_id != item["id"] for mod_id, _label, _on in mods):
                mods.append((item["id"], str(item.get("label") or mod_name(item["id"]))[:80],
                             item.get("enabled") is not False))
        else:
            left.append(("A mod entry", "It has no valid Workshop ID."))
    profile = Profile(kind=kind, name=str(doc.get("name") or "")[:NAME_LIMIT], map_id=map_id,
                      settings=tuple(settings), mods=tuple(mods[:MOD_LIMIT]), other=tuple(lists),
                      source=name or "sharever world file")
    lines = [str(doc.get("iniOverrides") or ""), str(doc.get("gameIniOverrides") or "") if version >= 2 else ""]
    for file_name, text_part in zip((GUS, GAME), lines):
        if text_part.strip():
            try:
                part = read_ini(text_part, file_name=file_name)
            except ImportProblem:
                continue
            profile = merge(profile, replace(part, mods=()))
    # The file says what it is: merging its INI texts made a settings file with a mod's section a world profile
    # without mods, and using that emptied a world's mod list (24 Dec).
    return replace(profile, kind=kind, left_out=tuple(left) + profile.left_out)


def merge(first, second):
    """Both parts of one import (a ZIP's two files): the second adds to the first."""
    settings = dict(first.settings)
    settings.update(second.settings)
    mods = list(first.mods) + [mod for mod in second.mods if all(mod[0] != m[0] for m in first.mods)]
    sections = dict(first.sections)
    for name, pairs in second.sections:
        sections[name] = tuple(sections.get(name, ())) + tuple(pairs)
    kind = "world" if settings or sections or first.resources or second.resources else first.kind
    return Profile(kind=kind, name=first.name or second.name, map_id=first.map_id or second.map_id,
                   settings=tuple(settings.items()), mods=tuple(mods[:MOD_LIMIT]),
                   resources=first.resources + second.resources, sections=tuple(sections.items()),
                   other=first.other + second.other, left_out=first.left_out + second.left_out,
                   source=first.source or second.source)


# Several files, a folder (plan build26) -----------------------------------------------------------
FOLDER_FILES = 4000             # files a folder import looks at before it stops
FOLDER_DEPTH = 8
PARTS_LIMIT = 12                # files one import reads
MOD_IDS_FILE = re.compile(r"(mod[\s_-]*ids?|active[\s_-]*mods)", re.IGNORECASE)


def wanted_name(base):
    """What a file is to an import by its name: "gus", "game", "world", "ids" (a ModID text file) or ""."""
    fold = str(base or "").casefold()
    if fold == GUS.casefold():
        return "gus"
    if fold == GAME.casefold():
        return "game"
    if fold.endswith(SUFFIX):
        return "world"
    if fold.endswith(".txt") and MOD_IDS_FILE.search(fold):
        return "ids"
    return ""


def read_parts(parts, source=""):
    """One Profile from several files given as (name, bytes or text): a ZIP, GameUserSettings.ini, Game.ini,
    other INI files and ModID text files, in any order. GameUserSettings.ini is read first, so its ActiveMods
    line gives the load order; a ModID file only adds mods it doesn't name. Raises ImportProblem."""
    parts = [(PurePosixPath(str(name or "").replace("\\", "/")).name, data) for name, data in parts]
    if not parts:
        raise ImportProblem("There’s nothing to import yet.")
    if len(parts) > PARTS_LIMIT:
        raise ImportProblem(f"Pick up to {PARTS_LIMIT} files at once.")
    rank = {"world": 0, "gus": 1, "game": 2, "": 3, "ids": 4}
    parts.sort(key=lambda part: rank[wanted_name(part[0])])
    profile, problem = None, None
    for name, data in parts:
        try:
            part = read(name, data)
        except ImportProblem as error:
            if len(parts) == 1 or wanted_name(name) in ("gus", "game", "world"):
                raise
            problem = problem or error      # a stray text file beside the INIs doesn't stop the import
            continue
        profile = part if profile is None else merge(profile, part)
    if profile is None:
        raise problem or ImportProblem("Connect found no ARK settings or mods in that.")
    names = [name for name, _data in parts if name]
    return replace(profile, source=source or (names[0] if len(names) == 1 else " + ".join(names[:3]) +
                                              (f" and {len(names) - 3} more" if len(names) > 3 else "")))


def folder_files(folder):
    """The files of ``folder`` an import reads, at any depth: the first GameUserSettings.ini, Game.ini and
    sharever.world file (the shallowest) and every ModID text file, never more than FOLDER_FILES looked at."""
    folder = Path(folder)
    found, seen, level = {}, 0, [folder]
    for _depth in range(FOLDER_DEPTH):
        deeper = []
        for place in level:
            try:
                entries = sorted(os.scandir(place), key=lambda entry: entry.name.casefold())
            except OSError:
                continue
            for entry in entries:
                seen += 1
                if seen > FOLDER_FILES:
                    break
                try:
                    if entry.is_dir(follow_symlinks=False):
                        deeper.append(entry.path)
                        continue
                    what = wanted_name(entry.name) if entry.is_file(follow_symlinks=False) else ""
                except OSError:
                    continue
                if what == "ids":
                    found.setdefault("ids", []).append(Path(entry.path))
                elif what:
                    found.setdefault(what, Path(entry.path))
        if seen > FOLDER_FILES or not deeper:
            break
        level = deeper
    paths = [found[key] for key in ("world", "gus", "game") if key in found]
    return paths + list(found.get("ids", ()))[:PARTS_LIMIT - len(paths)]


def read_paths(paths):
    """One Profile from what the player picked on disk: a ZIP, a folder, or one or more INI and text files.
    Blocking (a folder is walked): call it off the UI thread. Raises ImportProblem; OSError is said in words."""
    paths = [Path(path) for path in paths]
    if not paths:
        raise ImportProblem("There’s nothing to import yet.")
    source = ""
    try:
        if len(paths) == 1 and paths[0].is_dir():
            source = paths[0].name or str(paths[0])
            paths = folder_files(paths[0])
            if not paths:
                raise ImportProblem("That folder has no Game.ini, GameUserSettings.ini or ModID file.")
        parts, total = [], 0
        for path in paths[:PARTS_LIMIT + 1]:
            size = path.stat().st_size
            if size > ZIP_LIMIT or (path.suffix.casefold() != ".zip" and size > SAFE_INI_SIZE):
                raise ImportProblem(f"{path.name} is too big for a settings file.")
            total += size
            if total > ZIP_LIMIT * 2:
                raise ImportProblem("Those files are too big together.")
            parts.append((path.name, path.read_bytes()))
    except OSError as error:
        raise ImportProblem("Connect couldn’t read that. Check that the files still exist.") from error
    return read_parts(parts, source)


def section_values(text, section):
    """{key: text} of ``section`` in INI ``text`` (the last of repeated keys, as the game reads them)."""
    found, inside = {}, False
    for line in whole_lines(str(text or "")):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped[1:-1].strip().casefold() == section.casefold()
        elif inside and "=" in stripped and not stripped.startswith((";", "#")):
            key, value = stripped.split("=", 1)
            found[key.strip()] = value.strip()
    return found


def changed_values(before, after):
    """The keys of ``after`` ({key: text}) whose value isn't ``before``'s: what a form really changed. A save
    writes only these (``with_section``), so a key the form never touched keeps every line it has: a key that
    repeats (List=x, List=y) stays a list, and a key the form doesn't know stays as it is."""
    return {key: value for key, value in after.items() if key not in before or before[key] != value}


def with_section(text, section, values):
    """INI ``text`` with ``section`` holding ``values`` ({key: text}): a line that exists keeps its place (its
    value changes), a new key goes to the section's end, and a section that isn't there yet goes to the text's
    end. A key of ``values`` that is there more than once keeps one line, where its last copy was: the game and
    ``section_values`` read the last, so a value written into the first copy would never count. Nothing else in
    the text changes, so pass only the keys that changed (``changed_values``): every other key keeps all its
    lines."""
    return edited(text, {(section, key): value for key, value in values.items()})


def without_key(text, section, key):
    """INI ``text`` without ``key`` in ``section`` (every line of it); nothing else changes."""
    return edited(text, {(section, key): None})


# Review -----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Row:
    key: str
    label: str
    value: str                          # what the import has, in words
    now: str                            # what the world has now, in words ("" when it has nothing)
    differs: bool                       # the import changes this
    changed: bool                       # differs from the game's default (the Changed dot)


@dataclass(frozen=True)
class Group:
    key: str                            # "map", "mods", "general:Progress", "resources", "section:<name>", "other"
    title: str
    icon: str
    rows: tuple
    summary: str
    gated: bool = False                 # needs Sharever's server to store INI lines
    note: str = ""                      # a mod's in-game note, shown where its fields are


@lru_cache(maxsize=1)
def review_groups_asset():
    try:
        return json.loads(GROUPS_ASSET.read_text(encoding="utf-8"))["groups"]
    except (OSError, ValueError, KeyError):
        return [{"name": "Settings", "icon": "gear", "categories": []}]


def general_group(setting):
    """The review group of a catalog setting: Progress, Farming, Breeding, Players or World."""
    groups = review_groups_asset()
    for group in groups:
        if setting.key in group.get("keys", ()):
            return group["name"]
    for group in groups:
        if setting.category in group.get("categories", ()):
            return group["name"]
    return groups[-1]["name"]


def setting_changed(setting, text):
    """The Changed dot: a value away from the game's default; where the catalog has no default, any value."""
    if setting.default is None:
        return True
    return not same_value(text, setting.default, setting.type)


def setting_words(setting, text):
    if setting.type == "boolean":
        return "On" if str(text).strip().casefold() in ("true", "1", "yes", "on") else "Off"
    return str(text)


def resource_words(count):
    return f"{count} resource" + ("" if count == 1 else "s")


def review(imported, current=None):
    """The import's groups against ``current`` (what the world or draft has now)."""
    current = current or Profile()
    groups = []
    from .ark_worlds import MAPS
    if imported.map_id:
        now = MAPS.get(current.map_id, ("",))[0]
        name = MAPS.get(imported.map_id, (imported.map_id,))[0]
        groups.append(Group("map", "Map", "globe", (Row("map", "Map", name, now, imported.map_id != current.map_id,
                                                        False),), name))
    if imported.mods:
        rows = []
        now_ids = [mod_id for mod_id, _label, _on in current.mods]
        for index, (mod_id, label, on) in enumerate(imported.mods):
            rows.append(Row(mod_id, label or mod_name(mod_id) or f"Workshop mod {mod_id}",
                            f"{index + 1}." + ("" if on else " (off)"), "In your list" if mod_id in now_ids else "",
                            mod_id not in now_ids, False))
        used = sum(1 for _id, _label, on in imported.mods if on)
        groups.append(Group("mods", "Mods", "puzzle", tuple(rows), f"{used} mod" + ("" if used == 1 else "s") +
                            " in load order"))
    current_values = current.values
    settings = catalog().settings
    by_group = {}
    for key, text in imported.settings:
        setting = settings[key]
        now = current_values.get(key)
        differs = now is None and setting_changed(setting, text) or now is not None and \
            not same_value(text, now, setting.type)
        by_group.setdefault(general_group(setting), []).append(
            Row(key, setting.label, setting_words(setting, text), setting_words(setting, now) if now is not None
                else "", differs, setting_changed(setting, text)))
    for group in review_groups_asset():
        rows = by_group.get(group["name"])
        if rows:
            changed = sum(1 for row in rows if row.changed)
            groups.append(Group(f"general:{group['name']}", group["name"], group.get("icon", "gear"), tuple(rows),
                                f"{len(rows)} setting" + ("" if len(rows) == 1 else "s") +
                                (f" · {changed} changed" if changed else "")))
    if imported.resources:
        rows = tuple(Row(f"resource:{i}", row_class_name(text), text, "", text not in current.resources, True)
                     for i, text in enumerate(imported.resources))
        groups.append(Group("resources", "Resources", "leaf", rows,
                            f"Harvest amounts · {resource_words(len(rows))}", gated=True))
    game_lines, rest = _by_game_section(imported.other)
    now_game = dict(_by_game_section(current.other)[0])
    for prefix, file_name, found, held in (("section", GUS, imported.sections, current.section),
                                           ("gamesection", GAME, game_lines, lambda name: dict(now_game.get(name, ())))):
        for name, pairs in found:
            infos = section_infos(name, file_name)
            info = infos[0] if infos else None
            fields = {f.key.casefold(): f for one in infos for f in one.fields
                      if (f.file, f.section.casefold()) == (file_name, name.casefold())}
            now = held(name)
            rows = []
            for key, text in pairs:
                item = fields.get(key.casefold())
                rows.append(Row(key, item.label if item else key, field_words(item, text) if item else text,
                                now.get(key, ""), now.get(key) != text, field_changed(item, text) if item else True))
            groups.append(Group(f"{prefix}:{name}", " and ".join(one.name for one in infos) or name, "puzzle",
                                tuple(rows), f"{len(rows)} mod setting" + ("" if len(rows) == 1 else "s"), gated=True,
                                note=info.in_game_note if info else ""))
    if rest:
        rows = tuple(Row(f"other:{i}", key, text, "", True, True) for i, (_f, _s, key, text) in enumerate(rest))
        groups.append(Group("other", "Other INI lines", "file", rows,
                            f"{len(rows)} line" + ("" if len(rows) == 1 else "s") + " Sharever has no switch for",
                            gated=True))
    return groups


def row_class_name(text):
    match = re.search(r'ClassName\s*=\s*"?([^",)]+)', str(text))
    name = match.group(1) if match else str(text)[:40]
    name = re.sub(r"^PrimalItemResource_|_C$", "", name.rsplit(".", 1)[-1])
    return name or "Resource"


def apply(current, imported, keep):
    """``current`` with the groups in ``keep`` (their keys) taken from ``imported``. One engine for every
    profile: a kept group replaces what the world has in that part; nothing else changes."""
    result = current
    if "map" in keep and imported.map_id:
        result = replace(result, map_id=imported.map_id)
    if "mods" in keep and imported.mods:
        result = replace(result, mods=imported.mods)
    values = dict(result.settings)
    for key, text in imported.settings:
        if f"general:{general_group(catalog().settings[key])}" in keep:
            values[key] = text
    result = replace(result, settings=tuple(values.items()))
    if "resources" in keep and imported.resources:
        result = replace(result, resources=imported.resources)
    sections = dict(result.sections)
    for name, pairs in imported.sections:
        if f"section:{name}" in keep:
            sections[name] = pairs
    result = replace(result, sections=tuple(sections.items()))
    game_lines, rest = _by_game_section(imported.other)
    for name, pairs in game_lines:
        if f"gamesection:{name}" in keep:   # in place of the section's lines, as with sections above
            result = replace(result, other=tuple(
                line for line in result.other if (line[0], line[1].casefold()) != (GAME, name.casefold()))
                + tuple((GAME, name, key, text) for key, text in pairs))
    if "other" in keep and rest:
        seen = set(result.other)
        result = replace(result, other=result.other + tuple(line for line in rest if line not in seen))
    return result


def _by_game_section(other):
    """(((section, ((key, text), ...)), ...), the rest) of a profile's other lines: first those in a Game.ini
    section of a mod Connect knows."""
    found, rest = {}, []
    for line in other:
        file_name, section, key, text = line
        if file_name == GAME and section_infos(section, GAME):
            found.setdefault(section_name(GAME, section), []).append((key, text))
        else:
            rest.append(line)
    return tuple((name, tuple(pairs)) for name, pairs in found.items()), tuple(rest)


def with_changes(profile, changes):
    """``profile`` with what a mod's form changed ({(file, section, key): text, or None to take the line out}). A
    line that is there keeps its place and its key's spelling, and never becomes two."""
    sections = [(name, list(pairs)) for name, pairs in profile.sections]
    other = list(profile.other)

    def put(rows, matches, line, value, spelled):
        places = [index for index, row in enumerate(rows) if matches(row)]
        if value is None:
            rows[:] = [row for index, row in enumerate(rows) if index not in places]
        elif places:
            rows[places[-1]] = spelled(rows[places[-1]])
            rows[:] = [row for index, row in enumerate(rows) if index not in places[:-1]]
        else:
            rows.append(line)

    for (file_name, section, key), value in changes.items():
        pairs = next((held for name, held in sections if name.casefold() == section.casefold()), None)
        if file_name == GUS and (pairs is not None or not games_section(file_name, section)):
            if pairs is None:
                pairs = []
                sections.append((section_name(file_name, section), pairs))
            put(pairs, lambda row: row[0].casefold() == key.casefold(), (key, value), value,
                lambda row: (row[0], value))
        else:
            put(other, lambda row: (row[0], row[1].casefold(), row[2].casefold()) ==
                (file_name, section.casefold(), key.casefold()), (file_name, section, key, value), value,
                lambda row: (*row[:3], value))
    return replace(profile, sections=tuple((name, tuple(pairs)) for name, pairs in sections if pairs),
                   other=tuple(other))


def set_field(profile, section, field, value):
    """``profile`` with one mod field set from the form; an existing line keeps its form and place."""
    pairs = list(dict(profile.sections).get(section, ()))
    for index, (key, text) in enumerate(pairs):
        if key.casefold() == field.key.casefold():
            pairs[index] = (key, written(field, value, text))
            break
    else:
        pairs.append((field.key, written(field, value)))
    sections = dict(profile.sections)
    sections[section] = tuple(pairs)
    return replace(profile, sections=tuple(sections.items()))


# Writing ----------------------------------------------------------------------------------------
def section_lines(profile):
    """{file: [(section, line text), ...]}: the profile's INI lines, in the order read."""
    out = {GUS: [], GAME: []}
    if profile.mods:
        out[GUS].append((SERVER_SECTION, "ActiveMods=" + ",".join(m for m, _l, on in profile.mods if on)))
    settings = catalog().settings
    for key, text in profile.settings:
        item = settings[key]
        if not item.on_form:   # a list of lines is never written as one value
            continue
        out[item.file if item.file in out else GUS].append((item.section, f"{key}={text}"))
    for text in profile.resources:
        out[GAME].append((GAME_SECTION, f"{RESOURCES}={text}"))
    for name, pairs in profile.sections:
        for key, text in pairs:
            out[GUS].append((name, f"{key}={text}"))
    for file_name, section, key, text in profile.other:
        out[file_name if file_name in out else GUS].append((section, f"{key}={text}"))
    return out


def ini_text(profile, file_name):
    """One file's lines grouped under their sections, read-only (View as INI)."""
    parts, last = [], None
    order = []
    grouped = {}
    for section, line in section_lines(profile)[file_name]:
        if section not in grouped:
            grouped[section] = []
            order.append(section)
        grouped[section].append(line)
    for section in order:
        if parts:
            parts.append("")
        if section:
            parts.append(f"[{section}]")
        parts.extend(grouped[section])
    del last
    return "\n".join(parts) + ("\n" if parts else "")


def overrides(profile):
    """(iniOverrides, gameIniOverrides): the INI lines a world's server fields would hold (no ActiveMods and
    no catalog settings: those travel as settings and mods)."""
    texts = []
    for file_name in (GUS, GAME):
        rest = replace(profile, mods=(), settings=())
        texts.append(ini_text(rest, file_name))
    return tuple(texts)


def shared_parts(profile, kind):
    """What a profile shared on sharever.app carries (modlists/save): (mods, ini, game_ini, map_id). Its INI texts
    hold every setting it has as lines (the server's settings are ini, gameIni and mapId only); a settings profile
    carries no mods and no map, a mod list no settings."""
    mods = tuple(profile.mods[:MOD_LIMIT]) if kind != "settings" else ()
    if kind == "mods":
        return mods, None, None, None
    rest = replace(profile, mods=())
    map_id = profile.map_id if kind == "world" and profile.map_id else None
    return mods, ini_text(rest, GUS), ini_text(rest, GAME), map_id


def typed(profile):
    """(typed settings, {key: why left out}) as sharever.app wants them."""
    current = catalog()
    values, problems = {}, {}
    for key, text in profile.settings:
        try:
            values[key] = typed_value(current.settings[key], text)
        except ValueError as error:
            problems[key] = str(error)
    return values, problems


def export(profile, kind=None, name=None):
    """A sharever.world v3 document (dict). Never carries credentials: they are never read in."""
    kind = kind or profile.kind
    values, _problems = typed(profile)
    gus, game = overrides(profile)
    doc = {"format": FORMAT, "version": VERSION, "game": "ark_se", "catalogVersion": catalog().version,
           "kind": kind, "name": (name or profile.name or KINDS[kind])[:NAME_LIMIT]}
    if kind == "world" and profile.map_id:
        doc["mapId"] = profile.map_id
    doc["settings"] = values if kind != "mods" else {}
    doc["iniOverrides"] = gus if kind != "mods" else ""
    doc["gameIniOverrides"] = game if kind != "mods" else ""
    doc["mods"] = [{"id": mod_id, "label": label[:80], "enabled": bool(on)} for mod_id, label, on in profile.mods] \
        if kind != "settings" else []
    doc["launch"] = {"branch": "public", "flags": []}
    return doc


def outgoing(profile, features_available):
    """What may go to the server now: (typed settings, mods, iniOverrides, gameIniOverrides, held). Until the
    server can store INI lines, mod sections, resources and other lines stay in the profile (held True)."""
    values, _problems = typed(profile)
    from .parity import mod_entry   # always with a label: the site refuses a mod without one
    mods = [mod_entry(mod_id, label, on) for mod_id, label, on in profile.mods]
    lines = bool(profile.resources or profile.sections or profile.other)
    if not features_available:
        return values, mods, None, None, lines
    gus, game = overrides(profile)
    return values, mods, gus, game, False


# The library ------------------------------------------------------------------------------------
class Library:
    """Profiles saved on this PC, one sharever.world v3 file each, in Connect's state folder."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def entries(self):
        """[(path, Profile)], newest first; a file that can't be read is skipped."""
        found = []
        try:
            paths = sorted(self.folder.glob("*" + SUFFIX), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            return []
        for path in paths[:200]:
            try:
                profile = read_world_file(path.read_text(encoding="utf-8"), path.name)
            except (OSError, ImportProblem):
                continue
            found.append((path, profile))
        return found

    def save(self, profile, kind, name):
        name = " ".join(str(name or "").split())[:NAME_LIMIT] or KINDS[kind]
        self.folder.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip().replace(" ", "-")[:40] or "profile"
        path = self.folder / f"{stem}{SUFFIX}"
        number = 2
        while path.exists():
            path = self.folder / f"{stem}-{number}{SUFFIX}"
            number += 1
        write_file(path, export(profile, kind, name))
        return path

    def delete(self, path):
        path = Path(path)
        if path.parent == self.folder and path.name.endswith(SUFFIX):
            path.unlink(missing_ok=True)


def write_file(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp") as handle:
        json.dump(doc, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
        staged = Path(handle.name)
    try:
        os.replace(staged, path)
    except OSError:
        staged.unlink(missing_ok=True)
        raise
