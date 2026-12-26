"""The settings most worlds change, in the words people use for them (0.5.6).

ARK has about 340 settings; a handful decide how a world feels. ``GROUPS`` lists those, each with what its value
means in the game ("A 1 hour tame takes 20 min") instead of a multiplier alone. Some rows stand for more than one
ARK setting: one Breeding speed moves eggs, growth, matings and cuddles together, so imprinting keeps working.
Nothing here is stored: a row reads and writes the same ARK settings as the full list.

``POSITIVE`` gives a switch that ARK stores as a "don't" ("No taming: Off") a name that reads straight ("Taming
allowed: On"). The saved value stays ARK's own.
"""
from __future__ import annotations

from dataclasses import dataclass

from .battleye import HELP as BATTLEYE_HELP, KEY as BATTLEYE
from .level_lines import CHARACTER, SETTINGS, TAME, USUAL
from .setting_ranges import Spec, help_without_default, shown_default

SAME_WITHIN = 0.06   # linked settings this close to each other count as moving together (0.07 stands for 1/15)


def times(value):
    """1.5 -> "1.5", 3.0 -> "3": how a value reads in a sentence."""
    return f"{round(value, 2):g}"


def hours(value):
    """5 -> "5 hours", 0.33 -> "20 min", 92.6 -> "3.9 days"."""
    if value * 60 < 1:
        return "under a minute"
    if value < 1:
        return f"{round(value * 60)} min"
    if value < 48:
        short = round(value, 1) if value < 10 else round(value)
        return f"{short:g} hour{'' if short == 1 else 's'}"
    return f"{round(value / 24, 1):g} days"


def tidy(value):
    """A value read back from 1/x, without the noise (0.0667 -> 15, not 14.992503)."""
    return float(f"{value:.3g}")


@dataclass(frozen=True)
class Part:
    """One ARK setting behind a row. ``inverse``: it holds 1/x of what the row shows; ``scale``: what the row shows
    per 1 of it (wild level 30 for each point of difficulty)."""
    key: str
    inverse: bool = False
    scale: float = 1.0
    on: object = True        # a switch: what ARK stores for On and for Off, and what it does when nobody set it
    off: object = False
    game: object = False

    def is_on(self, stored):
        return (self.game if stored is None else stored) == self.on

    def stored(self, shown):
        value = shown / self.scale
        return round(1 / value, 4) if self.inverse else round(value, 4)

    def shown(self, stored):
        value = float(stored)
        if self.inverse:
            return tidy(1 / value) if value else None
        return round(value * self.scale, 4)


@dataclass(frozen=True)
class Row:
    id: str
    label: str
    parts: tuple          # of Part
    why: str = ""         # the "?": at most two sentences, or On / Off; "" where the name says it all
    says: object = None   # value -> what it means in the game; the value is None where nobody set it
    low: float = 0.5
    high: float = 50.0
    step: float = 0.0     # 0: a multiplier, on a scale where 0.5 and 2 sit as far from 1
    normal: float = 1.0   # the game's own, marked on the slider
    switch: bool = False
    more: tuple = ()      # rows under "Set each part yourself"
    icon: str = ""        # its picture (theme.FILLED, assets/icons)
    whole: bool = False   # a switch as wide as its group: it turns the ones under it on and off together

    @property
    def keys(self):
        return tuple(part.key for part in self.parts)

    @property
    def unit(self):
        return "" if self.switch or self.step else "×"

    def spec(self, *values):
        shown = [value for value in values if value is not None and value > 0]
        low, high = min([self.low, *shown]), max([self.high, *shown])
        if self.step:
            return Spec("linear", low, high, self.step, self.normal)
        return Spec("log", low, high, 0.0, self.normal)

    def read(self, values):
        """(what the row shows, whether its parts belong together) from ``values`` {key: stored value}. A row
        nobody set is (None, True); parts set apart show the first one that is set."""
        found = [(part, values.get(part.key)) for part in self.parts]
        if self.switch:
            return all(part.is_on(value) for part, value in found), True
        if all(value is None for _part, value in found):
            return None, True
        shown = [1.0 if value is None else part.shown(value) for part, value in found]
        first = next((value for value in shown if value is not None), None)
        together = first is not None and all(
            value is not None and abs(value - first) <= SAME_WITHIN * max(abs(first), 1e-9) for value in shown)
        return first, together

    def write(self, value):
        """{key: stored value} for what the row shows."""
        if self.switch:
            return {part.key: part.on if value else part.off for part in self.parts}
        return {part.key: part.stored(value) for part in self.parts}

    def words(self, value):
        return self.says(value) if self.says is not None else ""

    def tip(self, value):
        """What the "?" says, "" for a row that needs none: what the setting is, then what the value it has now means.
        A switch that has no more to say than that says it for both ways."""
        if self.switch:
            on, off = self.words(True), self.words(False)
            return self.why or (f"On: {on}.\nOff: {off}." if on != off else f"{on}." if on else "")
        words = self.words(value)
        return "\n".join(part for part in (self.why, f"Now: {words}." if words and words != USUAL_WORDS else "") if part)


