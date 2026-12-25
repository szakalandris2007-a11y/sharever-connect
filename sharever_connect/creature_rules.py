"""A world's creature choices as Game.ini lines, and back (0.5.5, Creatures).

ARK takes these per creature, all in Game.ini's game mode section, one line per creature:

    NPCReplacements=(FromClassName="X_C",ToClassName="")          this kind never appears
    DinoSpawnWeightMultipliers=(DinoNameTag=X,SpawnWeightMultiplier=2)   how often the whole family is picked
    DinoClassDamageMultipliers=(ClassName="X_C",Multiplier=2)            the damage it deals, while wild
    DinoClassResistanceMultipliers=(ClassName="X_C",Multiplier=2)        see ``takes``
    PreventDinoTameClassNames="X_C"                                nobody can tame it

They live in the world's gameIniOverrides, like the engram lines (ark_catalog.text_with_engram). ``read`` gives
the ``Rules`` a text holds, ``write`` returns the text with some of them changed. A line that isn't about a
changed creature stays byte for byte, and so does everything in a changed line that Connect doesn't offer (a
spawn limit, for example). A replacement by another creature is somebody's own work: it is read, shown, and
never changed here.

Class names and name tags are the same to ARK in any case, so ``Rules`` keeps them casefolded.
"""

import re
from dataclasses import dataclass, field

from .ark_studio_config import Ini, Line

SECTION = "/script/shootergame.shootergamemode"
OFF, COMMON, DEALS, TAKES, UNTAMEABLE = ("NPCReplacements", "DinoSpawnWeightMultipliers", "DinoClassDamageMultipliers",
                                         "DinoClassResistanceMultipliers", "PreventDinoTameClassNames")
# key: (the field that names the creature, the field Connect changes)
_FIELDS = {OFF: ("FromClassName", "ToClassName"), COMMON: ("DinoNameTag", "SpawnWeightMultiplier"),
           DEALS: ("ClassName", "Multiplier"), TAKES: ("ClassName", "Multiplier")}
_KEYS = {key.casefold(): key for key in (*_FIELDS, UNTAMEABLE)}
LEAST, MOST = 0.0, 100.0
TEXT_LIMIT = 200_000                # what sharever.app keeps per text, in characters
_CLASS = re.compile(r"[A-Za-z0-9_.\-]{1,200}")
_TAG = re.compile(r"[A-Za-z0-9_.\-]+(?: [A-Za-z0-9_.\-]+)*")
_PAIR = re.compile(r'\s*(\w+)\s*=\s*("[^"]*"|[^",()]*?)\s*(,|\)\s*$)')


@dataclass(frozen=True)
class Rules:
    off: frozenset = frozenset()                     # classes that never appear
    replaced: dict = field(default_factory=dict)     # {class: the class that appears instead}
    common: dict = field(default_factory=dict)       # {name tag: how often, 1 = as ARK has it}
    deals: dict = field(default_factory=dict)        # {class: damage it deals}
    takes: dict = field(default_factory=dict)        # {class: the number in its resistance line}
    untameable: frozenset = frozenset()

    def __bool__(self):
        return any((self.off, self.replaced, self.common, self.deals, self.takes, self.untameable))


class TooLong(ValueError):
    """The text would be longer than a world can keep."""


def fits(key, name):
    """Whether ARK can take a line about ``name`` (a class, for COMMON a name tag): some mods use other letters."""
    return len(name) <= 200 and (_TAG if key == COMMON else _CLASS).fullmatch(name) is not None


def read(text):
    """The Rules in a gameIniOverrides text. A line ARK couldn't use is passed over. Of two lines about one
    creature the first counts, and ``write`` leaves one."""
    off, replaced, numbers, untameable = set(), {}, {COMMON: {}, DEALS: {}, TAKES: {}}, set()
    for line in Ini(str(text or "")).lines:
        key, name, value = _about(line)
        if key is None:
            continue
        if key == UNTAMEABLE:
            untameable.add(name)
        elif key == OFF:
            if name in off or name in replaced:
                continue
            if value:
                replaced[name] = value
            else:
                off.add(name)
        else:
            number = _number(value)
            if number is not None:
                numbers[key].setdefault(name, number)
    return Rules(frozenset(off), replaced, numbers[COMMON], numbers[DEALS], numbers[TAKES], frozenset(untameable))


