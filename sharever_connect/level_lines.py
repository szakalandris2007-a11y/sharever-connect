"""How high characters and tames can level, as two plain numbers (0.5.6, the owner: "can this be an easy setting?").

ARK has no such setting: the caps come out of four Game.ini lines. ``LevelExperienceRampOverrides`` lists the
experience every level needs (the first line is the players', the second the tames': the order is the meaning), and
``OverrideMaxExperiencePoints…`` must let that much be earned. A character's list has an entry for each level after the
first and for the 115 ARK keeps for bosses, notes and runes; a tame's has one for each extra level.

The board (views/settings_board) shows ``CHARACTER`` and ``TAME`` like any other setting; they are kept in a world's
Game.ini lines, never among its settings. Lines somebody pasted show as the level they give and stay as they are until
that number is changed.
"""

import re

from .ark_catalog import Setting

CHARACTER, TAME = "@CharacterLevel", "@TameLevels"
KEYS = (CHARACTER, TAME)
FILE, SECTION = "Game.ini", "/script/shootergame.shootergamemode"
RAMP = "LevelExperienceRampOverrides"
CAPS = {CHARACTER: "OverrideMaxExperiencePointsPlayer", TAME: "OverrideMaxExperiencePointsDino"}
USUAL = {CHARACTER: 105, TAME: 88}
RESERVED = 115                 # a character's last levels: bosses 75, Alpha Pygocentrus 15, notes 10, runes 10, Chibis 5
LIMITS = {CHARACTER: (10, 1000), TAME: (1, 1000)}

# ARK's own experience for each level, as far as every step differs; after that each one costs the same
PLAYER_XP = (
    5, 20, 40, 70, 120, 190, 270, 360, 450, 550, 660, 780, 910, 1050, 1200, 1360, 1530, 1710, 1900, 2100,
    2310, 2530, 2760, 3000, 3250, 3510, 3780, 4060, 4350, 4650, 4960, 5280, 5610, 5950, 6300, 6660, 7030,
    7410, 7800, 8200, 8610, 9030, 9460, 9900, 10350, 10810, 11280, 11760, 12250, 12750, 13260, 13780, 14310,
    14850, 15400, 15960, 16530, 17110, 17700, 18850, 21078, 22448, 23908, 25462, 27499, 30249, 34786, 40004,
    46805, 54762, 63714, 73000, 85000, 98000, 112000, 127500, 144500, 163500, 184500, 207500, 232570,
    259896, 289681, 323189, 360886, 403318, 451484, 506186, 566358, 632547, 705354, 785442, 873538, 971538,
    1083538, 1213538, 1368538, 1558538, 1798538, 2098538, 2468538, 2918538, 3458538, 4098538, 4208538,
    4333538, 4478538, 4648538, 4848538, 5083538, 5358538, 5678538, 6048538, 6473538, 6873538, 7273538,
    7673538, 8073538, 8473538, 8873538, 9273538, 9673538, 10073540, 10473540, 10873540, 11273540, 11673540,
    12073540, 12473540)
PLAYER_STEP = 500_000
TAME_XP = (
    10, 30, 60, 100, 150, 210, 280, 360, 450, 550, 660, 780, 910, 1050, 1200, 1360, 1530, 1710, 1900, 2100,
    2310, 2530, 2760, 3000, 3250, 3510, 3780, 4060, 4350, 4650, 4960, 5280, 5610, 5950, 6545, 7199, 7919,
    8711, 9582, 10540, 11594, 12985, 14933, 17173, 19749, 23106, 27106, 31506, 36006, 41000, 47000, 55000,
    65000, 80000, 98000, 120000, 150000, 185000, 225000, 275000, 340000, 415000, 500000, 600000, 730000,
    900000, 1115000, 1380000, 1700000, 2080000)
TAME_STEP = 252_000

SETTINGS = {
    CHARACTER: Setting(CHARACTER, "integer", FILE, SECTION, "Highest character level", "Players", "quick",
                       "Levels from bosses and notes come on top. Never set it below a level somebody already has.",
                       str(USUAL[CHARACTER]), False, engine_range=LIMITS[CHARACTER]),
    TAME: Setting(TAME, "integer", FILE, SECTION, "Extra levels for tames", "Creatures", "quick",
                  "How many levels a tame can gain. Never set it below what a tame already gained.",
                  str(USUAL[TAME]), False, engine_range=LIMITS[TAME]),
}


