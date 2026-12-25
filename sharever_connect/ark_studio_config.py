"""Typed Connect v2.2 ARK Studio inputs and lossless two-file INI merging."""

import codecs
import json
import math
import os
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .preparation_io import PrepareError

CATALOG = json.loads((Path(__file__).parent / "assets/ark-studio-v2.json").read_text(encoding="utf-8-sig"))
SETTINGS = {item["key"].casefold(): item for item in CATALOG["settings"]}
FLAGS = {flag.casefold(): flag for flag in CATALOG["launchFlags"]}
MAP_IDS = {item["id"] for item in CATALOG["maps"]}
FILES = ("GameUserSettings.ini", "Game.ini")
MOD_ID = re.compile(r"[0-9]{5,12}", re.ASCII)
SAFE_INI_SIZE = 2 * 1024**2
_PROTECTED = frozenset((
    "serveradminpassword", "serverpassword", "spectatorpassword", "rconenabled", "rconport",
    "port", "queryport", "peerport", "multihome", "serverport", "beaconport", "listenport",
    "altsavedirectoryname", "savedirectoryoverride", "configsubdir", "sessionname", "gameport",
    "gamemodids", "mapmodid", "totalconversionmod", "modids",
))
_MODS = ("serversettings", "activemods")
# Repeated keys whose line order is their meaning: OverridePlayerLevelEngramPoints is one line per player level
# (the first line is level 1), LevelExperienceRampOverrides is players first, tames second. The incoming lines
# replace the PC's as a whole, in order; they are never merged line by line.
_ENGRAM = "overrideplayerlevelengrampoints"
_ORDERED = frozenset((_ENGRAM, "levelexperiencerampoverrides"))
ENGRAM_LINES, ENGRAM_MOST = 200, 999
_VERSION = ("/script/shootergame.shootergameusersettings", "version")


class CatalogVersionMismatch(PrepareError):
    pass


class SettingsRefused(PrepareError):
    """A world's own INI lines can't be applied, in words its owner can read (and act on) as they are."""


ENGRAM_REFUSED = "Engram points per level: use up to 200 lines of whole numbers from 0 to 999 in Game.ini."


# Repeated rows can't be told apart from the player's own once they were edited: Connect stops instead of guessing.
CHANGED_ROWS = ("The {key} lines in {file} on this PC were changed outside Connect, so the world didn’t start. To "
                "keep your changes, copy those lines somewhere. Then delete every {key} line from the file and "
                "press Start.")


def _reject(message):
    raise PrepareError(message)


def _keys(value, required, optional=()):
    return isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional)


@dataclass(frozen=True)
class Scope:
    world_id: str
    revision: int
    epoch: int

    def __post_init__(self):
        try:
            canonical = str(uuid.UUID(self.world_id))
        except (ValueError, TypeError, AttributeError):
            _reject("The Studio world identifier is invalid.")
        if (canonical != self.world_id or type(self.revision) is not int or type(self.epoch) is not int
                or not 1 <= self.revision <= 2**53-1 or not 1 <= self.epoch <= 2**53-1):
            _reject("The Studio world version or host epoch is invalid.")

    @property
    def values(self):
        return [self.world_id, self.revision, self.epoch]


@dataclass(frozen=True)
class Preparation:
    scope: Scope
    map_id: str
    branch: str
    active_mods: tuple[str, ...]

    @classmethod
    def parse(cls, scope, data):
        if not _keys(data, ("game", "mapId", "branch", "mods", "hostEpoch")):
            _reject("Invalid Studio preparation payload.")
        _identity(scope, data)
        mods = _ids(data["mods"])
        if data["branch"] not in CATALOG["allowedBranches"]:
            _reject("Only the verified ARK public branch can be prepared.")
        return cls(scope, data["mapId"], data["branch"], mods)


