"""The words Connect shows for a tag, in one place (23 Dec, the owner: "Rebalancing and the like I don't even
understand"): the Steam Workshop's own tags for ARK: Survival Evolved (app 346110), and the tags a shared list
carries on sharever.app (mods_api.TAGS). Every place a tag is shown asks ``tag_label``, so a raw name such as
"Rebalancing", "Visuals/Sounds" or "Total Conversion" is never on screen. A tag nobody listed here shows as it
came (as plain text, like all text from elsewhere).

Plain Python, no Qt.
"""

from __future__ import annotations

# Browse's filters, in the order shown: (words on the chip, the exact Steam tag sent in mods/search "tags",
# one line for its tooltip). Edit this table to change a chip; nothing else names them.
STEAM_FILTERS = (
    ("Maps", "Map", "Maps: new maps to play on"),
    ("Building", "Structures", "Building: new structures and building parts"),
    ("Creatures", "Creatures", "Creatures: new or changed creatures"),
    ("Balance tweaks", "Rebalancing", "Balance tweaks: changes to stats, taming, XP and rates"),
    ("Weapons", "Weapons", "Weapons: new weapons and ammo"),
    ("Big overhauls", "Total Conversion", "Big overhauls: mods that change the whole game"),
    ("Looks & sound", "Visuals/Sounds", "Looks & sound: visuals, effects and sounds"),
    ("Outfits", "Outfits", "Outfits: skins, armour and clothing"),
    ("Game modes", "Game Modes", "Game modes: new ways to play"),
)
FILTER_TAGS = tuple(tag for _words, tag, _tip in STEAM_FILTERS)
# Steam puts "Mod" on nearly every item: it says nothing, so it is no filter and no pill.
GENERIC_TAGS = ("mod", "mods")

# A shared list's tags (mods_api.TAGS): the Community filters, a list's card and its publish dialog.
LIST_TAG_WORDS = {"qol": "Quality of life", "pve": "PvE", "pvp": "PvP", "hardcore": "Hardcore",
                  "relaxed": "Relaxed", "building": "Building", "creatures": "Dinos", "maps": "Maps",
                  "overhaul": "Overhaul", "visuals": "Visuals", "performance": "Performance",
                  "economy": "Economy"}

_STEAM_WORDS = {tag.casefold(): words for words, tag, _tip in STEAM_FILTERS}
_STEAM_TIPS = {tag.casefold(): tip for _words, tag, tip in STEAM_FILTERS}


def tag_label(tag):
    """The words shown for ``tag``: a list tag's or a Steam tag's own words, else the tag as it came."""
    if not isinstance(tag, str):
        return ""
    if tag in LIST_TAG_WORDS:
        return LIST_TAG_WORDS[tag]
    return _STEAM_WORDS.get(tag.strip().casefold(), tag)


def tag_tip(tag):
    """The one line that explains a Steam filter tag, or ""."""
    return _STEAM_TIPS.get(tag.strip().casefold(), "") if isinstance(tag, str) else ""


def shown_tags(tags, limit=12):
    """A mod's tags as the words to show: no "Mod" (every mod has it), no word twice, at most ``limit``."""
    words = []
    for tag in tags or ():
        if not isinstance(tag, str) or tag.strip().casefold() in GENERIC_TAGS:
            continue
        word = tag_label(tag)
        if word and word not in words:
            words.append(word)
    return tuple(words[:limit])
