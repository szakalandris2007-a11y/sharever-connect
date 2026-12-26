"""ARK's settings as Worlds shows them (Worlds plan, step 0): what the server checks, plus what a person reads.

ark-studio-v2.json is the server's catalog v2 (key, type, file, section, game default, the maps a setting works
on). ark-catalog-labels-v1.json adds, by key, the website's label, category and tier, and the launch
switches' labels. ark-catalog-overrides-v1.json (planning, 15 Dec) then replaces labels and Help lines by key; a key
it doesn't name keeps the catalog's words. No file is ever written to a game file from here: this module only
describes, and the Sharever values below are shown, never written.

- 363 settings: 339 can be set on a form, 24 are INI lines only (repeatable; all but one structured). Two of the
  24 have an editor of their own: OverridePlayerLevelEngramPoints (one line per level, in level order), see
  ENGRAM_KEY, and PreventDinoTameClassNames (one line per creature), see creature_rules.
- Tiers: 16 quick (Settings tab), the rest in All settings; "advanced" rows sit there too, after a toggle.
- 12 categories. 5 settings work only on Ragnarok: other maps don't show them.
- 17 launch switches (Advanced).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
STUDIO = ASSETS / "ark-studio-v2.json"
LABELS = ASSETS / "ark-catalog-labels-v1.json"
OVERRIDES = ASSETS / "ark-catalog-overrides-v1.json"

CATEGORIES = ("Breeding", "Creatures", "Engrams & progression", "Loot & crafting", "Players", "PvP & rules",
              "Server", "Spawns", "Stats", "Structures", "Taming", "World")
# The Settings tab's quick parts, in the plan's order (rev35, "A Settings fül felépítése"). Playing together and
# Password are switches and a field the server and the host PC keep, not catalog rows.
QUICK_PARTS = (
    ("Progress", ("XPMultiplier", "TamingSpeedMultiplier", "HarvestAmountMultiplier")),
    ("Breeding", ("MatingIntervalMultiplier", "EggHatchSpeedMultiplier", "BabyMatureSpeedMultiplier")),
    ("World", ("DifficultyOffset", "DayCycleSpeedScale", "ResourcesRespawnPeriodMultiplier")),
    ("Players and rules", ("MaxPlayers", "serverPVE", "AllowThirdPersonPlayer", "ServerCrosshair",
                           "ShowMapPlayerLocation")),
    # 20 Dec (the owner): bigger stacks without a mod, and the carry weight that goes with them (items keep their
    # weight in the base game: there is no per-item weight multiplier, so a full stack gets heavier).
    ("Items and carrying", ("ItemStackSizeMultiplier", "PerLevelStatsMultiplier_Player[7]")),
)
SECRETS = ("ServerAdminPassword", "ServerPassword", "SpectatorPassword")
# What a new Sharever world starts with where that differs from ARK's own default (rev35, step 2 "How it plays":
# PvE and Steam Family Sharing are on by default), and the play styles' multipliers. Shown beside a setting; the
# world's real values come from the server, and nothing here is ever written to a game file.
NEW_WORLD = {"serverPVE": "True", "AllowSharedConnections": "True"}
PRESETS = {
    "relaxed": ("Relaxed with friends", {"XPMultiplier": "2", "TamingSpeedMultiplier": "3",
                                         "HarvestAmountMultiplier": "2"}),
    "boosted": ("Boosted", {"XPMultiplier": "3", "TamingSpeedMultiplier": "6", "HarvestAmountMultiplier": "4"}),
}
# build13 (the owner): New world's three ways to play. Game defaults sends nothing beyond its two switches; 1000x
# PvP is this fixed table (ARK: Survival Evolved's own settings only, no plugins; agreed 16 Dec); Custom starts
# from the game's defaults with every setting open. All three can be adjusted before the world is made.
WILD_DIFFICULTY = 10.0   # OverrideOfficialDifficulty: wild dinos up to level 30 x this (300; the owner chose 300)
PVP_1000 = {
    # GameUserSettings.ini
    "XPMultiplier": 1000.0, "TamingSpeedMultiplier": 1000.0, "HarvestAmountMultiplier": 1000.0,
    "ResourcesRespawnPeriodMultiplier": 0.1, "ItemStackSizeMultiplier": 100.0,
    "OverrideOfficialDifficulty": WILD_DIFFICULTY, "DifficultyOffset": 1.0,
    "PreventOfflinePvP": False, "StructureDamageMultiplier": 1.0, "TheMaxStructuresInRange": 10500,
    # Game.ini
    "MatingIntervalMultiplier": 0.001, "EggHatchSpeedMultiplier": 1000.0, "BabyMatureSpeedMultiplier": 1000.0,
    "BabyCuddleIntervalMultiplier": 0.001, "BabyImprintAmountMultiplier": 100.0, "LayEggIntervalMultiplier": 0.1,
    "CropGrowthSpeedMultiplier": 100.0, "SupplyCrateLootQualityMultiplier": 5.0, "FishingLootQualityMultiplier": 5.0,
}
# ARK's own value of a per-stat row (ark.wiki.gg's stat tables), which the site's catalog leaves blank: 1 unless
# named here. Every one was once shown as 1, so a tame's normal 0.2 health a level looked five
# times too low. The starting stats with 0 are the ones the game never raises.
PER_STAT = ("PerLevelStatsMultiplier_", "PlayerBaseStatMultipliers[")
STAT_DEFAULTS = {
    "PerLevelStatsMultiplier_DinoTamed[0]": "0.2", "PerLevelStatsMultiplier_DinoTamed[8]": "0.17",
    "PerLevelStatsMultiplier_DinoTamed_Add[0]": "0.14", "PerLevelStatsMultiplier_DinoTamed_Add[8]": "0.14",
    "PerLevelStatsMultiplier_DinoTamed_Affinity[0]": "0.44", "PerLevelStatsMultiplier_DinoTamed_Affinity[8]": "0.44",
    **{f"PlayerBaseStatMultipliers[{index}]": "0.0" for index in (6, 8, 9, 10, 11)},
}
# The catalog's text names two games; this is ARK: Survival Evolved.
GAME_DEFAULTS = {"HairGrowthSpeedMultiplier": "1.0"}
TICKS = re.compile(r"`([^`]*)`")


@dataclass(frozen=True)
class Setting:
    key: str
    type: str                 # "boolean", "integer", "float", "text" or "structured"
    file: str
    section: str
    label: str
    category: str
    tier: str                 # "quick", "all" or "advanced"
    help: str
    default: str | None       # the game's documented default, as text; None when the wiki gives none
    repeatable: bool
    maps: tuple = ()          # the maps it works on; () for every map
    suggested: tuple = ()     # quick sliders: (low, high, step)
    engine_range: tuple = ()  # (low, high) the game accepts, where the wiki gives one

    @property
    def on_form(self):
        """Settable on a form; the repeatable rows are INI lines only."""
        return not self.repeatable and self.type != "structured"

    def works_on(self, map_id):
        return not self.maps or map_id in self.maps

    def sharever_values(self):
        """[(where, value)]: what Sharever starts this setting at where that differs from ARK's documented
        default, e.g. [("New worlds", "On")] for PvE or [("Boosted", "3×")] for Experience. Display only."""
        found = []
        if self.key in NEW_WORLD and not same_value(NEW_WORLD[self.key], self.default, self.type):
            found.append(("New worlds", shown_value(NEW_WORLD[self.key], self.type)))
        for name, values in PRESETS.values():
            if self.key in values and not same_value(values[self.key], self.default, self.type):
                found.append((name, shown_value(values[self.key], self.type, multiplier=True)))
        return found

    def sharever_line(self):
        """One line for under the Help line, or "" when Sharever starts it at the game's default."""
        return " · ".join(f"{where}: {value}" for where, value in self.sharever_values())