def write(text, changes):
    """``text`` with ``changes`` made: {(key, name): value}. ``name`` is the class, for COMMON the name tag, as
    the game spells it. ``value`` is True or False for OFF and UNTAMEABLE and a number for the others; False, 1
    and None take the line away. Raises ValueError for a name or number ARK can't take, TooLong for the rest."""
    wanted = {}
    for (key, name), value in changes.items():
        wanted[key, name.casefold()] = name, _checked(key, name, value)
    doc, done, lines = Ini(str(text or "")), set(), []
    for line in doc.lines:
        key, name, _value = _about(line)
        if (key, name) not in wanted:
            lines.append(line)
            continue
        again, value = (key, name) in done, wanted[key, name][1]
        done.add((key, name))
        if key == OFF and _value:                     # another creature comes instead: not Connect's line
            lines.append(line)
        elif not again:
            kept = _changed(line, key, value)
            if kept is not None:
                lines.append(kept)
    doc.lines = lines
    added = [_row(key, name, value) for (key, folded), (name, value) in wanted.items()
             if (key, folded) not in done and value is not None]
    if added:
        first, *rest = added
        before = {id(line) for line in doc.lines}
        doc.put(SECTION, first[0], first[1], raw=f"{first[0]}={first[1]}")
        # behind the line just put there, not behind one that reads the same in another section
        place = next(i for i, line in enumerate(doc.lines) if line.key and id(line) not in before) + 1
        doc.lines[place:place] = [Line(f"{key}={value}", doc.eol, SECTION, key, value) for key, value in rest]
    out = doc.text()
    if out and not out.endswith(("\n", "\r")) and added:
        out += doc.eol
    if len(out) > TEXT_LIMIT:
        raise TooLong("That’s more changes than one world can keep. Switch off fewer at once, for example one "
                      "mod’s.")
    return out


def _about(line):
    """(key, casefolded creature, value) of a creature line, or (None, None, None)."""
    nothing = None, None, None
    if line.key is None or line.section.casefold() != SECTION:
        return nothing
    key = _KEYS.get(line.key.removeprefix("+").strip().casefold())
    if key is None:
        return nothing
    if key == UNTAMEABLE:
        name = line.value.strip().strip('"').strip()
        return (key, name.casefold(), True) if _CLASS.fullmatch(name) else nothing
    pairs = _pairs(line.value)
    names, values = (field_name.casefold() for field_name in _FIELDS[key])
    if pairs is None or not pairs.get(names, ("",))[0] or values not in pairs:
        return nothing
    return key, pairs[names][0].casefold(), pairs[values][0]


def _pairs(value):
    """{field: (value without quotes, start, end)} of one flat ``(A=1,B="x")`` row, or None if it isn't one."""
    opening = re.match(r"\s*\(", value)
    if not opening:
        return None
    pairs, at = {}, opening.end()
    while True:
        found = _PAIR.match(value, at)
        if not found:
            return None
        pairs.setdefault(found[1].casefold(), (found[2].strip('"').strip(), found.start(2), found.end(2)))
        at = found.end()
        if found[3] != ",":
            return pairs


def _number(value):
    try:
        number = float(value)
    except ValueError:
        return None
    return number if LEAST <= number <= 1e9 else None


def _checked(key, name, value):
    """The value to write, or None when the line goes away."""
    if not fits(key, name):
        raise ValueError("ARK can’t take this creature’s name.")
    if key in (OFF, UNTAMEABLE):
        return True if value else None
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not LEAST <= value <= MOST:
        raise ValueError(f"Keep it between {LEAST:g} and {MOST:g}.")
    return None if round(value, 4) == 1 else round(float(value), 4)


def _digits(number):
    return f"{number:.4f}".rstrip("0").rstrip(".")


def _row(key, name, value):
    if key == UNTAMEABLE:
        return key, f'"{name}"'
    names, values = _FIELDS[key]
    if key == OFF:
        return key, f'({names}="{name}",{values}="")'
    written = name if key == COMMON and " " not in name else f'"{name}"'
    return key, f"({names}={written},{values}={_digits(value)})"


def _changed(line, key, value):
    """``line`` with the new value, or None when it goes away. What Connect doesn't offer stays in it."""
    if key in (OFF, UNTAMEABLE):
        return line if value else None
    pairs = _pairs(line.value)
    names, values = (field_name.casefold() for field_name in _FIELDS[key])
    if value is None:
        if set(pairs) == {names, values}:
            return None
        value = 1.0                                   # the rest of the line still says something
    _old, start, end = pairs[values]
    data = line.value[:start] + _digits(value) + line.value[end:]
    return Line(line.raw.partition("=")[0] + "=" + data, line.eol, line.section, line.key, data)