@dataclass(frozen=True)
class Configuration:
    preparation: Preparation
    desired_ids: tuple[str, ...]
    flags: tuple[str, ...]
    documents: tuple[str, str]

    @classmethod
    def parse(cls, scope, data):
        required = ("game", "mapId", "settings", "iniOverrides", "gameIniOverrides", "mods",
                    "activeMods", "launch", "catalogVersion", "hostEpoch")
        if not _keys(data, required):
            _reject("Invalid Studio configuration payload.")
        if type(data["catalogVersion"]) is not int or data["catalogVersion"] != CATALOG["catalogVersion"]:
            raise CatalogVersionMismatch("The Studio configuration catalog version is unsupported.")
        _identity(scope, data)
        desired = data["mods"]
        if not isinstance(desired, list) or len(desired) > 200:
            _reject("Invalid Studio Workshop list.")
        for item in desired:
            if (not _keys(item, ("id",), ("label", "enabled"))
                    or ("enabled" in item and type(item["enabled"]) is not bool)
                    or ("label" in item and (not isinstance(item["label"], str) or len(item["label"]) > 80))):
                _reject("Invalid Studio Workshop entry.")
        listed = _ids([item["id"] for item in desired])
        enabled = _ids(data["activeMods"])
        if enabled != tuple(item["id"] for item in desired if item.get("enabled", True)):
            _reject("The enabled mod order disagrees with the Studio list.")
        branch, flags = launch(data["launch"])
        documents = render(data["iniOverrides"], data["gameIniOverrides"], data["settings"], enabled)
        return cls(Preparation(scope, data["mapId"], branch, enabled), listed, flags, documents)


def _identity(scope, data):
    if (not isinstance(scope, Scope) or type(data["hostEpoch"]) is not int or data["hostEpoch"] != scope.epoch
            or data["game"] != "ark_se" or not isinstance(data["mapId"], str) or data["mapId"] not in MAP_IDS):
        _reject("The Studio game, map or host epoch does not match the authorized world.")


def _ids(values):
    if (not isinstance(values, list) or len(values) > 200
            or any(not isinstance(value, str) or not MOD_ID.fullmatch(value) for value in values)
            or len(set(values)) != len(values)):
        _reject("Workshop IDs must be unique Steam item identifiers in load order.")
    return tuple(values)


def launch(raw):
    if not _keys(raw, (), ("branch", "flags")) or raw.get("branch", "public") not in CATALOG["allowedBranches"]:
        _reject("The launch options require the verified ARK public branch.")
    flags = raw.get("flags", [])
    if not isinstance(flags, list) or len(flags) > 32:
        _reject("Invalid Studio launch option list.")
    result = []
    for flag in flags:
        allowed = FLAGS.get(flag.casefold()) if isinstance(flag, str) else None
        if allowed is None or allowed in result:
            _reject("A Studio launch flag is unknown or repeated.")
        result.append(allowed)
    return "public", tuple(result)


def _safe_value(definition, value):
    kind = definition["type"]
    if kind == "boolean" and type(value) is bool:
        return "True" if value else "False"
    if kind == "text" and isinstance(value, str) and len(value) <= 500 and not re.search(r"[\r\n\0\x1a]", value):
        return value
    if kind in ("integer", "float") and type(value) in (float, int) and abs(value) <= 1.7976931348623157e308:
        number = float(value)
        bounds = definition.get("engineRange")
        inside = not bounds or ((bounds[0] is None or bounds[0] <= number) and (bounds[1] is None or number <= bounds[1]))
        if math.isfinite(number) and (kind != "integer" or number.is_integer()) and inside:
            if number == 0:
                return "0"
            shortest = repr(number)
            if 1e-6 <= abs(number) < 1e21:
                fixed = format(Decimal(shortest), "f")
                return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed
            digits, exp = shortest.split("e")
            return f"{digits.removesuffix('.0')}e{int(exp):+d}"
    _reject(f"Invalid value for catalog setting {definition['key']}.")


