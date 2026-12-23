"""One check for INI lines that come from somewhere else (0.5.0 security): a shared or community settings profile,
lines kept with a world, an imported server's INIs.

``SECRET_KEY`` is the one case-insensitive pattern for keys that hold a secret: passwords, RCON, web addresses,
tokens, API and licence keys, webhooks (a mod's own section holds ApiKey, LicenseKey, MysqlPass, DbPass, AuthKey,
Webhook, BotKey). Such a line never leaves this PC and never comes into a world from a profile.

``ini_problem`` names the first line Game Studio would refuse at render (ark_studio_config._validate_raw: host
keys, *URL keys, web addresses, malformed lines, \\0 and \\x1a, repeated single keys, engram points per level
that aren't up to 200 whole numbers from 0 to 999 in Game.ini), so a profile that would stop
a world from starting is refused before anything is written."""

import re
from collections import Counter

# "pass" only as a word's end or "password" ("PassiveTameIntervalMultiplier" is a real ARK setting).
SECRET_KEY = re.compile(r"pass(?:word)?(?![a-z])|pwd|rcon|url|token|secret|key$|apikey|auth|webhook|license|"
                        r"credential", re.IGNORECASE)
WEB = re.compile(r"https?://", re.IGNORECASE)


def plain_key(key):
    return str(key or "").strip().lstrip("+-.!").strip()


def is_secret(key):
    """True for a key whose value is a secret or a web address (see SECRET_KEY)."""
    return bool(SECRET_KEY.search(plain_key(key)))


def secret_names(texts):
    """The names of the secret keys in ``texts`` (INI documents), each once, in file order. Names only."""
    from .ark_studio_config import Ini
    names, seen = [], set()
    for text in texts:
        for line in Ini(str(text or "")).lines:
            if line.key and is_secret(line.key) and plain_key(line.key).casefold() not in seen:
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
    from .ark_studio_config import _MODS, _PROTECTED, _VERSION, SETTINGS, Ini, _structured, engram_refused
    from .preparation_io import PrepareError

    text = str(text or "")
    if re.search(r"[\0\x1a]", text):
        bad = next(line for line in text.splitlines() if re.search(r"[\0\x1a]", line))
        return "malformed", re.sub(r"[\0-\x1f]", "?", bad)[:120]
    doc = Ini(text)
    for line in doc.lines:
        if line.key is None:
            if not line.header and line.raw.strip() and not line.raw.lstrip().startswith((";", "#")):
                return "malformed", line.raw.strip()[:120]
            continue
        key = plain_key(line.key)
        fold = key.casefold()
        if fold.endswith("url"):
            return "remote_url", key
        if is_secret(key):
            return "secret", key
        if (fold in _PROTECTED or fold == "activemods" and (line.identity != _MODS or not settings_file)
                or line.identity == _VERSION):
            return "host_owned", key
        if WEB.search(line.value):
            return "remote_url", key
        if line.value.lstrip().startswith("("):
            try:
                _structured(line.value)
            except PrepareError:
                return "malformed", line.raw.strip()[:120]
    counts = Counter(line.identity for line in doc.lines if line.identity)
    for (_section, fold), count in counts.items():
        definition = SETTINGS.get(fold)
        if count > 1 and (fold == "activemods" or definition and not definition["repeatable"]):
            return "repeated", definition["key"] if definition else fold
    if engram_refused(doc, settings_file=settings_file):   # the host refuses the whole start on these lines
        return "engram", SETTINGS["overrideplayerlevelengrampoints"]["key"]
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
