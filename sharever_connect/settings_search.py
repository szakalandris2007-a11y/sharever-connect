"""Finds ARK settings the way people ask for them (0.5.6).

Three ways in, best first: the setting's own name, other words for the same thing ("gather", "3rd person"), and
words with a typing mistake ("taiming"). A plain search by letters found nothing for 18 of 94 usual searches and
put "expire after" under "xp". To teach it a word, add it to SAME; nothing else needs a change."""
from __future__ import annotations

import re

from . import matching
from .simple_settings import name_of

# Other words people use -> the settings they mean, the likeliest first.
SAME = (
    ("xp|exp|experience|xp rate|level faster|leveling|levelling",
     ("XPMultiplier", "KillXPMultiplier", "HarvestXPMultiplier", "CraftXPMultiplier")),
    ("max level|level cap|player level|character level|highest level",
     ("@CharacterLevel", "@TameLevels", "OverrideOfficialDifficulty", "OverrideMaxExperiencePointsPlayer",
      "LevelExperienceRampOverrides", "OverrideMaxExperiencePointsDino")),
    ("tame level|tame levels|extra levels|level up tames",
     ("@TameLevels", "bUseDinoLevelUpAnimations", "OverrideMaxExperiencePointsDino")),
    ("level|levels|dino level|wild level|wild dino level|difficulty|harder|hard|150",
     ("OverrideOfficialDifficulty", "@CharacterLevel", "@TameLevels", "DifficultyOffset",
      "LevelExperienceRampOverrides")),
    ("harvest|gather|gathering|farm|farming|resources|wood|stone|metal|berries|fiber|thatch|hide|"
     "flint",
     ("HarvestAmountMultiplier", "ResourcesRespawnPeriodMultiplier", "HarvestHealthMultiplier",
      "PlayerHarvestingDamageMultiplier", "DinoHarvestingDamageMultiplier")),
    ("tame|taming|tame speed|tame faster|taming speed|knockout",
     ("TamingSpeedMultiplier", "PassiveTameIntervalMultiplier", "WildDinoTorporDrainMultiplier")),
    ("breed|breeding|baby|babies|raise|raising|grow|growth|mature|maturation|grow up",
     ("BabyMatureSpeedMultiplier", "EggHatchSpeedMultiplier", "MatingIntervalMultiplier",
      "BabyCuddleIntervalMultiplier")),
    ("egg|eggs|incubation|incubate|hatch|hatching",
     ("EggHatchSpeedMultiplier", "LayEggIntervalMultiplier")),
    ("mating|mate|mating cooldown",
     ("MatingIntervalMultiplier", "MatingSpeedMultiplier")),
    ("imprint|imprinting|cuddle|cuddling",
     ("BabyCuddleIntervalMultiplier", "BabyImprintAmountMultiplier", "AllowAnyoneBabyImprintCuddle",
      "BabyImprintingStatScaleMultiplier")),
    ("weight|carry weight|carry|carry more|inventory",
     ("PerLevelStatsMultiplier_Player[7]", "ItemStackSizeMultiplier",
      "PerLevelStatsMultiplier_DinoTamed[7]")),
    ("stack|stacks|stack size|stacking",
     ("ItemStackSizeMultiplier", "ConfigOverrideItemMaxQuantity")),
    ("speed|movement speed|run faster",
     ("PerLevelStatsMultiplier_Player[9]", "bAllowFlyerSpeedLeveling")),
    ("night|nights|dark|day|day length|night length|longer days|day time|time",
     ("NightTimeSpeedScale", "DayTimeSpeedScale", "DayCycleSpeedScale")),
    ("map|gps|position|location|where am i|minimap",
     ("ShowMapPlayerLocation",)),
    ("3rd person|third person|camera|tps",
     ("AllowThirdPersonPlayer",)),
    ("gamma|brightness|too dark",
     ("DisablePvEGamma", "EnablePvPGamma")),
    ("battleye|battle eye|anticheat|anti cheat|cheaters|kicked|client not responding",
     ("@BattlEye",)),
    ("admin|cheats|commands",
     ("AdminLogging", "UpdateAllowedCheatersInterval")),
    ("players|max players|player limit|slots|how many players",
     ("MaxPlayers",)),
    ("pvp|pve|raid|raiding|kill players",
     ("serverPVE", "PreventOfflinePvP", "bDisableFriendlyFire")),
    ("friendly fire|teammates|tribe damage",
     ("bDisableFriendlyFire", "bPvEDisableFriendlyFire")),
    ("fly|flyer|flying|pick up dinos|flying carry|argentavis|quetzal",
     ("AllowFlyerCarryPvE", "bAllowFlyerSpeedLeveling", "bForceCanRideFliers")),
    ("hunger|food|eat|starving",
     ("PlayerCharacterFoodDrainMultiplier", "DinoCharacterFoodDrainMultiplier",
      "BabyFoodConsumptionSpeedMultiplier")),
    ("thirst|water|drink",
     ("PlayerCharacterWaterDrainMultiplier", "PerLevelStatsMultiplier_Player[5]")),
    ("stamina",
     ("PlayerCharacterStaminaDrainMultiplier", "DinoCharacterStaminaDrainMultiplier")),
    ("health|hp|player hp",
     ("PerLevelStatsMultiplier_Player[0]", "PlayerCharacterHealthRecoveryMultiplier",
      "PlayerResistanceMultiplier")),
    ("dino hp|tame health|dino health",
     ("PerLevelStatsMultiplier_DinoTamed[0]", "TamedDinoResistanceMultiplier")),
    ("dino damage|tame damage|melee",
     ("TamedDinoDamageMultiplier", "DinoDamageMultiplier", "PerLevelStatsMultiplier_DinoTamed[8]")),
    ("dino|dinos|creature|creatures|spawn|spawns|dino count|more dinos|wyvern|rex|raptor|dodo|giga",
     ("DinoCountMultiplier", "DinoSpawnWeightMultipliers", "NPCReplacements",
      "ServerAutoForceRespawnWildDinosInterval")),
    ("boss|bosses|dragon|megapithecus|broodmother",
     ("OverrideOfficialDifficulty", "TamedDinoDamageMultiplier", "TamedDinoResistanceMultiplier")),
    ("loot|drops|drop|beacon|beacons|supply crate|crate|crates|supply drop",
     ("SupplyCrateLootQualityMultiplier", "ConfigOverrideSupplyCrateItems", "RandomSupplyCratePoints",
      "FishingLootQualityMultiplier")),
    ("crafting|crafting speed|craft|recipe|recipes|cost|costs|cheaper",
     ("PerLevelStatsMultiplier_Player[11]", "ConfigOverrideItemCraftingCosts", "CraftXPMultiplier")),
    ("decay|despawn buildings|buildings disappear|structures disappear|base gone",
     ("DisableStructureDecayPvE", "PvEStructureDecayPeriodMultiplier", "DisableDinoDecayPvE")),
    ("pickup|pick up|demolish|move walls",
     ("AlwaysAllowStructurePickup", "StructurePickupHoldDuration", "StructurePickupTimeAfterPlacement")),
    ("structure|structures|building|buildings|build|structure limit|base",
     ("TheMaxStructuresInRange", "AlwaysAllowStructurePickup", "DisableStructureDecayPvE",
      "StructureResistanceMultiplier")),
    ("platform|platforms|raft|rafts",
     ("MaxPlatformSaddleStructureLimit", "PerPlatformMaxStructuresMultiplier")),
    ("turret|turrets",
     ("LimitTurretsNum", "bLimitTurretsInRange", "DinoTurretDamageMultiplier")),
    ("crop|crops|garden|farming plot|plants",
     ("CropGrowthSpeedMultiplier", "CropDecaySpeedMultiplier")),
    ("spoil|spoiling|rot|food goes bad",
     ("GlobalSpoilingTimeMultiplier",)),
    ("fuel|gas|generator|campfire|torch",
     ("FuelConsumptionIntervalMultiplier",)),
    ("respec|mindwipe|reset levels|mindwipe tonic",
     ("bAllowUnlimitedRespecs",)),
    ("engram|engrams|unlock engrams|tek",
     ("bAutoUnlockAllEngrams", "OverridePlayerLevelEngramPoints", "EngramEntryAutoUnlocks")),
    ("tribe|tribe limit|tribe size",
     ("MaxNumberOfPlayersInTribe", "MaxPersonalTamedDinos")),
    ("tame limit|tames limit|how many tames",
     ("MaxPersonalTamedDinos", "MaxTamedDinos")),
    ("wipe|dino wipe|wild wipe|wild dino wipe|respawn dinos",
     ("ServerAutoForceRespawnWildDinosInterval",)),
    ("respawn|regrow|regrowth|respawn resources",
     ("ResourcesRespawnPeriodMultiplier", "PreventSpawnAnimations", "ServerAutoForceRespawnWildDinosInterval")),
    ("animation|animations|respawn animation|spawn animation|wake up|wake up animation|waking up|sleeping animation",
     ("PreventSpawnAnimations", "bUseDinoLevelUpAnimations")),
    ("level up animation|dino animation|tame animation",
     ("bUseDinoLevelUpAnimations",)),
    ("disease|diseases|sick|swamp fever|mega rabies",
     ("PreventDiseases",)),
    ("damage numbers|floating damage|damage text",
     ("ShowFloatingDamageText",)),
    ("hit markers|hitmarker",
     ("AllowHitMarkers",)),
    ("crosshair|aim|reticle",
     ("ServerCrosshair",)),
    ("offline|offline raid|offline protection",
     ("PreventOfflinePvP", "PreventOfflinePvPInterval")),
    ("autosave|save every|save interval",
     ("AutoSavePeriodMinutes",)),
    ("family sharing|shared account|steam family",
     ("AllowSharedConnections",)),
    ("corpse|body|death bag|bag",
     ("UseCorpseLifeSpanMultiplier", "bUseCorpseLocator")),
    ("cave|caves",
     ("AllowCaveBuildingPvE", "AllowCaveBuildingPvP")),
    ("fog|weather",
     ("DisableWeatherFog",)),
    ("oxygen|swim|swimming",
     ("OxygenSwimSpeedStatMultiplier", "PerLevelStatsMultiplier_Player[3]")),
    ("chat|voice",
     ("globalVoiceChat", "ProximityChat", "bFilterChat")),
    ("dino level up|tame weight|tame stats",
     ("PerLevelStatsMultiplier_DinoTamed[7]", "PerLevelStatsMultiplier_DinoTamed[0]",
      "PerLevelStatsMultiplier_DinoTamed[8]")),
)