@dataclass(frozen=True)
class LaunchSwitch:
    flag: str
    label: str
    help: str


def same_value(value, default, kind):
    if default is None:
        return False
    if kind == "boolean":
        return str(value).strip().lower() == str(default).strip().lower()
    try:
        return float(value) == float(default)
    except (TypeError, ValueError):
        return str(value).strip() == str(default).strip()


def shown_value(value, kind, multiplier=False):
    if kind == "boolean":
        return "On" if str(value).strip().lower() == "true" else "Off"
    if multiplier:
        number = float(value)
        return f"{number:g}×"
    return str(value)


def plain(text):
    """A Help line as the app prints it: the wiki's `code` marks gone, spaces tidied."""
    return " ".join(TICKS.sub(r"\1", text or "").replace("`", "").split())


@dataclass(frozen=True)
class Catalog:
    version: int
    settings: dict            # key -> Setting, in the server catalog's order
    switches: tuple
    maps: tuple               # ({"id", "name", "kind", "seed"}, ...)
    missing_labels: tuple     # keys the server knows that have no label row
    extra_labels: tuple       # label rows for keys the server doesn't know

    def setting(self, key):
        found = self.settings.get(key)
        if found is None:
            from . import battleye, level_lines   # Game.ini lines and a start option, not settings of ARK's
            found = {**level_lines.SETTINGS, battleye.KEY: battleye.SETTING}.get(key)
        return found

    def form(self, map_id=None):
        """The settings All settings lists: settable on a form, and on ``map_id`` (when given) only those that
        work there."""
        return [item for item in self.settings.values()
                if item.on_form and (map_id is None or item.works_on(map_id))]

    def by_category(self, map_id=None):
        groups = {name: [] for name in CATEGORIES}
        for item in self.form(map_id):
            groups.setdefault(item.category, []).append(item)
        return groups

    def quick_parts(self):
        return [(name, [self.settings[key] for key in keys]) for name, keys in QUICK_PARTS]

    def ini_only(self):
        return [item for item in self.settings.values() if not item.on_form]


