"""One check for INI lines that come from somewhere else (0.5.0 security): a shared or community settings profile,
lines kept with a world, an imported server's INIs.

``SECRET_KEY`` is the one case-insensitive pattern for keys that hold a secret: passwords, RCON, web addresses,
tokens, API and licence keys, webhooks (a mod's own section holds ApiKey, LicenseKey, MysqlPass, DbPass, AuthKey,
Webhook, BotKey). Such a line never leaves this PC and never comes into a world from a profile. ``is_secret`` is the
one check for it: the key, and the names inside a structured value, (Name="x",Password="y").

``ini_problem`` names the first line Game Studio would refuse at render (ark_studio_config._validate_raw: host
keys, *URL keys, web addresses, malformed lines, \\0 and \\x1a, repeated single keys, engram points per level
that aren't up to 200 whole numbers from 0 to 999 in Game.ini), so a profile that would stop
a world from starting is refused before anything is written."""

import re
from collections import Counter

# "pass" only as a word's end or "password" ("PassiveTameIntervalMultiplier" is a real ARK setting).
# A key with a number after it (HotKey1) only counts by what it is the key of (AccessKey2), and a PIN only where it is
# somebody's ("PreventOutOfTribePinCodeUse" is a real ARK setting too).
SECRET_KEY = re.compile(r"pass(?:word)?(?![a-z])|passw(?:or)?ds?(?![a-z])|passcode|passphrase|pwd|"
                        r"rcon|url|token|secret|key$|apikey|"
                        r"(?:access|account|bot|client|encryption|licen[cs]e|private|security|steam)_?keys?(?![a-z])|"
                        r"auth|webhook|licen[cs]e|credential|pin_?code\d*$|"
                        r"^(?:access|account|admin|login|security|server|user)?_?pin\d*$", re.IGNORECASE)
WEB = re.compile(r"https?://", re.IGNORECASE)
# What sharever.app keeps in no INI text, besides keys that end in URL and web addresses
SERVER_REFUSED = frozenset(("serverpassword", "serveradminpassword", "spectatorpassword", "rconenabled", "rconport"))
# A structured value's parts: a text in quotes, or a word, each with the "=" that makes it a name
_PART = re.compile(r'"((?:[^"\\]|\\.)*)"?\s*(=?)|(\w+)\s*(=?)')
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+")


def plain_key(key):
    return str(key or "").strip().lstrip("+-.!").strip()


def whole_lines(text):
    """``text``'s lines with their ends, split only where ARK does (str.splitlines also cuts a value in two at a form
    feed, U+0085 or U+2028)."""
    return _LINE.findall(text)


def is_secret(key, value=""):
    """True for a key whose value is a secret or a web address (see SECRET_KEY), or a structured ``value`` with such a
    name inside: (Name="x",Password="y")."""
    if SECRET_KEY.search(plain_key(key)):
        return True
    return str(value or "").lstrip(' \t"').startswith("(") and any(
        SECRET_KEY.search((part[1] or part[3] or "").strip()) for part in _PART.finditer(str(value).strip().strip('"'))
        if part[2] or part[4])


def secret_names(texts):
    """The names of the secret keys in ``texts`` (INI documents), each once, in file order. Names only."""
    from .ark_studio_config import Ini
    names, seen = [], set()
    for text in texts:
        for line in Ini(str(text or "")).lines:
            if line.key and is_secret(line.key, line.value) and plain_key(line.key).casefold() not in seen:
                seen.add(plain_key(line.key).casefold())
                names.append(plain_key(line.key))
    return names


def ini_problem(text, settings_file):
    """(reason, what) for the first line of ``text`` that may not go into a world, or None. ``reason``: "secret"
    (a password, RCON, token or key line), "remote_url" (a *URL key or a web address in a value), "host_owned" (a
    key the host PC sets itself), "malformed" (not key=value, a broken structured value, \\0 or \\x1a) or
    "repeated" (a single setting more than once) or "engram" (engram points per level in GameUserSettings.ini,
    on more than 200 lines, or not whole numbers from 0 to 999). ``what`` is the key, or the line itself for a
    malformed one.
    ``settings_file``: True for GameUserSettings.ini, False for Game.ini."""
    return next(ini_problems(text, settings_file), None)


def ini_problems(text, settings_file):
    """Every (reason, what) of ``text``, as ``ini_problem`` names the first."""
    from .ark_studio_config import _MODS, _PROTECTED, _VERSION, SETTINGS, Ini, _structured, engram_refused
    from .preparation_io import PrepareError

    text = str(text or "")
    if re.search(r"[\0\x1a]", text):
        bad = next(line for line in whole_lines(text) if re.search(r"[\0\x1a]", line)).rstrip("\r\n")
        yield "malformed", re.sub(r"[\0-\x1f]", "?", bad)[:120]
        return
    doc = Ini(text)
    for line in doc.lines:
        if line.key is None:
            if not line.header and line.raw.strip() and not line.raw.lstrip().startswith((";", "#")):
                yield "malformed", line.raw.strip()[:120]
            continue
        key = plain_key(line.key)
        fold = key.casefold()
        if fold.endswith("url"):
            yield "remote_url", key
        elif is_secret(key, line.value):
            yield "secret", key
        elif (fold in _PROTECTED or fold == "activemods" and (line.identity != _MODS or not settings_file)
                or line.identity == _VERSION):
            yield "host_owned", key
        elif WEB.search(line.value):
            yield "remote_url", key
        elif line.value.lstrip().startswith("("):
            try:
                _structured(line.value)
            except PrepareError:
                yield "malformed", line.raw.strip()[:120]
    counts = Counter(line.identity for line in doc.lines if line.identity)
    for (_section, fold), count in counts.items():
        definition = SETTINGS.get(fold)
        if count > 1 and (fold == "activemods" or definition and not definition["repeatable"]):
            yield "repeated", definition["key"] if definition else fold
    if engram_refused(doc, settings_file=settings_file):   # the host refuses the whole start on these lines
        yield "engram", SETTINGS["overrideplayerlevelengrampoints"]["key"]


def save_problem(old, new, settings_file):
    """(reason, what) why a world's own INI text ``old`` can't be saved as ``new``, or None. A line sharever.app
    refuses counts wherever it came from: it takes the whole text or nothing. Any other line that was in ``old``
    already is the world's own business and stops nothing; only a problem that ``new`` adds does."""
    from .ark_studio_config import Ini
    for line in Ini(str(new or "")).lines:
        fold = plain_key(line.key).casefold()
        if line.key and fold in SERVER_REFUSED:
            return "secret", plain_key(line.key)
        if line.key and (fold.endswith("url") or WEB.search(line.value)):
            return "remote_url", plain_key(line.key)
    had = Counter(ini_problems(old, settings_file))
    for found in ini_problems(new, settings_file):
        if not had[found]:
            return found
        had[found] -= 1
    return None


def profile_problem(ini, game_ini):
    """(file, reason, what) for a profile's two INI texts, or None when the host would apply them as they are
    (the same render Game Studio and Keep with the world run)."""
    from .ark_studio_config import render
    from .preparation_io import PrepareError

    for file, text, settings_file in (("GameUserSettings.ini", ini, True), ("Game.ini", game_ini, False)):
        found = ini_problem(text, settings_file)
        if found is not None:
            return (file, *found)
    try:
        render(str(ini or ""), str(game_ini or ""), {}, [])
    except PrepareError:
        return "GameUserSettings.ini", "malformed", ""
    return None
