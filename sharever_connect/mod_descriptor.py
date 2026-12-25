"""What Connect knows about mods' own settings: the files assets/ark-mod-settings-v<number>.json.

A form for one more mod is a change of data only: its entry goes into the newest file (version 2; the format, with
one whole made-up example, is that file's "howToRead"). Version 1 is read as it always was. Files are read in
their order: what a later one says about a mod takes the place of what an earlier one said, and what it leaves out
(modSave, requires, ...) stays.

Nothing in a file can break the rest of it: a setting that can't be used is left out alone, and the log names its
mod and key, never a value. ``check`` names everything that is wrong with a file at once; to try a new one:

    python -m sharever_connect.mod_descriptor path/to/file.json
"""

import json
import logging
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

log = logging.getLogger("sharever_connect.mod_descriptor")

ASSETS = Path(__file__).resolve().parent / "assets"
SCHEMA = "sharever.ark-mod-settings"
VERSIONS = (1, 2)
GUS, GAME = "GameUserSettings.ini", "Game.ini"
TYPES = ("bool", "int", "float", "choice", "text", "list")
TIERS = ("easy", "more")
SEPARATORS = (",", ", ", " ", ":")      # between a list's items; ";" would start a comment
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]*(\[[0-9]{1,4}\])?")
SECTION = re.compile(r"[^\[\]\r\n;#=\"]{1,200}")
MOD_ID = re.compile(r"[0-9]{5,12}")
# What the form has room for: a label on one line, a hint in two or three
LABEL_MAX, HINT_MAX, CHOICE_MAX, UNIT_MAX, REASON_MAX, SENTENCES = 44, 110, 40, 16, 200, 3
DOCUMENTED, AUTHOR = "documented", "author_block"   # default.status: the mod's default, or what its author uses


@dataclass(frozen=True)
class ModField:
    key: str
    section: str
    type: str                           # one of TYPES
    label: str
    hint: str
    write: dict                         # bool: {"true", "false"}; float: {"decimals"}; text, list: {"quoted"}
    invert: bool = False
    unit: str = ""
    low: float | None = 0               # the mod takes no less (None: not known)
    soft_high: float | None = None      # where the slider ends when there is no real end
    zero_means: str = ""
    default: object = None              # the source's value, for "Changed" only where baseline is true
    baseline: bool = False
    depends_on: tuple = ()              # ((key, value), ...): counts only while that line of the mod has the value
    file: str = GUS
    tier: str = "easy"                  # "more": under More settings
    high: float | None = None           # the mod takes no more
    step: float | None = None           # the slider's step
    choices: tuple = ()                 # ((value as written, label), ...)
    separator: str = ","                # a list's, between two items
    default_status: str = ""            # DOCUMENTED or AUTHOR: what ``default`` is
    also: tuple = ()                    # ((file, section, key), ...): lines that always get the same value

    @property
    def identity(self):
        """The one line it is: the same for every mod that needs it."""
        return self.file, self.section.casefold(), self.key.casefold()

    @property
    def lines(self):
        """((file, section, key), ...): its line and the ones written with it."""
        return ((self.file, self.section, self.key), *self.also)


def identity(file, section, key):
    return file, section.casefold(), key.casefold()


@dataclass(frozen=True)
class ModInfo:
    workshop_id: str
    name: str
    section: str                        # its own section ("" for a mod without settings)
    fields: tuple
    in_game_note: str = ""
    requires: tuple = ()                # workshop ids
    file: str = GUS
    steps: tuple = ()                   # inGameNote, one step each
    no_settings: str = ""               # why it has no settings at all, in words
    settings_in: str = ""               # the mod (its Workshop number) whose settings page holds its settings

    @property
    def places(self):
        """((file, section), ...) it has settings in, its own first, each once."""
        found = {}
        for file, section in ((self.file, self.section), *(line[:2] for field in self.fields for line in field.lines)):
            if section:
                found.setdefault((file, section.casefold()), (file, section))
        return tuple(found.values())


# Reading one entry --------------------------------------------------------------------------------------------
class Broken(ValueError):
    """Why an entry can't be used, without any value of it."""


def _words(value):
    return value.strip() if isinstance(value, str) else ""


def _file(value):
    found = next((name for name in (GUS, GAME) if isinstance(value, str) and value.casefold() == name.casefold()), None)
    if found is None:
        raise Broken(f"the file is neither {GUS} nor {GAME}")
    return found


def _number(value, what, whole=False):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise Broken(f"{what} isn't a number")
    if whole and value != int(value):
        raise Broken(f"{what} isn't a whole number")
    return int(value) if whole else value