def _plain(text):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", matching.fold(text).replace("'", "")).split())


_ALIASES = tuple((word, keys) for words, keys in SAME for word in words.split("|"))


def _mistakes(a, b, most):
    """How many letters differ, are missing, too many or swapped; more than ``most`` is only "too many"."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    older, last = [], list(range(len(b) + 1))
    for i, one in enumerate(a, 1):
        row = [i]
        for j, two in enumerate(b, 1):
            best = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (one != two))
            if i > 1 and j > 1 and one == b[j - 2] and a[i - 2] == two:
                best = min(best, older[j - 2] + 1)
            row.append(best)
        older, last = last, row
    return last[-1]


def _allowed(word):
    """Typing mistakes forgiven in a word: none in a short one, where one letter makes another word."""
    return 0 if len(word) < 5 else 1 if len(word) < 8 else 2


def _near(typed, word):
    most = _allowed(typed)
    return bool(most) and typed[0] == word[0] and _mistakes(typed, word, most) <= most


def _like(typed, word):
    """How well one typed word fits one word of a name: whole, begun, or with a typing mistake."""
    if typed == word:
        return 1.0
    if len(typed) > 1 and word.startswith(typed):
        return 0.8
    return 0.55 if _near(typed, word) else 0.0


def _said(query):
    """What the other words point at: (points per key, whether the search is exactly one of them)."""
    points = {}

    def add(keys, weight):
        for place, key in enumerate(keys):
            points[key] = max(points.get(key, 0), weight * (100 - 4 * place))

    for word, keys in _ALIASES:
        if word == query:
            add(keys, 1.0)
    if points:
        return points, True
    for word, keys in _ALIASES:
        if len(query) > 2 and word.startswith(query):
            add(keys, 0.85)
        elif _near(query, word):
            add(keys, 0.7)
    return points, False


def other_words(typed):
    """The keys of the settings ``typed`` is another word for ("fast breeding")."""
    return frozenset(_said(_plain(typed))[0])


# Words that mean a setting in a settings search, but usually something else in a question to Help.
VAGUE = frozenset("map|position|location|cost|costs|admin|cheats|commands|offline|players|max players|player limit|"
                  "how many players|slots|kicked|client not responding|battleye|battle eye|anticheat|anti cheat|cheaters|"
                  "base|dark|day|time|speed|pvp|pve|raid|raiding|water|body|bag|aim|gas|hard|build|sick|drop|drops|"
                  "camera|dino|dinos|creature|creatures|level|levels|wipe|dino wipe|respawn dinos|respawn|chat".split("|"))


def words_known():
    """Every single word this search knows."""
    return frozenset(word for alias, _keys in _ALIASES for word in alias.split())


def asked_about(question):
    """The keys of the settings a whole question names ("how do I change taming speed"): (keys, how many of its words
    say so). The longest of the other words found in it counts; ((), 0) when none is."""
    text = f" {_plain(question)} "
    found = max((alias for alias in _ALIASES if alias[0] not in VAGUE and f" {alias[0]} " in text), key=lambda alias: len(alias[0]), default=None)
    return (found[1], len(found[0].split())) if found else ((), 0)


def nearest(typed, words):
    """The word of ``words`` that ``typed`` is a typing mistake of ("restroe" -> "restore"), or None."""
    most = _allowed(typed)
    near = [(_mistakes(typed, word, most), word) for word in words
            if most and word[:1] == typed[:1] and abs(len(word) - len(typed)) <= most]
    best = min(near, default=(most + 1, None))
    return best[1] if best[0] <= most else None


def _own(words, query, item):
    """Points for the setting's own name, its help line and ARK's key: every typed word has to fit somewhere."""
    straight = _plain(name_of(item))   # the name its row shows ("Taming allowed" for ARK's "No taming")
    name = [*_plain(item.label or "").split(), *straight.split()]
    line, key = set(_plain(item.help or "").split()), _plain(item.key).replace(" ", "")
    parts = _plain(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", item.key)).split()   # DinoCount -> dino, count
    total = 0.0
    for word in words:
        best = max((_like(word, part) for part in name), default=0.0)
        if not best and ((len(word) > 3 and word in line) or word in parts or (len(word) > 4 and word in key)):
            best = 0.3
        if not best:
            return 100 if "".join(words) == key else 0   # ARK's own name, typed or pasted, always finds it
        total += best
    bonus = 40 if query in (_plain(item.label or ""), straight) else 5 if name and name[0] == words[0] else 0
    return 78 * total / len(words) + bonus - (12 if item.tier == "advanced" else 0)


def find_settings(settings, typed):
    """The ``settings`` that ``typed`` asks for, the likeliest first."""
    query = _plain(typed)
    if not query:
        return []
    words = query.split()
    said, exact = _said(query)
    least = 40 if exact else 10   # a known word needs no guesses from help lines beside it
    found = []
    for place, item in enumerate(settings):
        own = _own(words, query, item)
        points = max(said.get(item.key, 0), own if own > least else 0)
        if points:
            found.append((-points, place, item))
    if not found:   # the app's one rule for every other search: words written together, any order, the help's words
        return matching.search(settings, typed, lambda item: (item.label or "", (item.key,), item.help or ""))
    return [item for _points, _place, item in sorted(found, key=lambda row: row[:2])]
