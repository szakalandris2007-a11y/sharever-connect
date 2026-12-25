"""Settings lines pasted into a world that is there already (0.5.4): what they would change, and the two texts after.

Read by the same engine as an import (ark_profiles.read_ini), so passwords, ports, addresses and everything else the
host PC sets itself stay out. The world's mod list and ARK's own settings never change here: those have their own
pages, and what was pasted of them is named as left out.

A pasted line takes the place of the world's line with the same key. Lists of lines keep what isn't pasted: with
ConfigOverrideItemMaxQuantity=(ItemClassString="A",…) only the line for A is replaced. Where every line counts by
itself (what mods add to a spawn area, or a list Connect knows nothing about) a pasted line is only ever added. A key
ARK repeats as one list (OverridePlayerLevelEngramPoints=…) is replaced whole. Every other line stays byte for byte."""

import re
from collections import Counter
from dataclasses import dataclass

from .ark_profiles import GAME, GAME_SECTION, GUS, RESOURCES, ImportProblem, mod_name, read_ini
from .ini_safety import ini_problem, plain_key, profile_problem, save_problem
from .mod_descriptor import known_line, section_infos
from .mod_lines import NUMBER, _header, _key, _split, rows

# The first named class in a structured value: which line of a list this is
NAMED = re.compile(r'\(\s*(\w+)\s*=\s*"?([^",()]+)"?')
# ARK takes each of these lines by itself, also several for one area: the world's own always stay
ADDED = ("configaddnpcspawnentriescontainer", "configsubtractnpcspawnentriescontainer")
RAMPS = "levelexperiencerampoverrides"   # the first line is for players, the second for tames
HEADER = re.compile(r"\s*(\[[^\[\]]+\])\s*(?:[;#].*|//.*)?")
PASTE_LIMIT = 1_000_000   # characters
TOO_LONG = "That’s too much to paste at once. Paste one mod’s lines."
NOTHING = "Connect found no settings lines in that."
MODS_STAY = "The mod list stays as it is."
UNDER_SETTINGS = "ARK’s own settings: change them under Settings."
NO_SECTION = "Has no [Section] above it."
HOST_KEEPS = "The host PC keeps this itself."
NOT_A_LINE = "ARK can’t read this line."
BAD_HEADER = "Its [Section] line isn’t complete, so the lines under it are left out."


@dataclass(frozen=True)
class Change:
    """One pasted key (or one line of a list): what the world has now and what it gets, each as line values."""

    file: str
    section: str
    key: str
    name: str        # the class a list's line is for, else ""
    old: tuple
    new: tuple

    @property
    def kind(self):
        return "same" if same(self.old, self.new) else "changed" if self.old else "new"


@dataclass(frozen=True)
class Part:
    """One section of the paste. ``title``: its mod's name, or the section. ``mods``: the Workshop numbers it is of."""

    file: str
    section: str
    title: str
    mods: tuple
    changes: tuple

    def count(self, kind):
        return sum(change.kind == kind for change in self.changes)


@dataclass(frozen=True)
class Paste:
    """What was pasted against one state of the world's two texts."""

    parts: tuple
    left_out: tuple          # ((what, why), ...)
    before: tuple            # the world's two texts it was compared with
    after: tuple             # and with everything pasted in
    problem: tuple = None    # (file, reason, what) why the world can't take them, or None

    @property
    def changes(self):
        return self.before != self.after


def _value(text):
    text = text.strip()
    if text.casefold() in ("true", "false"):
        return text.casefold()
    return float(text) if NUMBER.fullmatch(text) else text


def same(old, new):
    """The same lines to ARK: True is true, and 1 is 1.0."""
    return [_value(text) for text in old] == [_value(text) for text in new]


def _name(value):
    found = NAMED.match(value.strip())
    return found[2].strip() if found and not found[1].casefold().startswith("experiencepoints") \
        and (found[1].casefold() == "engramindex" or not NUMBER.fullmatch(found[2].strip())) else ""


def _identity(section, key, value, alone=frozenset()):
    """Which line this is. ``alone``: (section, key) of the lists whose lines each count by themselves."""
    place = section.casefold(), plain_key(key).casefold()
    if place[1] in ADDED or place in alone:
        parts = value.strip().split('"')   # spaces count only inside quotes
        whole = '"'.join(part if n % 2 else re.sub(r"\s+", "", part) for n, part in enumerate(parts))
        return *place, whole.casefold() if place[1] in ADDED else whole
    return *place, _name(value).casefold()