def ramp(key, value):
    """The experience for every entry ``value`` needs."""
    known, step, count = ((PLAYER_XP, PLAYER_STEP, value - 1 + RESERVED) if key == CHARACTER
                          else (TAME_XP, TAME_STEP, value))
    return [known[index] if index < len(known) else known[-1] + step * (index - len(known) + 1)
            for index in range(count)]


def cap(key, value):
    """The most experience that has to be allowed for ``value``."""
    return ramp(key, value)[-1] + 1


def line_of(numbers):
    return "(" + ",".join(f"ExperiencePointsForLevel[{index}]={number}" for index, number in enumerate(numbers)) + ")"


def level_of(key, line):
    """The level a ramp line gives, or None for one that gives none."""
    count = len(re.findall(r"ExperiencePointsForLevel\[\d+\]\s*=", line, re.IGNORECASE))
    value = count + 1 - RESERVED if key == CHARACTER else count
    return value if value >= 1 else None


def read(entries):
    """{CHARACTER: level, TAME: levels} that ((key, text), ...) lines give; without what is ARK's own."""
    ramps = [text for key, text in entries if plain(key) == RAMP.casefold()]
    found = {key: level_of(key, line) for key, line in zip(KEYS, ramps)}
    return {key: value for key, value in found.items() if value is not None and value != USUAL[key]}


def changed(entries, wanted):
    """The ((key, text), ...) lines about levels once ``wanted`` ({CHARACTER: a level, or None for ARK's own}) is in
    them; what ``wanted`` doesn't name stays as it is written."""
    ramps = dict(zip(KEYS, [text for key, text in entries if plain(key) == RAMP.casefold()]))
    caps = {key: next((text for name, text in entries if plain(name) == CAPS[key].casefold()), None) for key in KEYS}
    for key, value in wanted.items():
        numbers = ramp(key, value) if value is not None and value != USUAL[key] else None
        ramps[key] = line_of(numbers) if numbers else None
        caps[key] = str(numbers[-1] + 1) if numbers else None
    numbers = ramp(CHARACTER, USUAL[CHARACTER])
    if ramps.get(TAME) and not ramps.get(CHARACTER):   # the tames' line is only theirs as the second one
        ramps[CHARACTER], caps[CHARACTER] = line_of(numbers), caps[CHARACTER] or str(numbers[-1] + 1)
    elif not ramps.get(TAME) and ramps.get(CHARACTER) == line_of(numbers):   # it only held that place
        ramps[CHARACTER] = caps[CHARACTER] = None
    return ([(CAPS[key], caps[key]) for key in KEYS if caps[key]]
            + [(RAMP, ramps[key]) for key in KEYS if ramps.get(key)])


def plain(key):
    return str(key).lstrip("+-.!").strip().casefold()


OURS = {RAMP.casefold(), *(name.casefold() for name in CAPS.values())}


# A world's Game.ini text
def in_text(text):
    from .ark_studio_config import Ini
    return read([(line.key, line.value) for line in Ini(str(text or "")).lines if line.key is not None])


def text_with(text, wanted):
    """``text`` (a gameIniOverrides) with ``wanted`` in it; every line about something else stays as it was."""
    from .ark_studio_config import Ini
    doc = Ini(str(text or ""))
    entries = [(line.key, line.value) for line in doc.lines if line.key is not None]
    doc.lines = [line for line in doc.lines if line.key is None or plain(line.key) not in OURS]
    for key, value in changed(entries, wanted):
        doc.put(SECTION, key, value, raw=f"{key}={value}")
    out = doc.text()
    return out + (doc.eol if out and not out.endswith(("\n", "\r")) else "")


# A draft's or a profile's other lines: ((file, section, key, text), ...)
def in_other(other):
    return read([(key, text) for _file, _section, key, text in other or ()])


def without(other):
    return tuple(entry for entry in other or () if plain(entry[2]) not in OURS)


def other_with(other, wanted):
    if in_other(other) == {key: value for key, value in wanted.items() if value not in (None, USUAL[key])}:
        return tuple(other or ())
    entries = [(key, text) for _file, _section, key, text in other or ()]
    return without(other) + tuple((FILE, SECTION, key, text) for key, text in changed(entries, {**dict.fromkeys(KEYS), **wanted}))
