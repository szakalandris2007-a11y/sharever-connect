"""Which ARK settings get a slider, and on what scale (20 Dec, the owner: "more things could be sliders").

Every multiplier gets a slider on a logarithmic scale (0.5× and 2× sit as far from 1× as 0.25× and 4× do), with
a mark at the game's default. A bounded number (a level, a cap, an interval with a sensible top) gets a straight
slider over its range. A number with no sensible top (an experience cap, an expiry in seconds) and every list
keeps a plain field. The number box beside a slider always takes any value the game accepts: the slider only
covers the usual range, and widens to show a value past it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

LOG_LOW, LOG_HIGH = 0.1, 100.0      # a multiplier's usual range; widened to fit the value shown
LOG_STEPS = 1000                     # slider positions across a logarithmic range
MULTIPLIER = re.compile(r"(Multipliers?(_\w+)?\[\d+\]|Multiplier|Mult|SpeedScale)$")
# Strengths whose names don't say so: 1 is the game's normal.
ALSO_MULTIPLIERS = {"VolcanoIntensity", "WorldBuffScalingEfficacy", "ResourceNoReplenishRadiusPlayers",
                    "ResourceNoReplenishRadiusStructures"}

# Bounded numbers: (low, high, step). Only settings whose meaning and usual range are certain.
BOUNDS = {
    "DifficultyOffset": (0.0, 1.0, 0.01),
    "OverrideOfficialDifficulty": (1.0, 15.0, 0.5),
    "MaxPlayers": (1, 100, 1),
    "AutoSavePeriodMinutes": (1, 60, 1),
    "KickIdlePlayersPeriod": (300, 7200, 60),
    "MaxTamedDinos": (0, 10000, 100),
    "MaxPersonalTamedDinos": (0, 1000, 10),
    "MaxNumberOfPlayersInTribe": (0, 100, 1),
    "MaxAlliancesPerTribe": (0, 20, 1),
    "MaxTribesPerAlliance": (0, 20, 1),
    "TheMaxStructuresInRange": (0, 20000, 100),
    "MaxPlatformSaddleStructureLimit": (0, 200, 5),
    "PersonalTamedDinosSaddleStructureCost": (0, 100, 1),
    "StructurePickupHoldDuration": (0.0, 10.0, 0.1),
    "StructurePickupTimeAfterPlacement": (0, 300, 5),
    "PreventOfflinePvPInterval": (0, 3600, 30),
    "TribeNameChangeCooldown": (0, 1440, 5),
    "MaxTributeDinos": (0, 500, 1),
    "MaxTributeItems": (0, 500, 1),
    "MaxHexagonsPerCharacter": (0, 100000, 500),
    "MaxTributeCharacters": (0, 50, 1),
    "ChatLogMaxAgeInDays": (1, 60, 1),
    "UnicornSpawnInterval": (1, 168, 1),
    "Duration": (0, 120, 1),
    "MaxTribeLogs": (0, 2000, 50),
    "LimitTurretsNum": (0, 500, 5),
    "StructureDamageRepairCooldown": (0, 600, 10),
    "CryopodNerfDuration": (0, 600, 5),
    "NPCNetworkStasisRangeScalePlayerCountStart": (0, 100, 1),
    "NPCNetworkStasisRangeScalePlayerCountEnd": (0, 100, 1),
    "NPCNetworkStasisRangeScalePercentEnd": (0.0, 1.0, 0.01),
    "EnableAFKKickPlayerCountPercent": (0.0, 1.0, 0.01),
    "CryopodNerfIncomingDamageMultPercent": (0.0, 1.0, 0.01),
    "PreventOfflinePvPConnectionInvincibleInterval": (0, 120, 1),
}
SLIDER_SPAN = 100_000   # a range wider than this (an experience cap up to 2,147,483,647) keeps a plain field

# What a typed value does in the game, said next to the field (23 Dec, the owner: "at 0, is there no cap or a cap of
# 0?"). Only what ARK's documentation says (sharever.app 8d59454): (test, words) per key, the first that fits.
def _zero(value):
    return value == 0


OFF = ((_zero, "Off"),)
PER_STAT = ((_zero, "The game uses 1×. Use 0.01 to nearly turn off"),)
VALUE_HINTS = {
    "MaxPersonalTamedDinos": ((_zero, "No limit"),),
    "MaxNumberOfPlayersInTribe": ((_zero, "No limit"), (lambda value: value == 1, "No tribes")),
    "TributeDinoExpirationSeconds": ((_zero, "Game default"),),
    "TributeItemExpirationSeconds": ((_zero, "Game default"),),
    "OverrideOfficialDifficulty": OFF,
    "ServerAutoForceRespawnWildDinosInterval": OFF,
    "AutoDestroyOldStructuresMultiplier": OFF,
    "StructureDamageRepairCooldown": ((_zero, "No cooldown"),),
    "StructurePickupHoldDuration": ((_zero, "Instant"),),
    "BabyImprintingStatScaleMultiplier": ((_zero, "Imprinting has no effect"),),
    "MaxStructuresToProcess": ((_zero, "All"),),
    "VolcanoIntensity": ((lambda value: value < 0.5, "0.25 or more; 0.5 or more in multiplayer"),),
    "VolcanoInterval": ((_zero, "Game default"),),
    "ChatLogFileSplitIntervalSeconds": ((lambda value: value < 45, "The game raises this to 45"),),
    "ChatLogFlushIntervalSeconds": ((lambda value: value < 15, "The game raises this to 15"),),
}
PER_STAT_KEYS = ("PlayerBaseStatMultipliers[", "PerLevelStatsMultiplier_")
# Settings with no value of their own in the game: what an empty field means, under the name.
EMPTY_NOTES = {
    "OverrideMaxExperiencePointsPlayer": "Empty: no cap (game default)",
    "OverrideMaxExperiencePointsDino": "Empty: no cap (game default)",
    "MaxAlliancesPerTribe": "Empty: not set (game default)",
    "MaxTribesPerAlliance": "Empty: not set (game default)",
    "ExcludeItemIndices": "Empty: no item is removed (game default)",
}
NO_CAP = "No cap · game default"


def value_hint(setting, value):
    """What ``value`` does in the game ("No limit", "Off"), or "" where the documentation says nothing."""
    if value is None or isinstance(value, (bool, str)):
        return ""
    rules = VALUE_HINTS.get(setting.key) or (PER_STAT if setting.key.startswith(PER_STAT_KEYS) else ())
    return next((words for test, words in rules if test(value)), "")


def empty_note(setting):
    return EMPTY_NOTES.get(setting.key, "")


def placeholder(setting):
    """The grey words in an empty number field: "Game default: 15", "No cap · game default" or "Game default"."""
    if setting.key.startswith("OverrideMaxExperiencePoints"):
        return NO_CAP
    value = default_number(setting)
    if value is None:
        return "Game default"
    return f"Game default: {int(value) if value == int(value) else format(value, 'g')}"


def default_number(setting):
    """The game's documented default as a number (1 for a per-stat multiplier the catalog leaves blank), or
    None."""
    value = number(setting.default)
    if value is None and setting.default is None and is_multiplier(setting):
        return 1.0
    return None if value is None or value != value or abs(value) > 1e12 else value


DEFAULT_LINE = re.compile(r"\s*Default:\s*-?[\d.,]+\s*\.?\s*$")


@dataclass(frozen=True)
class Spec:
    kind: str          # "log" or "linear"
    low: float
    high: float
    step: float        # linear only
    mark: float | None   # the game's default, marked on the slider

    # Slider positions (whole numbers) and values
    def positions(self):
        if self.kind == "log":
            return 0, LOG_STEPS
        return 0, max(1, round((self.high - self.low) / self.step))

    def to_position(self, value):
        low, high = self.positions()
        if value is None:
            return low
        if self.kind == "log":
            if value <= self.low:
                return low
            if value >= self.high:
                return high
            share = math.log(value / self.low) / math.log(self.high / self.low)
            return round(share * LOG_STEPS)
        return min(high, max(low, round((value - self.low) / self.step)))

    def to_value(self, position, integer=False):
        if self.kind == "log":
            value = self.low * (self.high / self.low) ** (position / LOG_STEPS)
            value = nice(value)
        else:
            value = self.low + position * self.step
            value = round(value, decimals(self.step))
        return int(round(value)) if integer else value


def decimals(step):
    text = f"{step:g}"
    return len(text.split(".")[1]) if "." in text else 0


def nice(value):
    """A value a slider stops at: two significant figures (0.25, 1.5, 12, 350), so dragging never shows
    1.0471285."""
    if value <= 0:
        return 0.0
    digits = 2 - int(math.floor(math.log10(value))) - 1
    return round(value, max(0, digits)) if digits > 0 else float(round(value, digits))


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def is_multiplier(setting):
    if setting.key in BOUNDS or setting.type != "float":
        return False
    return setting.key in ALSO_MULTIPLIERS or bool(MULTIPLIER.search(setting.key))


def spec_for(setting, *values):
    """The slider for ``setting``, or None for a plain field. ``values`` (the value shown, a preset's) widen a
    multiplier's range so the slider can show them."""
    if setting.type not in ("float", "integer"):
        return None
    mark = number(setting.default)
    if mark is None and is_multiplier(setting):
        mark = 1.0   # a per-stat multiplier the catalog leaves blank: the game's normal is 1
    shown = [v for v in (number(v) for v in values) if v is not None]
    if is_multiplier(setting):
        low, high = LOG_LOW, LOG_HIGH
        if setting.engine_range and None not in setting.engine_range:
            engine_low, engine_high = setting.engine_range
            if engine_low > 0:
                low = max(low, engine_low)
            high = min(high, engine_high)
        for value in shown + ([mark] if mark else []):
            if value > high:
                high = 10 ** math.ceil(math.log10(value))
            elif 0 < value < low:
                low = 10 ** math.floor(math.log10(value))
        return Spec("log", float(low), float(high), 0.0, mark if mark and mark > 0 else None)
    if setting.key in BOUNDS:
        low, high, step = BOUNDS[setting.key]
    elif setting.suggested:
        low, high, step = setting.suggested
    elif (setting.engine_range and None not in setting.engine_range
          and setting.engine_range[1] - setting.engine_range[0] <= SLIDER_SPAN):
        low, high = setting.engine_range
        step = 1 if setting.type == "integer" else (high - low) / 100
    else:
        return None
    if setting.type == "integer":
        step = max(1, round(step))
    for value in shown:   # a value past the usual top: the slider reaches it
        if value > high:
            high = value
        elif value < low:
            low = value
    return Spec("linear", float(low), float(high), float(step), mark)


def help_without_default(text):
    """The Help line without its closing "Default: 1.0." (the default shows by the control instead)."""
    return DEFAULT_LINE.sub("", text or "").rstrip()


def shown_default(setting):
    """"1×", "5000", "Off": the game's default as the row shows it, or ""."""
    if setting.default is None:
        return "1×" if is_multiplier(setting) else ""
    if setting.type == "boolean":
        return "On" if str(setting.default).strip().lower() == "true" else "Off"
    value = number(setting.default)
    if value is None:
        return str(setting.default)
    if value != value or abs(value) > 1e12:
        return str(setting.default)
    text = f"{int(value):,}" if value == int(value) and abs(value) >= 1e6 else f"{value:g}"   # never "2e+09"
    return f"{text}×" if is_multiplier(setting) else text