def _alone(file, held, pasted):
    """(section, key) of the keys nobody describes that are a list: the world or the paste has several lines of it.
    ``held``, ``pasted``: [(section, key, value), ...]."""
    from .ark_studio_config import SETTINGS
    found = set()
    for lines in (held, pasted):
        seen = {}
        for section, key, value in lines:
            seen.setdefault((section.casefold(), plain_key(key).casefold()), set()).add(value.strip())
        found |= {place for place, values in seen.items() if len(values) > 1}
    return frozenset(place for place in found if place[1] not in SETTINGS and not known_line(file, *place))


def _clean(text):
    """(``text`` with whole [Section] lines, what can't be a settings line): a header may have a comment behind it, and
    what stands under a broken one never goes into the section above."""
    out, left, dropped = [], [], False
    for raw, _end in _split(text):
        plain = raw.strip().removeprefix("\ufeff").strip()
        header = HEADER.fullmatch(plain)
        if header is not None:
            out.append(header[1])
            dropped = False
        elif plain.startswith("["):
            left.append((_short(plain, 40), BAD_HEADER))
            dropped = True
        elif not plain or plain.startswith((";", "#", "//")):
            continue
        elif not dropped:
            if _key(raw) is None:
                left.append((_short(plain, 40), NOT_A_LINE))
            else:
                out.append(raw)
    return "\n".join(out) + "\n", left


def _own_sections():
    """ARK's own sections of GameUserSettings.ini: it reads them nowhere else, wherever the world has them."""
    from .ark_studio_config import SETTINGS
    return {str(item["section"]).casefold() for item in SETTINGS.values() if item["file"] == GUS} | {
        "/script/engine.gamesession", "sessionsettings", "messageoftheday"}


def pasted_lines(text, game_sections=frozenset()):
    """([(file, section, key, value), ...], [(what, why), ...]): the lines of a paste that may go into a world, and what
    stays out. ``game_sections``: sections the world has only in its Game.ini. Raises ImportProblem when there is
    nothing in it."""
    if len(text) > PASTE_LIMIT:
        raise ImportProblem(TOO_LONG)
    text, left = _clean(text)
    try:
        profile = read_ini(text)
    except ImportProblem:
        raise ImportProblem(NOTHING) from None
    left += profile.left_out
    if profile.mods:
        left.append(("ActiveMods", MODS_STAY))
    left += [(key, UNDER_SETTINGS) for key, _text in profile.settings]
    found = [(GAME, GAME_SECTION, RESOURCES, value) for value in profile.resources]
    found += [(GUS, section, key, value) for section, pairs in profile.sections for key, value in pairs]
    found += [(GAME if file == GUS and section.casefold() in game_sections and not section_infos(section) else file,
               section, key, value) for file, section, key, value in profile.other]
    lines = []
    for file, section, key, value in found:
        if not section:
            left.append((key, NO_SECTION))
            continue
        problem = ini_problem(f"[{section}]\n{key}={value}\n", file == GUS)
        if problem is None or problem[0] == "engram":   # a list's lines are checked together, below
            lines.append((file, section, key, value))
        else:
            left.append((plain_key(key), NOT_A_LINE if problem[0] == "malformed" else HOST_KEEPS))
    return lines, tuple(dict.fromkeys(left))


def merged(text, groups, alone=frozenset()):
    """``text`` with ``groups`` ({(section fold, key fold, name): (section, key, [values])}) in the place of the lines
    they are about. A new line goes to its section's end, a new section to the text's end."""
    lines = _split(str(text or ""))
    end = "\r\n" if "\r\n" in str(text or "") else "\n"
    places, last, section = {}, {}, ""
    for index, (raw, _end) in enumerate(lines):
        header = _header(raw)
        if header is not None:
            section = header
            last[section.casefold()] = index
        elif raw.strip():
            last[section.casefold()] = index
            key = _key(raw)
            if key is not None:
                places.setdefault(_identity(section, key, raw.split("=", 1)[1], alone), []).append(index)
    instead, gone, behind, sections = {}, set(), {}, {}
    for identity, (section, key, values) in groups.items():
        at = places.get(identity)
        if at:
            keys = [_key(lines[index][0]) for index in at]   # the world's own spelling of the key stays
            instead[at[0]] = [f"{keys[min(n, len(keys) - 1)]}={value}" for n, value in enumerate(values)]
            gone.update(at)
        elif section.casefold() in last:
            behind.setdefault(last[section.casefold()], []).extend(f"{key}={value}" for value in values)
        else:
            sections.setdefault(section.casefold(), (section, []))[1].extend(f"{key}={value}" for value in values)
    out = []
    for index, (raw, line_end) in enumerate(lines):
        if index in instead:
            out += [[line, line_end or end] for line in instead[index]]
        elif index not in gone:
            out.append([raw, line_end])
        out += [[line, end] for line in behind.get(index, ())]
    for section, new in sections.values():
        if out:
            out.append(["", end])
        out += [[f"[{section}]", end], *([line, end] for line in new)]
    for line in out[:-1]:
        line[1] = line[1] or end
    return "".join(raw + line_end for raw, line_end in out)