USUAL_WORDS = "Like official servers"


def usual(words):
    """``words`` for a value that moved; the game's own reads the same on every row."""
    return lambda value: USUAL_WORDS if value in (None, 1) else words(value)


def switch(key, name, icon, why="", on="", off=None, part=None, flipped=False, game=False):
    """``on`` and ``off``: what is true now; ``on`` alone: what it gives, said in both states, so that a switch that
    is off never contradicts its own name. ``flipped``: ARK stores it the other way round. ``game``: on in ARK itself. ``part``: anything else about it."""
    says = (lambda value: on if value or off is None else off) if on else None
    part = part or (Part(key, on=False, off=True) if flipped else Part(key, game=game))
    return Row(key, name, (part,), why, says, switch=True, icon=icon)


def one(key, name, icon, why="", says=None, **more):
    return Row(key, name, (Part(key),), why, says, icon=icon, **more)


def breeding(value):
    value = value or 1
    return f"A Rex egg hatches in {hours(5 / value)} and grows up in {hours(92.6 / value)}"


def wild_level(value):
    if value is None:
        return "The map’s own: up to about 120 or 150"
    if value == 150:
        return USUAL_WORDS
    return "Tougher creatures, better tames and loot" if value > 150 else "Easier creatures, weaker tames and loot"


def wild_count(value):
    return ("Very crowded, needs a strong PC" if value > 2 else "More creatures around" if value > 1
            else "Fewer creatures around")


BREEDING_PARTS = (
    one("EggHatchSpeedMultiplier", "Egg hatching", "egg", "How fast fertilized eggs hatch.",
        lambda v: f"A Rex egg hatches in {hours(5 / (v or 1))}"),
    one("BabyMatureSpeedMultiplier", "Growing up", "baby", "How fast babies become adults.",
        lambda v: f"A Rex grows up in {hours(92.6 / (v or 1))}"),
    one("MatingIntervalMultiplier", "Time between matings", "heart",
        "Lower means the same pair can mate again sooner.",
        lambda v: f"A female can mate again in {hours(18 * (v or 1))} to {hours(48 * (v or 1))}", low=0.001, high=2.0),
    one("BabyCuddleIntervalMultiplier", "Time between cuddles", "handheart",
        "Lower means a baby asks for care more often. It has to fit into the time it takes to grow up.",
        lambda v: f"A baby asks for care every {hours(8 * (v or 1))}", low=0.001, high=2.0),
)

# Waiting and interruptions, each On when it is out of the way.
COMFORT = (
    switch("PreventSpawnAnimations", "Wake up at once", "bed",
           "Off: you get up slowly after each respawn.", "Move right after a respawn"),
    switch("bUseDinoLevelUpAnimations", "Instant level-ups", "levelup",
           "Off: tames stop for an animation after each level.", "Tames don’t stop for it",
           part=Part("bUseDinoLevelUpAnimations", on=False, off=True, game=True)),
    switch("AlwaysAllowStructurePickup", "Take back buildings", "pickup",
           "Off: only in the first 30 seconds after you place them.", "Any part, any time"),
    switch("StructurePickupHoldDuration", "Pick up at one press", "bolt",
           "Off: hold the key for half a second.", "No holding the key",
           part=Part("StructurePickupHoldDuration", on=0.0, off=0.5, game=0.5)),
    switch("bAllowUnlimitedRespecs", "Mindwipe any time", "brain",
           "A Mindwipe Tonic resets your levels. Off: once every 24 hours.", "Reset your levels freely"),
    switch("AllowAnyoneBabyImprintCuddle", "Anyone cuddles babies", "baby",
           "Off: only the player who imprinted the baby.", "Your tribe shares the work"),
)

