"""A mod's settings as INI lines: reading them, saying them in a control, writing one back.

Only what the player changed is ever written, and everything else in the text stays byte for byte: the lines
nobody knows, comments, empty lines, line ends. A line that is there keeps its place, its key's spelling and its
form (true stays lower case, 1.000000 keeps its six decimals)."""

import math
import re

from .mod_descriptor import GAME, GUS, games_section, identity, known_line, line_infos

LINE = re.compile(r"([^\r\n]*)(\r\n|\n|\r|$)")
NUMBER = re.compile(r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)")
ON, OFF = ("true", "1", "yes", "on"), ("false", "0", "no", "off")
TEXT_MAX = 500
ONE_LINE = "Keep it on one line."
NOT_THESE = "Leave out ; # \" { } | \\ and //."
NO_ADDRESS = "Web addresses aren’t allowed in a world’s settings."
NO_SECRETS = "Passwords, ports and addresses stay out of a world’s settings."
NO_OPTIONS = "Leave out start options, like -name or ?name."
# "-NoBattlEye", "?Port=7777": how a server's start options look, wherever they stand in the text
OPTION = re.compile(r"(?:^|[\s,\"'])[-?+!/][A-Za-z]|\?\s*\w+\s*=")
NAMED = re.compile(r"([\w.]+)\s*[=:]")            # "AdminPassword=…" inside a text
ADDRESS = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")
NOT_A_LINE = "This can’t go into a settings line. Check its brackets."


# Lines in a text --------------------------------------------------------------------------------------------------
def _split(text):
    """[[line, its end]] of ``text``, only at real line ends."""
    parts = [list(match.groups()) for match in LINE.finditer(text)]
    while parts and parts[-1] == ["", ""]:
        parts.pop()
    return parts


def _header(raw):
    plain = raw.strip().removeprefix("\ufeff")
    return plain[1:-1].strip() if plain.startswith("[") and plain.endswith("]") else None


def _key(raw):
    """The key of a line "key=value", or None for a comment, an empty line or anything else."""
    plain = raw.strip()
    if "=" not in plain or plain.startswith((";", "#")):
        return None
    return plain.split("=", 1)[0].strip() or None


def rows(text, file=GUS):
    """((file, section, key, value), ...) of an INI text, in its order."""
    found, section = [], ""
    for raw, _end in _split(str(text or "")):
        name = _header(raw)
        if name is not None:
            section = name
        elif _key(raw) is not None:
            found.append((file, section, _key(raw), raw.split("=", 1)[1].strip()))
    return tuple(found)


def edited(text, changes):
    """``text`` with ``changes`` ({(section, key): value, or None to take the line out}). A line that is there
    changes only after its "="; one that is there more than once keeps its last place, the one the game reads; a
    new one goes to its section's end, and a new section to the text's end. Taking out what was added so gives the
    text from before: the last section goes with its last line. The text's end stays with or without a line end."""
    text = str(text or "")
    by_section = {}
    for (section, key), value in changes.items():
        by_section.setdefault(section.casefold(), (section, {}))[1][key.casefold()] = (key, value)
    lines = _split(text)
    end = "\r\n" if "\r\n" in text else "\n"
    open_end, emptied = bool(lines) and not lines[-1][1], set()
    for fold, (section, left) in by_section.items():
        inside, last, copies = False, None, {}
        for index, (raw, _end) in enumerate(lines):
            name = _header(raw)
            if name is not None:
                inside = name.casefold() == fold
                last = index if inside else last
            elif inside and raw.strip():
                last = index
                key = _key(raw)
                if key is not None and key.casefold() in left:
                    copies.setdefault(key.casefold(), []).append(index)
        gone = []
        for key, indexes in copies.items():
            _name, value = left.pop(key)
            gone += indexes if value is None else indexes[:-1]
            if value is None:
                emptied.add(fold)
            else:
                before, _eq, old = lines[indexes[-1]][0].partition("=")
                room = old[:len(old) - len(old.lstrip())] if old.strip() else ""
                lines[indexes[-1]][0] = f"{before}={room}{value}{old[len(old.rstrip()):] if old.strip() else ''}"
        drop = {id(lines[index]) for index in gone}   # taken out once the new lines are in their place
        new = [[f"{key}={value}", end] for key, value in left.values() if value is not None]
        if new:
            if last is None:
                if lines:
                    lines[-1][1] = lines[-1][1] or end
                    lines.append(["", end])
                lines += [[f"[{section}]", end], *new]
            else:
                lines[last][1] = lines[last][1] or end
                lines[last + 1:last + 1] = new
        lines = [line for line in lines if id(line) not in drop]
    while lines and (_header(lines[-1][0]) or "").casefold() in emptied:
        lines.pop()
        if lines and not lines[-1][0].strip():
            lines.pop()
    if lines:
        lines[-1][1] = "" if open_end else lines[-1][1] or end
    return "".join(raw + line_end for raw, line_end in lines)