@dataclass(frozen=True)
class Line:
    raw: str
    eol: str
    section: str = ""
    key: str | None = None
    value: str = ""
    header: bool = False

    @property
    def identity(self):
        return (self.section.casefold(), self.key.casefold()) if self.key else None


def typed_names(value):
    """The class names in a value that was typed as one: up to 0.5.4 PreventDinoTameClassNames had one field for
    what ARK takes as a line per creature. What isn't a class name did nothing in the game and is passed over."""
    names = {}
    for name in re.split(r'[\s,;"]+', str(value or "")):
        if re.fullmatch(r"[A-Za-z0-9_.\-]{1,200}", name):
            names.setdefault(name.casefold(), name)
    return list(names.values())


class Ini:
    def __init__(self, value):
        self.bom = value.startswith("\ufeff")
        value = value.removeprefix("\ufeff")
        self.eol = "\r\n" if "\r\n" in value else "\n"
        self.lines = []
        section = ""
        for match in re.finditer(r"([^\r\n]*)(\r\n|\n|\r|$)", value):
            raw, eol = match.groups()
            if raw == eol == "":
                break
            stripped = raw.strip()
            header = re.fullmatch(r"\[(.+)\]", stripped)
            key, eq, data = raw.partition("=")
            if header:
                section = header[1]
                self.lines.append(Line(raw, eol, section, header=True))
            elif eq and key.strip() and not stripped.startswith((";", "#")):
                self.lines.append(Line(raw, eol, section, key.strip(), data))
            else:
                self.lines.append(Line(raw, eol, section))

    def text(self):
        body = "".join(line.raw + (line.eol or (self.eol if i + 1 < len(self.lines) else ""))
                       for i, line in enumerate(self.lines))
        return ("\ufeff" if self.bom else "") + body

    def find(self, identity):
        return [i for i, line in enumerate(self.lines) if line.identity == identity]

    def values(self, identity):
        return [self.lines[i].value for i in self.find(identity)]

    def put(self, section, key, value, *, raw=None, eol=None):
        identity = (section.casefold(), key.casefold())
        indices = self.find(identity)
        if raw is None and len(indices) == 1:
            i = indices[0]
            old = self.lines[i]
            self.lines[i] = Line(old.raw.partition("=")[0] + "=" + value, old.eol, old.section, old.key, value)
            return
        if raw is None and indices:
            _reject(f"{key} is there twice in this world’s settings lines. Remove one, then start again.")
        index = 0
        if section:
            header = next((i for i, line in enumerate(self.lines) if line.header and line.section.casefold() == identity[0]), None)
            if header is None:
                if self.lines and self.lines[-1].raw.strip():
                    self.lines.append(Line("", self.eol))
                self.lines.append(Line(f"[{section}]", self.eol, section, header=True))
                header = len(self.lines) - 1
            index = header + 1
        while index < len(self.lines) and not self.lines[index].header:
            index += 1
        while index > 0 and not self.lines[index - 1].header and not self.lines[index - 1].raw.strip():
            index -= 1
        self.lines.insert(index, Line(raw if raw is not None else f"{key}={value}", eol or self.eol, section, key, value))

    def remove(self, identity):
        self.lines = [line for line in self.lines if line.identity != identity]


def _validate_raw(doc, *, settings_file):
    for line in doc.lines:
        if line.key is not None:
            plain = line.key.lstrip("+-.!").strip().casefold()
            # Any *URL key (BanListURL, CustomDynamicConfigUrl, ...) would make the host fetch an address of
            # someone else's choosing and give its public IP away: worlds stay reachable only through Sharever.
            if (plain in _PROTECTED or plain.endswith("url") or plain == "activemods" and (line.identity != _MODS or not settings_file)
                    or line.identity == _VERSION):
                _reject("The Studio configuration contains a host-owned setting.")
            if re.search(r"https?://", line.value, re.IGNORECASE):
                _reject("This world’s settings lines contain a web address. Take it out, then start again.")   # as sharever.app refuses (2.10)
            if line.value.lstrip().startswith("("):
                _structured(line.value)
        elif not line.header and line.raw.strip() and not line.raw.lstrip().startswith((";", "#")):
            _reject("One of this world’s settings lines isn’t complete. Fix it, then start again.")