@lru_cache(maxsize=1)
def _game_lines():
    """({(file, section)}, {(file, section, key)}), casefolded: the game's own settings, set under Settings."""
    from .ark_catalog import catalog
    settings = catalog().settings.values()
    return (frozenset((item.file, item.section.casefold()) for item in settings),
            frozenset((item.file, item.section.casefold(), item.key.casefold()) for item in settings))


def games_section(file, section):
    """True for a section of the game's own: its lines aren't a mod's just because a mod has a setting in it."""
    return section.casefold().startswith("/script/") or (file, section.casefold()) in _game_lines()[0]


def _allowed_key(file, section, key):
    from .ark_studio_config import _PROTECTED
    from .ini_safety import is_secret
    if key.casefold() in _PROTECTED or key.casefold() == "activemods" or is_secret(key):
        raise Broken("passwords, keys, addresses and ports are never a mod's setting")
    if (file, section.casefold(), key.casefold()) in _game_lines()[1]:
        raise Broken("this is a setting of the game itself, found under Settings")


def _choices(items):
    from .mod_lines import text_problem
    found, seen = [], set()
    for item in items if isinstance(items, list) else ():
        value = item.get("value") if isinstance(item, dict) else None
        value = str(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value
        if not isinstance(value, str) or not value or value != value.strip() or text_problem(value):
            raise Broken("a choice has no value that can be written")
        if value.casefold() in seen:
            raise Broken("a choice is there twice")
        seen.add(value.casefold())
        found.append((value, _words(item.get("label")) or value))
    if len(found) < 2:
        raise Broken("fewer than two choices")
    return tuple(found)


def _also(items, line):
    """The lines alsoWrite names; what one leaves out (file, section, key) is the setting's own."""
    found = []
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict):
            raise Broken("alsoWrite isn't a list of lines")
        file, section, key = _file(item.get("file") or line[0]), item.get("section") or line[1], item.get("key") or line[2]
        if not isinstance(section, str) or not SECTION.fullmatch(section) or not isinstance(key, str) \
                or not KEY.fullmatch(key):
            raise Broken("alsoWrite has no plain section or key")
        _allowed_key(file, section, key)
        if identity(file, section, key) in [identity(*one) for one in (line, *found)]:
            raise Broken("alsoWrite names the same line again")
        found.append((file, section, key))
    return tuple(found)


def read_field(item, mod, version=2):
    """The ModField of one ``settings`` entry of ``mod``, or raises Broken."""
    if not isinstance(item, dict):
        raise Broken("not an object")
    key = item.get("key")
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise Broken("no plain key")
    section = item.get("section") or mod.get("section")
    if not isinstance(section, str) or not SECTION.fullmatch(section) or section != section.strip() \
            or not section.isprintable():
        raise Broken("no plain section")
    file = _file(item.get("file") or mod.get("file") or GUS)
    kind = item.get("type", "bool" if version == 1 else None)
    if kind not in TYPES:
        raise Broken("the type isn't known")
    _allowed_key(file, section, key)
    write = item.get("write") or {}
    span = item.get("range") or {}
    if not isinstance(write, dict) or not isinstance(span, dict):
        raise Broken("write or range isn't an object")
    write, choices, separator = dict(write), (), ","
    low = soft_high = high = step = None
    if kind == "bool":
        write = {"true": write.get("true", "True"), "false": write.get("false", "False")}
        if not all(isinstance(word, str) and re.fullmatch(r"[A-Za-z0-9.]{1,12}", word) for word in write.values()) \
                or write["true"].casefold() == write["false"].casefold():
            raise Broken("write has no two words for on and off")
    elif kind in ("int", "float"):
        whole = kind == "int"
        low, high = _number(span.get("min"), "min", whole), _number(span.get("max"), "max", whole)
        soft_high, step = _number(span.get("softMax"), "softMax", whole), _number(span.get("step"), "step", whole)
        if version == 1:
            low = int(low or 0)
        if low is not None and any(end is not None and end <= low for end in (high, soft_high)) \
                or high is not None and soft_high is not None and soft_high > high:
            raise Broken("the range ends before it starts")
        if step is not None and step <= 0:
            raise Broken("the step isn't above 0")
        decimals = write.get("decimals", 1)
        if isinstance(decimals, bool) or not isinstance(decimals, int) or not 0 <= decimals <= 6:
            raise Broken("decimals isn't 0 to 6")
    elif kind == "choice":
        choices = _choices(item.get("choices"))
    elif kind == "list":
        separator = write.get("separator", ",")
        if separator not in SEPARATORS:
            raise Broken("the separator isn't known")
    default = item.get("default") if isinstance(item.get("default"), dict) else {}
    depends = tuple((dep["key"], dep.get("is")) for dep in item.get("dependsOn") or ()
                    if isinstance(dep, dict) and isinstance(dep.get("key"), str))
    tier = item.get("tier") or "easy"
    status = default.get("status", DOCUMENTED) if default.get("value") is not None else ""
    return ModField(key, section, kind, _words(item.get("label")) or key, _words(item.get("hint")), write,
                    kind == "bool" and item.get("invert") is True, _words(item.get("unit")), low, soft_high,
                    _words(span.get("zeroMeans")), default.get("value"), bool(default.get("baseline")), depends,
                    file, tier if tier in TIERS else "more", high, step, choices, separator,
                    status if status in (DOCUMENTED, AUTHOR) else "", _also(item.get("alsoWrite"), (file, section, key)))