def game_default(row):
    """The game's own default for a catalog row, as text, or None where nothing documents one."""
    key, given = row["key"], row.get("documentedDefault")
    if given is None and key.startswith(PER_STAT):
        return STAT_DEFAULTS.get(key, "1.0")
    return GAME_DEFAULTS.get(key, given)


def build(studio, labels, overrides=None):
    names = {key: dict(row) for key, row in labels.get("settings", {}).items()}
    flags = {flag: dict(row) for flag, row in labels.get("launchFlags", {}).items()}
    for table, section in ((names, "settings"), (flags, "launchFlags")):
        for key, words in ((overrides or {}).get(section) or {}).items():
            if key in table:   # by key; one the catalog doesn't know is left out (tests report it)
                table[key].update({part: words[part] for part in ("label", "help") if words.get(part)})
    settings = {}
    for row in studio["settings"]:
        key = row["key"]
        extra = names.get(key, {})
        settings[key] = Setting(
            key, row["type"], row["file"], row["section"], extra.get("label") or key, extra.get("category", ""),
            extra.get("tier", "all"), plain(extra.get("help", "")), game_default(row),
            bool(row.get("repeatable")), tuple(row.get("maps") or ()), tuple(extra.get("suggested") or ()),
            tuple(row.get("engineRange") or extra.get("engineRange") or ()))
    switches = tuple(LaunchSwitch(flag, flags.get(flag, {}).get("label") or flag,
                                  plain(flags.get(flag, {}).get("help", ""))) for flag in studio["launchFlags"])
    known = set(settings)
    return Catalog(studio.get("catalogVersion", 0), settings, switches, tuple(studio.get("maps", ())),
                   tuple(sorted(known - set(names))), tuple(sorted(set(names) - known)))


@lru_cache(maxsize=1)
def catalog():
    return build(json.loads(STUDIO.read_text(encoding="utf-8-sig")), json.loads(LABELS.read_text(encoding="utf-8")),
                 json.loads(OVERRIDES.read_text(encoding="utf-8")))


# What sharever.app accepts for a setting (build13: worlds/create came back 400 invalid_request because Connect
# sent "True" and "2" as text). A port of the site's checkValue: booleans are true/false, numbers are JSON
# numbers inside the game's range (integers whole), text one line of at most 500 characters, and the key must
# be one the catalog knows (any case). Anything it would refuse is caught here, with a reason, before sending.
TEXT_LIMIT = 500
# Below a setting's lowest value, said plainly (23 Dec: ARK reads an experience cap of 0 as a cap of 0).
TOO_LOW = {
    "OverrideMaxExperiencePointsPlayer": "Use at least 1, or leave empty for no cap.",
    "OverrideMaxExperiencePointsDino": "Use at least 1, or leave empty for no cap.",
    "AutoSavePeriodMinutes": "Use at least 1 minute.",
}
LIST_ONLY = "This setting is a list of lines, not one value."
TRUE_WORDS, FALSE_WORDS = ("true", "1", "on", "yes"), ("false", "0", "off", "no")


def typed_value(setting, value):
    """``value`` (text from an ini, a preset or a field, or already typed) as the site wants it for ``setting``,
    or raises ValueError with the reason a player can read."""
    kind = setting.type
    if not setting.on_form:   # a repeated or structured line (engram points per level): never one value
        raise ValueError(LIST_ONLY)
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        word = str(value).strip().lower()
        if word in TRUE_WORDS:
            return True
        if word in FALSE_WORDS:
            return False
        raise ValueError("Choose On or Off.")
    if kind in ("float", "integer"):
        if isinstance(value, bool):
            raise ValueError("Enter a number.")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("Enter a number.") from None
        if number != number or number in (float("inf"), float("-inf")):
            raise ValueError("Enter a number.")
        if kind == "integer":
            if number != int(number):
                raise ValueError("Enter a whole number.")
            number = int(number)
        elif isinstance(value, int):
            number = value
        if setting.engine_range:
            low, high = setting.engine_range
            if low is not None and number < low:
                raise ValueError(TOO_LOW.get(setting.key) or (
                    f"Keep it at {low:g} or more." if high is None or high >= 1_000_000
                    else f"Keep it between {low:g} and {high:g}."))
            if high is not None and number > high:
                raise ValueError(f"Keep it at {high:g} or less." if low is None else f"Keep it between {low:g} and {high:g}.")
        return number
    text = str(value)
    if "\n" in text or "\r" in text:
        raise ValueError("Keep it to one line.")
    if len(text) > TEXT_LIMIT:
        raise ValueError(f"Keep it to {TEXT_LIMIT} characters.")
    return text