def _structured(value):
    depth = 0
    quoted = escaped = False
    for symbol in value:
        if quoted and escaped:
            escaped = False
            continue
        if quoted and symbol == "\\":
            escaped = True
        elif symbol == '"':
            quoted = not quoted
        elif not quoted:
            if depth == 0 and symbol in ";#":
                break
            depth += (symbol == "(") - (symbol == ")")
            if not 0 <= depth <= 64:
                _reject("A bracket is missing in one of this world’s settings lines. Fix it, then start again.")
    if depth or quoted:
        _reject("One of this world’s settings lines isn’t complete. Fix it, then start again.")


def engram_refused(doc, *, settings_file):
    """True when ``doc``'s engram lines can't go into a world: any in GameUserSettings.ini, more than 200, or a
    value that isn't a whole number from 0 to 999. One rule for the check before saving and the host's write."""
    levels = [line.value.strip() for line in doc.lines if line.key and line.key.strip().casefold() == _ENGRAM]
    return bool(len(levels) > ENGRAM_LINES or levels and settings_file
                or any(not re.fullmatch(r"[0-9]{1,3}", value, re.ASCII) for value in levels))


def render(gus, game, settings, active):
    if any(not isinstance(value, str) or len(value) > 200_000 or re.search(r"[\0\x1a]", value) for value in (gus, game)):
        _reject("A Studio INI document is invalid or too large.")
    if not isinstance(settings, dict) or len(settings) > len(SETTINGS):
        _reject("Invalid Studio settings.")
    selected = {}
    for key, value in settings.items():
        folded = key.casefold()
        if folded not in SETTINGS or folded in selected:
            _reject("A Studio setting is unknown or repeated.")
        if folded == _ENGRAM:
            # One number here set level 1's engram points and nothing else (builds before 26 sent it). It is
            # never written: the per-level lines come in the Game.ini text, or the game's default applies.
            selected[folded] = None
            continue
        selected[folded] = _safe_value(SETTINGS[folded], value)
    docs = dict(zip(FILES, (Ini(gus), Ini(game))))
    for file, doc in docs.items():
        _validate_raw(doc, settings_file=file == FILES[0])
        counts = Counter(line.identity for line in doc.lines if line.identity)
        for (_, key), count in counts.items():
            definition = SETTINGS.get(key)
            if count > 1 and (key == "activemods" or definition and not definition["repeatable"]):
                _reject(f"{key} is there twice in this world’s settings lines. Remove one, then start again.")
        if engram_refused(doc, settings_file=file == FILES[0]):
            raise SettingsRefused(ENGRAM_REFUSED)   # never written: a bad line here breaks every level's points
    for folded, definition in SETTINGS.items():
        if selected.get(folded) is None:
            continue
        doc = docs[definition["file"]]
        if definition["repeatable"]:
            # A list of lines (PreventDinoTameClassNames), typed as one value before 0.5.5: one more line per
            # name, unless the world's Game.ini lines have it already.
            said = {value.strip().strip('"').casefold()
                    for value in doc.values((definition["section"].casefold(), folded))}
            for name in typed_names(selected[folded]):
                if name.casefold() not in said:
                    doc.put(definition["section"], definition["key"], f'"{name}"', raw=f'{definition["key"]}="{name}"')
            continue
        doc.put(definition["section"], definition["key"], selected[folded])
    if active:
        docs[FILES[0]].put("ServerSettings", "ActiveMods", ",".join(active))
    else:
        docs[FILES[0]].remove(_MODS)
    return tuple(docs[name].text() for name in FILES)