def read_mod(mod_id, mod, version=2):
    """(ModInfo or None, [(key or "", what is wrong), ...]) of one entry of ``mods``."""
    if not isinstance(mod, dict) or not MOD_ID.fullmatch(str(mod_id)):
        return None, [("", "not a mod with its Workshop number")]
    wrong, fields, seen = [], [], set()
    note = mod.get("inGameNote")
    steps = tuple(step for step in map(_words, note if isinstance(note, list) else [note]) if step)
    name = _words(mod.get("name")) or _words(mod.get("section")) or f"Workshop mod {mod_id}"
    needs = tuple(need["workshopId"] for need in mod.get("requires") or ()
                  if isinstance(need, dict) and isinstance(need.get("workshopId"), str))
    file = GUS
    try:
        file = _file(mod.get("file") or GUS)
    except Broken as error:
        wrong.append(("", str(error)))
    there = mod.get("settingsIn")
    there = there if isinstance(there, str) and MOD_ID.fullmatch(there) and there != str(mod_id) else ""
    if mod.get("noSettings") is True:
        reason = _words(mod.get("noSettingsReason")) or "This mod has nothing to set."
        return ModInfo(str(mod_id), name, "", (), " ".join(steps), needs, file, steps, reason, there), wrong
    settings = mod.get("settings") or []
    if not isinstance(settings, list):
        wrong.append(("", "settings isn't a list"))
        settings = []
    for item in settings:
        try:
            field = read_field(item, mod, version)
            if seen & {identity(*line) for line in field.lines}:
                raise Broken("the same line is there twice")
        except Broken as error:
            wrong.append((str(item.get("key") if isinstance(item, dict) else "?")[:80], str(error)))
            continue
        except (TypeError, ValueError, KeyError, AttributeError) as error:   # any other shape nobody thought of
            wrong.append((str(item.get("key") if isinstance(item, dict) else "?")[:80], type(error).__name__))
            continue
        seen |= {identity(*line) for line in field.lines}
        fields.append(field)
    section = _words(mod.get("section")) or (fields[0].section if fields else "")
    if not SECTION.fullmatch(section or "-"):
        section = fields[0].section if fields else ""
    return ModInfo(str(mod_id), name, section, tuple(fields), " ".join(steps), needs, file, steps, "", there), wrong


# The files ------------------------------------------------------------------------------------------------------
def files():
    """The shipped files, the oldest version first."""
    def order(path):
        number = re.match(r"ark-mod-settings-v(\d+)", path.name)
        return int(number[1]) if number else 0, path.name
    return sorted(ASSETS.glob("ark-mod-settings-v*.json"), key=order)


@lru_cache(maxsize=1)
def entries():
    """{workshop id: (its entry as written, the version its settings are in)} from every file."""
    found = {}
    for path in files():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.warning("Couldn't read the mod settings file %s", path.name)
            continue
        version = doc.get("version") if isinstance(doc, dict) else None
        mods = doc.get("mods") if version in VERSIONS else None
        if not isinstance(mods, dict):
            log.warning("The mod settings file %s has no mods Connect can read", path.name)
            continue
        for mod_id, mod in mods.items():
            if not isinstance(mod, dict):
                log.warning("Mod settings: %s was left out: not an object", str(mod_id)[:20])
                continue
            old, was = found.get(mod_id, ({}, version))
            found[mod_id] = ({**old, **mod}, version if "settings" in mod or not old else was)
    return found


def mods():
    """{workshop id: its entry as written}: for what isn't a setting (modSave, requires, loadOrderRule)."""
    return {mod_id: mod for mod_id, (mod, _version) in entries().items()}