def edited_texts(texts, changes):
    """The two texts (GameUserSettings.ini, Game.ini) with a form's ``changes`` ({(file, section, key): value or
    None})."""
    return tuple(edited(text, {(section, key): value for (where, section, key), value in changes.items()
                               if where == file}) if any(where == file for where, _s, _k in changes) else text
                 for file, text in zip((GUS, GAME), texts))


class ModLines:
    """The lines a form starts from: a world's or a profile's two texts, or New world's draft."""

    def __init__(self, found=()):
        self.rows = tuple(found)
        self.last = {identity(*row[:3]): row[3] for row in self.rows}

    @classmethod
    def of_texts(cls, gus, game=""):
        return cls(rows(gus, GUS) + rows(game, GAME))

    @classmethod
    def of_parts(cls, sections=(), other=()):
        """From a Profile's or draft's parts."""
        return cls(tuple((GUS, name, key, value) for name, pairs in sections for key, value in pairs) + tuple(other))

    def get(self, field):
        """The line's text as the game reads it (its last copy), or None when it isn't there. A setting written
        into more lines than one shows the first of them that is there."""
        return next((self.last[identity(*line)] for line in field.lines if identity(*line) in self.last), None)

    def changes(self, field, value):
        """{(file, section, key): text or None} that gives ``field`` the ``value`` a control has (None: back to not
        set): every line it is written into, each in its own form. Nothing when the value is the one it shows
        already, also where its lines differ. Raises ValueError as ``written`` does."""
        old = self.get(field)
        if value is None:
            return {line: None for line in field.lines if identity(*line) in self.last}
        if old is not None and written(field, value, old) == old:
            return {}
        found = {}
        for line in field.lines:
            old = self.last.get(identity(*line))
            new = written(field, value, old)
            if new != old:
                problem = line_problem(field, new)   # the check every world's lines go through
                if problem:
                    raise ValueError(problem)
                found[line] = new
        return found

    def of(self, info):
        """The rows that are ``info``'s: the settings it has, and what else is in its section."""
        return tuple(row for row in self.rows if any(
            other.workshop_id == info.workshop_id for other in line_infos(*row[:3])))

    def count(self, *infos):
        """How many settings are set for ``infos`` together (one that is written into two lines is one)."""
        copies = {identity(*line): field.identity for info in infos for field in info.fields for line in field.lines}
        return len({copies.get(line, line) for info in infos
                    for line in (identity(*row[:3]) for row in self.of(info))})

    def unknown(self, info):
        """The rows in ``info``'s sections that no form shows."""
        places = {(file, section.casefold()) for file, section in info.places if not games_section(file, section)}
        return tuple(row for row in self.rows
                     if (row[0], row[1].casefold()) in places and not known_line(*row[:3]))


# A value in a control, and written ---------------------------------------------------------------------------------
def switch_shows(field, text):
    """True/False: what a mod field's switch shows for ``text`` (inverted fields show the opposite)."""
    on = str(text).strip().casefold() in ON
    return (not on) if field.invert else on


def _unquoted(text):
    return text[1:-1] if len(text) > 1 and text[0] == text[-1] == '"' else text


def shown(field, text):
    """A line's text as the control's value (a switch's position, a number, a choice's value, a text, a list's
    items), or None when the control can't show it."""
    text = str(text).strip()
    if field.type == "bool":
        return switch_shows(field, text) if text.casefold() in ON + OFF else None
    if field.type in ("int", "float"):
        if not NUMBER.fullmatch(text):
            return None
        number = float(text)
        if field.type == "float":
            return number
        return int(number) if number == int(number) else None
    if field.type == "choice":
        exact = next((value for value, _label in field.choices if value.casefold() == text.casefold()), None)
        if exact is None and NUMBER.fullmatch(text):   # 1 and 1.0 are the same choice
            exact = next((value for value, _label in field.choices
                          if NUMBER.fullmatch(value) and float(value) == float(text)), None)
        return exact
    text = _unquoted(text)
    if field.type == "list":
        parts = text.split() if field.separator == " " else text.split(field.separator.strip())
        return tuple(part.strip() for part in parts if part.strip())
    return text