def decode_ini(raw):
    for bom, encoding in ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                          (codecs.BOM_UTF16_BE, "utf-16-be")):
        if raw.startswith(bom):
            return raw[len(bom):].decode(encoding), encoding, bom
    if b"\0" in raw:
        _reject("The local INI uses an unsupported encoding.")
    try:
        return raw.decode("utf-8"), "utf-8", b""
    except UnicodeDecodeError:
        encoding = "mbcs" if os.name == "nt" else "cp1252"
        return raw.decode(encoding), encoding, b""


def equivalent(key, values, expected):
    def normalize(value):
        value = value.strip()
        kind = SETTINGS.get(key, {}).get("type")
        if kind == "boolean":
            return value.casefold()
        if kind in ("integer", "float") and re.fullmatch(r"[+-]?[0-9.]+(?:[eE][+-]?\d+)?", value):
            try:
                return Decimal(value)
            except ArithmeticError:
                pass
        return value

    return [normalize(value) for value in values] == [normalize(value) for value in expected]


ROW_CLASS = re.compile(r'^\s*\(\s*(\w*Class\w*)\s*=\s*"?([^",)]*)"?', re.I)


def row_class(value):
    """What a repeated row is about, when its first field names a class: HarvestResourceItemAmountClassMultipliers'
    ClassName, ConfigOverrideItemMaxQuantity's ItemClassString. ("classname", "primalitemresource_wood_c") or None."""
    found = ROW_CLASS.match(value or "")
    return (found[1].casefold(), found[2].strip().casefold()) if found and found[2].strip() else None


_FIRST = re.compile(r'^\s*\(\s*(\w+)\s*=\s*"?([^",)]*)')


def _two_rows(key, one, other):
    """True when two values of ``key`` are rows of a list about different things (another class; for ARK's own lists
    also another name or number in front), not one value that was changed."""
    kinds = row_class(one), row_class(other)
    if None in kinds and SETTINGS.get(key, {}).get("repeatable"):
        kinds = [(found[1].casefold(), found[2].strip().casefold()) if (found := _FIRST.match(value)) else None
                 for value in (one, other)]
    return None not in kinds and kinds[0][0] == kinds[1][0] and kinds[0] != kinds[1]


def unowned(key, before, added):
    """The rows this PC had ``before`` that sharever.app's ``added`` ones don't include: what comes back when the
    world drops them. A row it sent as well ("Keep with the world") belongs to the world from then on, or it would
    come back on this PC only."""
    values = [Ini(raw).lines[0].value.strip() for raw in before]
    sent = [row.value.strip() for row in added]
    if key in _ORDERED or len(before) <= 1 and len(added) <= 1:   # one value, or a list whose order counts
        return [] if before and equivalent(key, values, sent) else before
    return [raw for raw, value in zip(before, values) if value not in sent]


