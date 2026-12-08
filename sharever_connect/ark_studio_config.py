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
_VERSION = ("/script/shootergame.shootergameusersettings", "version")


class CatalogVersionMismatch(PrepareError):
    pass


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
            _reject("The Studio world revision or host epoch is invalid.")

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
        if math.isfinite(number) and (kind != "integer" or number.is_integer()) and (not bounds or bounds[0] <= number <= bounds[1]):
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
            _reject(f"Resolve repeated {key} entries before applying the Studio revision.")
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
                _reject("The Studio configuration contains a web address.")   # as sharever.app refuses (2.10)
            if line.value.lstrip().startswith("("):
                _structured(line.value)
        elif not line.header and line.raw.strip() and not line.raw.lstrip().startswith((";", "#")):
            _reject("The Studio INI contains a malformed line.")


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
                _reject("A structured Studio INI value has unmatched parentheses.")
    if depth or quoted:
        _reject("A structured Studio INI value is incomplete.")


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
        selected[folded] = _safe_value(SETTINGS[folded], value)
    docs = dict(zip(FILES, (Ini(gus), Ini(game))))
    for file, doc in docs.items():
        _validate_raw(doc, settings_file=file == FILES[0])
        counts = Counter(line.identity for line in doc.lines if line.identity)
        for (_, key), count in counts.items():
            definition = SETTINGS.get(key)
            if count > 1 and (key == "activemods" or definition and not definition["repeatable"]):
                _reject(f"Resolve repeated {key} entries before applying the Studio revision.")
    for folded, definition in SETTINGS.items():
        if folded in selected:
            docs[definition["file"]].put(definition["section"], definition["key"], selected[folded])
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


def overlay(original, rendered, prior, *, settings_file):
    """Rebase on disk, undo only unchanged previously owned entries, then apply desired groups."""
    local, encoding, bom = decode_ini(original)
    doc, incoming = Ini(local), Ini(rendered)
    if settings_file and any(line.key and line.key.lstrip("+-.!").strip().casefold() == "activemods"
                             and line.identity != _MODS for line in doc.lines):
        _reject("Review the nonstandard ActiveMods entry before applying the Studio revision.")
    if not original and incoming.bom:
        bom = codecs.BOM_UTF8
    groups = {}
    for line in incoming.lines:
        if line.identity:
            groups.setdefault(line.identity, []).append(line)
    if settings_file:
        groups.setdefault(_MODS, [])
    for section, key, before, after in prior:
        identity = (section, key)
        rows = doc.values(identity)
        if not equivalent(key, rows, after):
            if identity not in groups or key != "activemods" and len(after) > 1:
                _reject("A previously applied INI entry changed locally. Review it before applying this revision.")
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
            if identity == _MODS or ordinary or len(added) == 1 and len(before) <= 1 and key[0] not in "+-.!":
                if len(before) > 1:
                    _reject(f"Resolve repeated {key} entries before applying the Studio revision.")
                if added:
                    row = added[0]
                    doc.put(row.section, row.key, row.value, raw=row.raw if not before else None, eol=row.eol)
                else:
                    doc.remove(identity)
            else:
                existing = Counter(doc.values(identity))
                for row in added:
                    if existing[row.value]:
                        existing[row.value] -= 1
                    else:
                        doc.put(row.section, row.key, row.value, raw=row.raw, eol=row.eol)
            changes.append([section, key, before, doc.values(identity)])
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