@lru_cache(maxsize=1)
def described():
    """{workshop id: ModInfo} of every mod that has a form, steps for the game, or no settings at all."""
    found = {}
    for mod_id, (mod, version) in entries().items():
        info, wrong = read_mod(mod_id, mod, version)
        for key, why in wrong:
            log.warning("Mod settings: %s %s was left out: %s", mod_id, key, why)
        if info is not None and (info.fields or info.steps or info.no_settings):
            found[info.workshop_id] = info
    return found


@lru_cache(maxsize=1)
def _users():
    """({line's identity: (ModInfo, ...)}, {(file, section): (ModInfo, ...)}). A section belongs to the mods that
    name it as their own, else to those with a setting in it; one of the game's belongs to nobody."""
    lines, own, used = {}, {}, {}
    for info in described().values():
        for line in (line for field in info.fields for line in field.lines):
            lines.setdefault(identity(*line), []).append(info)
        for number, (file, section) in enumerate(info.places):
            if not games_section(file, section):
                place = (file, section.casefold())
                (own if number == 0 and section == info.section else used).setdefault(place, []).append(info)
    places = {place: tuple(own.get(place) or used[place]) for place in {**used, **own}}
    return {line: tuple(infos) for line, infos in lines.items()}, places


def line_infos(file, section, key):
    """The mods (ModInfo) a line belongs to: those with that very setting, else those whose section it is in. More
    than one where mods share it; none for a line that is no mod's Connect knows."""
    lines, places = _users()
    place = (file, section.casefold())
    return lines.get((*place, key.casefold())) or places.get(place, ())


def known_line(file, section, key):
    """True when some mod's form shows this line."""
    return (file, section.casefold(), key.casefold()) in _users()[0]


def section_infos(section, file=GUS):
    """The mods (ModInfo) whose section this is."""
    return _users()[1].get((file, section.casefold()), ())


def section_name(file, section):
    """``section`` as the first mod that has it spells it."""
    infos = section_infos(section, file)
    return next((name for info in infos for place, name in info.places
                 if place == file and name.casefold() == section.casefold()), section)


def forget():
    """Read the files again (tests with a file of their own)."""
    for held in (entries, described, _users):
        held.cache_clear()


# Checking a file -------------------------------------------------------------------------------------------------
def few_sentences(text):
    """True for one to SENTENCES plain sentences."""
    return bool(text) and text.isprintable() and text[-1] in ".!?" and \
        len(re.findall(r"[.!?]+(?=[\s)\"”’]|$)", text)) <= SENTENCES


def _fits(field, value):
    """Whether a default is a value the setting can have."""
    from .mod_lines import written
    if field.type == "bool":
        return isinstance(value, bool)
    if field.type in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or \
                field.type == "int" and value != int(value):
            return False
    elif field.type == "choice":
        value = str(value)
    try:
        written(field, value)
    except (TypeError, ValueError):
        return False
    return True


def _field_problems(field, item, sources):
    wrong = []
    if not _words(item.get("label")) or len(field.label) > LABEL_MAX or not field.label.isprintable():
        wrong.append(f"the label isn't 1 to {LABEL_MAX} characters")
    if not few_sentences(field.hint) or len(field.hint) > HINT_MAX:
        wrong.append(f"the hint isn't one to {SENTENCES} sentences of up to {HINT_MAX} characters together")
    if item.get("tier", "easy") not in TIERS:
        wrong.append("the tier isn't known")
    if len(field.unit) > UNIT_MAX:
        wrong.append(f"the unit is longer than {UNIT_MAX} characters")
    names = [name for _value, name in field.choices]
    if len({name.casefold() for name in names}) != len(names):
        wrong.append("two choices have the same label")
    if any(len(name) > CHOICE_MAX for name in names):
        wrong.append(f"a choice's label is longer than {CHOICE_MAX} characters")
    if item.get("invert") and field.type != "bool":
        wrong.append("only a bool can be inverted")
    named = item.get("sources")
    if not isinstance(named, list) or not named:
        wrong.append("no source")
    elif any(name not in sources for name in named):
        wrong.append("a source isn't in the file's sources")
    default = item.get("default")
    if default is not None:
        if not isinstance(default, dict) or default.get("value") is None:
            wrong.append("the default has no value")
        else:
            if default.get("source") not in sources:
                wrong.append("the default has no known source")
            if default.get("status", DOCUMENTED) not in (DOCUMENTED, AUTHOR):
                wrong.append(f"the default's status isn't {DOCUMENTED} or {AUTHOR}")
            if not _fits(field, default["value"]):
                wrong.append("the default isn't a value this setting can have")
    return wrong


def _same_line(one, other):
    """Two mods' descriptions of one line agree on what is written there."""
    return (one.type, one.invert, one.low, one.high, one.separator, tuple(value for value, _label in one.choices)) == \
        (other.type, other.invert, other.low, other.high, other.separator,
         tuple(value for value, _label in other.choices))