def typed_settings(values, current=None):
    """(typed settings, {key: reason}) for a settings object: each key under the catalog's own spelling, each
    value typed; keys the catalog doesn't know and values it would refuse go in the second part, not the first."""
    current = current or catalog()
    known = {key.casefold(): item for key, item in current.settings.items()}
    typed, problems = {}, {}
    for key, value in (values or {}).items():
        setting = known.get(str(key).casefold())
        if setting is None:
            problems[key] = "Sharever doesn’t know this setting."
            continue
        try:
            typed[setting.key] = typed_value(setting, value)
        except ValueError as reason:
            problems[setting.key] = str(reason)
    return typed, problems


# Engram points per level ---------------------------------------------------------------------------
# OverridePlayerLevelEngramPoints is one Game.ini line per player level, in level order (the first line is level
# 1's points). Sent as one number it set level 1's points and nothing else, so it is never a setting: it travels
# as raw lines in a world's gameIniOverrides, the way resource rows do (sharever.app 8d59454: structured,
# repeatable, at most 200 lines, each a whole number from 0 to 999).
ENGRAM_KEY = "OverridePlayerLevelEngramPoints"
ENGRAM_FILE, ENGRAM_SECTION = "Game.ini", "/script/shootergame.shootergamemode"
ENGRAM_LEVELS, ENGRAM_MOST = 200, 999


def engram_points(values):
    """``values`` as a list of points per level, or raises ValueError with words a player can read."""
    points = []
    for value in values:
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            raise ValueError("Engram points are whole numbers.") from None
        if isinstance(value, bool) or not 0 <= number <= ENGRAM_MOST:
            raise ValueError(f"Keep engram points between 0 and {ENGRAM_MOST}.")
        points.append(number)
    if len(points) > ENGRAM_LEVELS:
        raise ValueError(f"Engram points can be set for up to {ENGRAM_LEVELS} levels.")
    return points


def engram_lines(points):
    """The Game.ini lines for ``points``, one per level in level order; none for the game's default."""
    return [f"{ENGRAM_KEY}={number}" for number in engram_points(points)]


def is_engram(key):
    return str(key).lstrip("+-.!").strip().casefold() == ENGRAM_KEY.casefold()


def engram_in_text(text):
    """The points per level that a gameIniOverrides text holds, in line order ([] for none). Lines that aren't
    whole numbers from 0 to 999 are left out, as the host refuses them."""
    from .ark_studio_config import Ini
    found = []
    for line in Ini(str(text or "")).lines:
        if line.key is not None and is_engram(line.key):
            try:
                found.extend(engram_points([line.value]))
            except ValueError:
                continue
    return found[:ENGRAM_LEVELS]


def text_with_engram(text, points):
    """``text`` (a gameIniOverrides) with its engram lines replaced by ``points``' lines, in level order under
    Game.ini's game mode section; every other line stays as it was."""
    from .ark_studio_config import Ini
    doc = Ini(str(text or ""))
    doc.lines = [line for line in doc.lines if line.key is None or not is_engram(line.key)]
    for number in engram_points(points):
        doc.put(ENGRAM_SECTION, ENGRAM_KEY, str(number), raw=f"{ENGRAM_KEY}={number}")
    out = doc.text()
    return out + (doc.eol if out and not out.endswith(("\n", "\r")) else "")


def engram_in_other(other):
    """The points per level among a profile's or a draft's other lines ((file, section, key, text), ...)."""
    found = []
    for _file, _section, key, text in other or ():
        if is_engram(key):
            try:
                found.extend(engram_points([text]))
            except ValueError:
                continue
    return found[:ENGRAM_LEVELS]


def other_with_engram(other, points):
    """``other`` with its engram lines replaced by ``points``' (after the lines that stay)."""
    kept = tuple(entry for entry in other or () if not is_engram(entry[2]))
    return kept + tuple((ENGRAM_FILE, ENGRAM_SECTION, ENGRAM_KEY, str(number)) for number in engram_points(points))