def text_problem(text):
    """Why ``text`` can't be the value of one line, in words, or "". Nothing typed may start another line, a
    section or a comment, or make the game read on into the next line (a backslash at the end, an open brace)."""
    from .ini_safety import WEB, is_secret
    if not text.isprintable():
        return ONE_LINE
    if WEB.search(text):
        return NO_ADDRESS
    if re.search(r"[;#\"{}|\\]|//", text):
        return NOT_THESE
    if OPTION.search(text):
        return NO_OPTIONS
    if ADDRESS.search(text) or any(is_secret(name) for name in NAMED.findall(text)):
        return NO_SECRETS
    if len(text) > TEXT_MAX:
        return f"Keep it under {TEXT_MAX} characters."
    return ""


def line_problem(field, text):
    """Why the finished line may not go into a world, in words, or "": the check every world's lines go through
    (ini_safety.ini_problem)."""
    from .ini_safety import ini_problem
    found = ini_problem(f"[{field.section}]\n{field.key}={text}\n", field.file == GUS)
    if found is None:
        return ""
    return {"secret": NO_SECRETS, "host_owned": NO_SECRETS, "remote_url": NO_ADDRESS}.get(found[0], NOT_A_LINE)


def _range_words(field):
    low, high = (f"{end:.10g}" if end is not None else None for end in (field.low, field.high))
    if low is not None and high is not None:
        return f"Keep it between {low} and {high}."
    return f"Keep it at {low} or more." if low is not None else f"Keep it at {high} or less."


def _number_text(field, value, old):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Type a number.")
    if field.type == "int":
        number = int(number)
    if field.low is not None and number < field.low or field.high is not None and number > field.high:
        raise ValueError(_range_words(field))
    plain = str(number) if field.type == "int" else f"{number:.6f}".rstrip("0").rstrip(".")
    plain = "0" if plain == "-0" else plain
    if old is not None and NUMBER.fullmatch(old):
        decimals = len(old.partition(".")[2])
    else:
        decimals = field.write.get("decimals", 1) if field.type == "float" else 0
    whole, _point, part = plain.partition(".")
    part = part.ljust(decimals, "0")
    return whole + ("." + part if part else "")


def written(field, value, old=None):
    """The text to write for ``value`` (a switch's position, a number, a choice's value, a text, or a list's items
    or its text with commas). An existing line (``old``) keeps its form: 1/0 stays digits, True/true/TRUE keeps
    its case, a number its decimals; the same value is the same text. write.* is used only for a new line. Raises
    ValueError with why not, in words for the player."""
    old = None if old is None else str(old).strip()
    if field.type == "bool":
        state = (not value) if field.invert else bool(value)
        if old is not None:
            if old.casefold() in (ON if state else OFF):
                return old
            if old in ("0", "1"):
                return "1" if state else "0"
            if old.casefold() in ("true", "false"):
                new = "true" if state else "false"
                return new.upper() if old.isupper() else new.capitalize() if old[:1].isupper() else new
        return field.write["true" if state else "false"]
    if field.type in ("int", "float"):
        same = old is not None and shown(field, old) == (int(float(value)) if field.type == "int" else float(value))
        return old if same else _number_text(field, value, old)
    if field.type == "choice":
        if old is not None and shown(field, old) == value:
            return old
        if all(value != choice for choice, _label in field.choices):
            raise ValueError("Pick one from the list.")
        return value
    if field.type == "list":
        items = tuple(part.strip() for part in (value.split(",") if isinstance(value, str) else value) if part.strip())
        if old is not None and shown(field, old) == items:
            return old
        mark = field.separator.strip()
        if any((mark or " ") in item for item in items):
            raise ValueError("Leave out spaces inside a name." if not mark else f"Leave out {mark} inside a name.")
        spaced = old is not None and mark and f"{mark} " in old
        new = (f"{mark} " if spaced else field.separator).join(items)
    else:
        new = str(value).strip()
        if old is not None and shown(field, old) == new:
            return old
    problem = text_problem(new)
    if problem:
        raise ValueError(problem)
    quoted = old != _unquoted(old) if old else field.write.get("quoted") is True
    return f'"{new}"' if quoted else new