# (title, rows): sliders first, then the switches as tiles
GROUPS = (
    ("Pace", (
        one("XPMultiplier", "Experience", "star"),
        one("TamingSpeedMultiplier", "Taming", "paw"),
        one("HarvestAmountMultiplier", "Harvesting", "axe"),
        Row("breeding", "Breeding", (Part("BabyMatureSpeedMultiplier"), Part("EggHatchSpeedMultiplier"),
                                     Part("MatingIntervalMultiplier", inverse=True),
                                     Part("BabyCuddleIntervalMultiplier", inverse=True)),
            "Eggs, growing up, matings and cuddles change together, so imprinting still works.", breeding,
            more=BREEDING_PARTS, icon="egg"))),
    ("World", (
        Row("OverrideOfficialDifficulty", "Highest wild level", (Part("OverrideOfficialDifficulty", scale=30.0),),
            "The strongest wild creatures you can meet. Higher also means better loot.\nCreatures already there "
            "keep their level until they respawn.", wild_level, low=30, high=300, step=30, normal=150,
            icon="skull"),
        Row(CHARACTER, "Highest character level", (Part(CHARACTER),), SETTINGS[CHARACTER].help,
            lambda v: USUAL_WORDS if v in (None, USUAL[CHARACTER]) else f"You can reach level {times(v)}",
            low=30, high=300, step=5, normal=USUAL[CHARACTER], icon="person"),
        Row(TAME, "Extra levels for tames", (Part(TAME),), SETTINGS[TAME].help,
            lambda v: USUAL_WORDS if v in (None, USUAL[TAME]) else f"Each tame can gain {times(v)} levels",
            low=20, high=300, step=2, normal=USUAL[TAME], icon="levelup"),
        one("DinoCountMultiplier", "Wild creatures", "horse",
            "How many wild creatures live in the world. More of them need more from the PC that hosts.",
            usual(wild_count), low=0.1, high=5.0),
        one("NightTimeSpeedScale", "Night speed", "moon", "Higher means shorter nights. Days stay as they are.",
            low=0.2, high=10.0),
        Row("regrowth", "Resource regrowth", (Part("ResourcesRespawnPeriodMultiplier", inverse=True),),
            icon="tree"),
        switch("DisableWeatherFog", "Fog", "fog", flipped=True),
        switch("DisableStructureDecayPvE", "Buildings stay forever", "house",
               "On: buildings never expire on a PvE world.\nOff: parts nobody visits for a long time can be taken "
               "down by anyone.", "Even if nobody visits them"))),
    ("Survival", (
        Row("hunger", "Hunger and thirst", (Part("PlayerCharacterFoodDrainMultiplier"),
                                            Part("PlayerCharacterWaterDrainMultiplier")),
            low=0.1, high=5.0, icon="food"),
        one("PerLevelStatsMultiplier_Player[7]", "Carry weight", "backpack",
            "How much more you can carry for every level you put into Weight.",
            lambda v: f"+{times(10 * (v or 1))} for each level in Weight"),
        one("ItemStackSizeMultiplier", "Stack size", "stack",
            "How many of the same item fit in one slot. Items keep their weight, so full stacks are heavier.",
            usual(lambda v: f"A stack of 100 becomes {round(100 * v):,}")),
        one("GlobalSpoilingTimeMultiplier", "Food stays fresh", "carrot"),
        one("FuelConsumptionIntervalMultiplier", "Fuel lasts", "campfire"),
        one("UseCorpseLifeSpanMultiplier", "Your dropped bag waits", "bag"),
        switch("PreventDiseases", "Diseases", "virus", flipped=True))),
    ("Comfort", (
        Row("comfort", "All comforts", tuple(part for row in COMFORT for part in row.parts), "",
            None,
            switch=True, icon="spark", whole=True),
        *COMFORT)),
    ("Server", (
        one("MaxPlayers", "Players at once", "users", "More than 20 needs a strong PC and fast internet.",
            low=1, high=70, step=1, normal=70),
        switch("AllowSharedConnections", "Steam Family Sharing", "share",
               "Off: only people who own ARK can join.", "Shared copies of ARK can join"),
        switch(BATTLEYE, "BattlEye anti-cheat", "shield", BATTLEYE_HELP))),
    ("Rules", (
        switch("serverPVE", "Players can’t attack each other", "shield",
               "On: players can’t hurt each other or their buildings. ARK calls it PvE.\nOff: everyone can fight "
               "and raid. That is PvP.", "PvE", "PvP"),
        switch("bDisableFriendlyFire", "Friendly fire", "sword",
               "On: your weapons hurt your own tribe and tames.\nOff: they don’t.",
               "You can hurt your own tribe", "Your tribe is safe from you", flipped=True),
        switch("AllowFlyerCarryPvE", "Flyers carry creatures", "bird",
               "Off: not on a PvE world.", "An Argentavis picks up wild ones"))),
    ("On screen", (
        switch("ShowMapPlayerLocation", "Your position on the map", "pin", game=True),
        switch("AllowThirdPersonPlayer", "Third-person view", "person", game=True),
        switch("ServerCrosshair", "Crosshair", "crosshair", game=True),
        switch("ShowFloatingDamageText", "Damage numbers", "burst"),
        switch("DisablePvEGamma", "Gamma command", "sun",
               "On: players can brighten dark nights with gamma in the ARK console.\nOff: they can’t.",
               flipped=True))),
)