def check(doc, others=()):
    """Everything that is wrong with one file's content, as lines of words ([] when nothing is). ``others``:
    ModInfos described elsewhere, for a line two mods share."""
    if not isinstance(doc, dict):
        return ["The file isn't one object."]
    found = []
    if doc.get("schema") != SCHEMA:
        found.append(f"schema isn't {SCHEMA}")
    version = doc.get("version")
    if version not in VERSIONS:
        found.append("version isn't 1 or 2")
    sources = doc.get("sources") if isinstance(doc.get("sources"), dict) else {}
    for name, source in sources.items():
        if not isinstance(source, dict) or not _words(source.get("url")).startswith("https://"):
            found.append(f"source {name}: no https address")
        if not isinstance(source, dict) or not _words(source.get("what")):
            found.append(f"source {name}: 'what' doesn't say what it is")
    mods_ = doc.get("mods")
    if not isinstance(mods_, dict):
        return found + ["mods isn't an object"]
    lines = {}
    for info in others:
        if info.workshop_id not in mods_:
            for field in info.fields:
                lines.setdefault(field.identity, (info.workshop_id, field))
    for mod_id, mod in mods_.items():
        info, wrong = read_mod(mod_id, mod, version if version in VERSIONS else 2)
        found += [f"{mod_id} {key}: {why}".replace(" :", ":") for key, why in wrong]
        if info is None:
            continue
        if not _words(mod.get("name")):
            found.append(f"{mod_id}: no name")
        if mod.get("workshopId", mod_id) != mod_id:
            found.append(f"{mod_id}: workshopId is another number")
        if mod.get("noSettings") not in (None, False, True):
            found.append(f"{mod_id}: noSettings isn't true or false")
        if "settingsIn" in mod and (not info.settings_in or info.settings_in not in mods_ and
                                    all(other.workshop_id != info.settings_in for other in others)):
            found.append(f"{mod_id}: settingsIn isn't the number of another mod described here")
        if info.no_settings:
            if not few_sentences(_words(mod.get("noSettingsReason"))) or len(info.no_settings) > REASON_MAX:
                found.append(f"{mod_id}: noSettingsReason isn't one to {SENTENCES} sentences of up to {REASON_MAX} "
                             "characters together")
            if mod.get("settings"):
                found.append(f"{mod_id}: noSettings, but it has settings")
            continue
        if not info.fields and not info.steps:
            found.append(f"{mod_id}: no settings, no inGameNote and no noSettings")
        by_line = {field.identity: field for field in info.fields}
        by_key = {field.key.casefold(): field for field in info.fields}
        labels = set()
        for item in mod.get("settings") or () if isinstance(mod.get("settings"), list) else ():
            try:
                field = read_field(item, mod, version if version in VERSIONS else 2)
            except (Broken, TypeError, ValueError, KeyError, AttributeError):
                continue   # said above
            if by_line.pop(field.identity, None) is None:
                continue
            found += [f"{mod_id} {field.key}: {why}" for why in _field_problems(field, item, sources)]
            if field.label.casefold() in labels:
                found.append(f"{mod_id} {field.key}: another setting of this mod has the same label")
            labels.add(field.label.casefold())
            for key, value in field.depends_on:
                if key.casefold() not in by_key or key.casefold() == field.key.casefold() \
                        or not _fits(by_key[key.casefold()], value):
                    found.append(f"{mod_id} {field.key}: dependsOn isn't another setting of this mod and a value it has")
            for line in field.lines:
                theirs = lines.setdefault(identity(*line), (mod_id, field))
                if not _same_line(field, theirs[1]):
                    found.append(f"{mod_id} {field.key}: mod {theirs[0]} describes the same line another way")
    return found


def check_file(path):
    """``check`` of a file on disk, beside the mods Connect ships. A key written twice in one object (the second
    would silently win) is named too."""
    twice = []

    def one_each(pairs):
        names = [name for name, _value in pairs]
        twice.extend(f"{name} is written twice in one place" for name in dict.fromkeys(names) if names.count(name) > 1)
        return dict(pairs)

    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=one_each)
    except (OSError, ValueError) as error:
        return [f"The file can't be read as JSON: {error}"]
    return twice + check(doc, described().values())


def main(paths):
    wrong = 0
    for path in paths or files():
        found = check_file(path)
        wrong += len(found)
        print(f"{Path(path).name}: " + ("nothing wrong" if not found else f"{len(found)} to fix"))
        for line in found:
            print("  " + line)
    return 1 if wrong else 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
