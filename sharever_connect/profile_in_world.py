"""What a settings or world profile changes in a world (Use in a world, 0.5.5): one file, one step.

A profile holds every setting as an INI line. A world keeps ARK's ordinary settings as values of their own (its
Settings tab), and the host writes those over a line of the same name. So a profile's ordinary settings go in as such
values, checked and read as the Settings tab reads an import; every other line goes in as a line. ``plan`` works that
out once, for the preview and for what is sent."""

from dataclasses import dataclass, field

FILES = (("iniOverrides", "GameUserSettings.ini"), ("gameIniOverrides", "Game.ini"))


@dataclass(frozen=True)
class Plan:
    settings: dict                               # {key: value} the world gets, as worlds/update takes them
    changes: tuple                               # (name, what counts now or None, the new value) of the ones that change
    kept: tuple                                  # (name, what stays): the profile's value isn't one the setting takes
    texts: dict                                  # {"iniOverrides": text}: the texts to send
    old: dict = field(default_factory=dict)      # {"iniOverrides": the world's lines to compare with}
    new: dict = field(default_factory=dict)      # and the profile's; "" when it has none besides settings
    creatures: bool = False                      # which wild creatures come, or can be tamed, changes


def words(value):
    """A value as the window shows it: On, 15, 0.01."""
    if value is None or value == "":
        return "not set"
    if isinstance(value, bool):
        return "On" if value else "Off"
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def known_settings(map_id=None):
    """{(file, section, key): Setting}: what the Settings tab of a world on ``map_id`` can change."""
    from .ark_catalog import catalog
    from .parity import SECRET_KEYS
    return {(item.file, item.section.casefold(), item.key.casefold()): item
            for item in catalog().form(map_id) if item.key not in SECRET_KEYS}


def has_lines(doc):
    return any(line.key for line in doc.lines)


def drop(doc, gone):
    """``doc`` without the lines ``gone`` names (their identities), and without a header that has nothing under it
    now. Every other line stays as it is."""
    emptied = {section for section, _key in gone if any(line.identity == (section, _key) for line in doc.lines)}
    doc.lines = [line for line in doc.lines if line.identity not in gone]
    held = {line.section.casefold() for line in doc.lines if not line.header and line.raw.strip()}
    doc.lines = [line for line in doc.lines if line.section.casefold() not in emptied - held]


def plan(ini, game_ini, world, take_out=()):
    """The Plan for a profile's two texts in ``world`` (worlds/get's reply). ``take_out``: the names of the texts the
    player clears. What the profile doesn't name stays as it is; its other lines replace the world's other lines."""
    from .ark_catalog import typed_value
    from .ark_studio_config import Ini
    known = known_settings(world.get("mapId"))
    typed = world.get("settings") if isinstance(world.get("settings"), dict) else {}
    settings, changes, kept, texts, old, new = {}, [], [], {}, {}, {}
    for (name, file), text in zip(FILES, (ini, game_ini)):
        mine, theirs = Ini(str(text or "")), Ini(str(world.get(name) or ""))

        def setting(line, file=file):
            return known.get((file, *line.identity)) if line.key else None

        lines = {line.identity: line for line in theirs.lines if setting(line) is not None}   # the last one counts
        gone = set()
        for line in mine.lines:
            item = setting(line)
            if item is None:
                continue
            now = typed.get(item.key)
            if now is None and line.identity in lines:
                now = read(item, lines[line.identity].value.strip(), typed_value)
            elif now is None and item.default is not None:
                now = read(item, item.default, typed_value)
            try:
                value = typed_value(item, line.value.strip())
            except ValueError:
                if item.key not in typed:
                    continue                     # as before: a line the player sees among the lines
                kept.append((item.label, now))   # the world's own value counts in the game, not this line
                gone.add(line.identity)
                continue
            settings[item.key] = value
            gone.add(line.identity)
            if now != value:
                changes.append((item.label, now, value))
        drop(mine, gone)
        # The world's own lines for these settings go, and any its typed value covers already: they did nothing.
        dead = gone | {identity for identity in lines if known[(file, *identity)].key in typed}
        full = theirs.text()
        drop(theirs, gone)
        rest = theirs.text()
        drop(theirs, dead)
        old[name], new[name] = theirs.text(), ""
        if has_lines(mine):
            for identity, line in lines.items():   # settings the profile doesn't name stay, on or off a form
                if identity not in dead and not mine.find(identity):
                    mine.put(line.section, line.key, line.value, raw=line.raw)
            texts[name] = new[name] = mine.text()
        elif name in take_out:
            texts[name] = ""
        elif rest != full:
            texts[name] = rest
    game = FILES[1][0]
    return Plan(settings, tuple(changes), tuple(kept), texts, old, new,
                game in texts and living(world.get(game)) != living(texts[game]))


def living(text):
    """What a Game.ini text says about which wild creatures come and which can be tamed."""
    from .creature_rules import read as rules
    found = rules(text)
    return found.off, found.replaced, found.common, found.untameable


def read(item, text, typed_value):
    """A line's or a default's text as its value; words that aren't one stay words."""
    try:
        return typed_value(item, text)
    except ValueError:
        return str(text)