def read(text, ini, game_ini):
    """The Paste of ``text`` against the world's texts. Raises ImportProblem with words for the player."""
    from .ark_studio_config import SETTINGS
    before = (str(ini or ""), str(game_ini or ""))
    has = {file: [line[1:] for line in rows(whole, file)] for file, whole in zip((GUS, GAME), before)}
    sections = {file: {section.casefold() for section, _key_, _value_ in has[file]} for file in has}
    lines, left = pasted_lines(text, sections[GAME] - sections[GUS] - _own_sections())
    alone = {file: _alone(file, has[file], [line[1:] for line in lines if line[0] == file]) for file in has}
    held, groups, order = {}, {GUS: {}, GAME: {}}, {}
    for file in has:
        for section, key, value in has[file]:
            held.setdefault((file, *_identity(section, key, value, alone[file])), []).append(value)
    for file, section, key, value in lines:
        identity = _identity(section, key, value, alone[file])
        group = groups[file].setdefault(identity, (section, key, []))
        if group[2] and (identity[2] or _single(file, section, key)):
            group[2][:] = [value]   # a single setting pasted twice: the last one counts, as in the game
        else:
            group[2].append(value)
        order.setdefault((file, section.casefold()), section)
    for file in has:
        for identity, group in groups[file].items():
            has_now = held.get((file, *identity), ())
            if identity[1] == RAMPS:   # only the players' line pasted: the tames' one stays
                group[2].extend(has_now[len(group[2]):])
            elif has_now and (identity[1] in ADDED or identity[:2] in alone[file]):
                group[2][:] = has_now   # it is there already, maybe twice on purpose
    parts = []
    for (file, fold), section in order.items():
        infos = section_infos(section, file)
        changes = tuple(Change(file, section, key, _name(values[0]) if identity[1] in SETTINGS else "",
                               tuple(held.get((file, *identity), ())), tuple(values))
                        for identity, (_section, key, values) in groups[file].items() if identity[0] == fold)
        mods = tuple(info.workshop_id for info in infos)
        title = "Game.ini" if fold == GAME_SECTION.casefold() else mod_name(mods[0]) if len(mods) == 1 else ""
        parts.append(Part(file, section, title or section, mods, changes))
    after = []
    for file, whole in zip((GUS, GAME), before):
        changed = {identity: group for identity, group in groups[file].items()
                   if not same(held.get((file, *identity), ()), group[2])}
        after.append(merged(whole, changed, alone[file]) if changed else whole)
    problem = None
    for file, old, new in zip((GUS, GAME), before, after):
        found = save_problem(old, new, file == GUS) if new != old else None
        problem = problem or found and (file, *found)
    if problem is None and tuple(after) != before and profile_problem(*before) is None:
        problem = profile_problem(*after)   # the render every start runs
    return Paste(tuple(parts), left, before, tuple(after), problem)


def _single(file, section, key):
    """One value, and never a list of lines: the game's own setting or a mod's says so. A key nobody describes may be a
    list, so all its lines stay."""
    from .ark_studio_config import SETTINGS
    known = SETTINGS.get(plain_key(key).casefold())
    return not known["repeatable"] if known else bool(known_line(file, section, plain_key(key)))


def words(part):
    """"5 new · 2 changed · 12 the same"."""
    found = ((part.count("new"), "new"), (part.count("changed"), "changed"), (part.count("same"), "the same"))
    return " · ".join(f"{count} {word}" for count, word in found if count)


def _short(text, room=70):
    return text if len(text) <= room else text[:room - 1] + "…"


def lines_shown(part, limit):
    """What changes in a section, a line each: "Key: old → new"."""
    out = []
    for change in part.changes:
        if change.kind == "same":
            continue
        if change.name:   # a line of a list: which one, not its whole text
            out.append(f"{plain_key(change.key)}: {_short(change.name)}")
            continue
        key = plain_key(change.key)
        new, old = (_short(", ".join(values)) if len(values) < 4 else f"{len(values)} lines"
                    for values in (change.new, change.old))
        out.append(f"{key}: {new}" if not change.old else f"{key}: {old} → {new}")
    return out[:limit] + ([f"and {len(out) - limit} more"] if len(out) > limit else [])


def left_words(left_out):
    """"Left out: ActiveMods. The mod list stays as it is." with things of one reason together."""
    reasons = {}
    for what, why in left_out:
        reasons.setdefault(why, []).append(what)
    out = []
    for why, names in reasons.items():
        names = list(Counter(names))
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        out.append(f"Left out: {shown}. {why}")
    return out