# (name, what the Pace rows show)
PACE_ROWS = ("XPMultiplier", "TamingSpeedMultiplier", "HarvestAmountMultiplier", "breeding")
PACES = (
    ("Official", (1, 1, 1, 1)),
    ("Relaxed", (2, 3, 2, 5)),
    ("Boosted", (3, 6, 4, 15)),
)
ROWS = {row.id: row for _title, rows in GROUPS for row in rows}


def pace_of(values):
    """Which of PACES ``values`` {key: stored value} are, or None."""
    shown = []
    for name in PACE_ROWS:
        value, together = ROWS[name].read(values)
        if not together:
            return None
        shown.append(1 if value is None else value)
    for index, (_name, wanted) in enumerate(PACES):
        if all(abs(value - want) <= SAME_WITHIN * want for value, want in zip(shown, wanted)):
            return index
    return None


def pace_values(index):
    """{key: stored value} of a pace."""
    found = {}
    for name, value in zip(PACE_ROWS, PACES[index][1]):
        found.update(ROWS[name].write(value))
    return found


# ARK's "don't" switches under a name that reads straight; the row shows the opposite of what ARK stores.
POSITIVE = {
    "bDisableDinoTaming": "Taming allowed",
    "bDisableDinoBreeding": "Breeding allowed",
    "bDisableDinoRiding": "Riding allowed",
    "bDisableLootCrates": "Loot crates",
    "DisableWeatherFog": "Fog",
    "PreventDiseases": "Diseases",
    "PreventMateBoost": "Mate boost",
    "DisableImprintDinoBuff": "Imprint bonus",
    "PreventTribeAlliances": "Tribe alliances",
    "PreventDownloadDinos": "Creature downloads",
    "PreventUploadDinos": "Creature uploads",
    "PreventDownloadItems": "Item downloads",
    "PreventUploadItems": "Item uploads",
    "PreventDownloadSurvivors": "Survivor downloads",
    "PreventUploadSurvivors": "Survivor uploads",
    "noTributeDownloads": "Downloads from ARK Data",
    "DontAlwaysNotifyPlayerJoined": "Join messages",
    "ServerForceNoHUD": "Creature info on screen",
    "bDisableGenesisMissions": "Genesis missions",
    "bDisableWorldBuffs": "Mission world effects",
    "bDisableHexagonStore": "Hexagon store",
    "bUseDinoLevelUpAnimations": "Instant level-ups",
    "DisableDinoDecayPvE": "Tames can be claimed when left alone (PvE)",
    "bPvEDisableFriendlyFire": "Friendly fire (PvE)",
    "bDisableFriendlyFire": "Friendly fire",
    "DisablePvEGamma": "Gamma command (PvE)",
    "DontRestoreBackup": "Restore backups by itself",
}
RENAMED = {"DisableStructureDecayPvE": "Buildings stay forever (PvE)", "serverPVE": "Players can’t attack each other",
           "PreventSpawnAnimations": "Wake up at once", "AlwaysAllowStructurePickup": "Take back buildings",
           "AllowAnyoneBabyImprintCuddle": "Anyone cuddles babies"}
OFF_WHEN_ON, ON_WHEN_OFF = "Off by default. When on,", "On by default. When off,"


def flipped(key):
    return key in POSITIVE


def name_of(setting):
    """What a setting is called on its row."""
    return POSITIVE.get(setting.key) or RENAMED.get(setting.key) or setting.label or setting.key


def why_of(setting, plain):
    """The "?" of a setting's row: its Help line and the game's default. ``plain`` drops the catalog's marks."""
    words = help_without_default(plain(setting.help)) if setting.help else ""
    if setting.type == "boolean":   # its Help line starts with the default
        for said, turned in ((OFF_WHEN_ON, ON_WHEN_OFF), (ON_WHEN_OFF, OFF_WHEN_ON)):
            if flipped(setting.key) and words.startswith(said):
                return turned + words[len(said):]
        return words
    default = shown_default(setting)
    return "\n".join(line for line in (words, f"Game default: {default}" if default else "") if line)