def overlay(original, rendered, prior, *, settings_file):
    """Rebase on disk, undo only unchanged previously owned entries, then apply desired groups."""
    local, encoding, bom = decode_ini(original)
    doc, incoming = Ini(local), Ini(rendered)
    if settings_file and any(line.key and line.key.lstrip("+-.!").strip().casefold() == "activemods"
                             and line.identity != _MODS for line in doc.lines):
        _reject("This world’s ActiveMods line isn’t one ARK can use. Fix it, then start again.")
    if not original and incoming.bom:
        bom = codecs.BOM_UTF8
    groups = {}
    for line in incoming.lines:
        if line.identity:
            groups.setdefault(line.identity, []).append(line)
    if settings_file:
        groups.setdefault(_MODS, [])
    # Keys that had several rows at the last start are lists: one row here and one sent are then two rows, not one
    # value replacing the other (the second start dropped the player's own row).
    lists = {(section, key) for section, key, _, after in prior if len(after) > 1}
    for section, key, before, after in prior:
        identity = (section, key)
        rows = doc.values(identity)
        if not equivalent(key, rows, after):
            # All of them deleted: nothing of the player's to lose, so the world's own rows are written again.
            if rows and (identity not in groups or key != "activemods" and len(after) > 1):
                _reject(CHANGED_ROWS.format(key=doc.lines[doc.find(identity)[0]].key.strip(),
                                            file=FILES[0] if settings_file else FILES[1]))
            continue
        if before == after:
            continue
        indices = doc.find(identity)
        originals = [Ini(raw).lines[0] for raw in before]
        if indices and len(indices) == len(originals):
            for index, row in zip(indices, originals):
                old = doc.lines[index]
                doc.lines[index] = Line(row.raw, row.eol or old.eol, old.section, row.key, row.value)
        else:
            doc.remove(identity)
            for row in originals:
                doc.put(section, row.key, row.value, raw=row.raw, eol=row.eol)
    if not original and not prior:
        doc = Ini(rendered.removeprefix("\ufeff"))
        changes = [[section, key, [], doc.values((section, key))] for section, key in groups]
    else:
        changes = []
        for (section, key), added in groups.items():
            identity = (section, key)
            before = [doc.lines[index].raw + doc.lines[index].eol for index in doc.find(identity)]
            ordinary = SETTINGS.get(key, {}).get("repeatable") is False
            # The player's one row and sharever.app's one are both used from the first start on: on the next host,
            # where nothing says yet that this key is a list, the player's row was replaced.
            apart = len(before) == len(added) == 1 and _two_rows(key, doc.values(identity)[0], added[0].value)
            if key in _ORDERED:
                if [row.value.strip() for row in added] != [value.strip() for value in doc.values(identity)]:
                    doc.remove(identity)
                    for row in added:
                        doc.put(row.section, row.key, row.value, raw=row.raw, eol=row.eol)
            elif identity == _MODS or ordinary or (len(added) == 1 and len(before) <= 1 and identity not in lists
                                                   and key[0] not in "+-.!" and not apart):
                if len(before) > 1:
                    _reject(f"{key} is there twice in this world’s settings lines. Remove one, then start again.")
                if added:
                    row = added[0]
                    doc.put(row.section, row.key, row.value, raw=row.raw if not before else None, eol=row.eol)
                else:
                    doc.remove(identity)
            else:
                existing = Counter(doc.values(identity))
                for row in added:
                    kind = row_class(row.value)
                    same = [index for index in doc.find(identity)
                            if kind is not None and row_class(doc.lines[index].value) == kind]
                    if same:
                        # One row per class (20 Dec): the incoming value replaces the PC's, extra copies of
                        # the same class go, and applying the same rows again changes nothing.
                        old = doc.lines[same[0]]
                        if old.value != row.value:
                            doc.lines[same[0]] = Line(row.raw, old.eol or row.eol, old.section, row.key, row.value)
                        for index in reversed(same[1:]):
                            del doc.lines[index]
                        continue
                    if existing[row.value]:
                        existing[row.value] -= 1
                    else:
                        doc.put(row.section, row.key, row.value, raw=row.raw, eol=row.eol)
            changes.append([section, key, unowned(key, before, added), doc.values(identity)])
        # Studio comments are retained as comments without copying its section headers twice.
        existing_comments = Counter(line.raw for line in doc.lines if not line.key and not line.header)
        for line in incoming.lines:
            if line.raw.lstrip().startswith((";", "#")):
                if existing_comments[line.raw]:
                    existing_comments[line.raw] -= 1
                else:
                    doc.lines.append(line)
    if settings_file:
        # The verified ARK build discards a first-launch user INI without this schema version.
        doc.put("/Script/ShooterGame.ShooterGameUserSettings", "Version", "5")
    try:
        return bom + doc.text().encode(encoding), changes
    except UnicodeEncodeError:
        _reject("A Studio value cannot be represented in the existing INI encoding.")
