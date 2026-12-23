"""What Home's roadmap shows (build13 plan, Home): games, features and community plans, from one local file
(assets/roadmap.json) in the shape sharever.app can send later. The games tab names the four candidates the owner
picked (20 Dec: Minecraft, Valheim, Palworld, Terraria), the only place in Connect a future game is named. Voting
stays hidden until there is a server for it.
"""

import json
import logging
from dataclasses import dataclass
from pathlib import Path

BUNDLED = Path(__file__).resolve().parent / "assets" / "roadmap.json"
PARTS = ("games", "features", "community")
# 21 Dec: the website's three stages; their pills say Available, Building and Planned (the owner: "Planned", not
# "Later").
STATUSES = {"available": "Available", "done": "Done", "next": "Building", "planned": "Planned",
            "candidate": "Candidate"}
ICONS = {"games": "game", "features": "spark", "community": "users"}   # a row without its own icon
ITEM_LIMIT = 20
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Item:
    title: str
    line: str
    status: str
    icon: str = ""
    short: str = ""    # what the app shows: a few words (21 Dec, the owner: "more visuals, less text"); the title,
                       # the website's own words, is its tooltip

    @property
    def label(self):
        return self.short or self.title


def _text(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def parse(raw):
    """{part: (Item, ...)} with anything malformed left out."""
    raw = raw if isinstance(raw, dict) else {}
    found = {}
    for part in PARTS:
        items = []
        for item in (raw.get(part) or ())[:ITEM_LIMIT] if isinstance(raw.get(part), list) else ():
            if not isinstance(item, dict):
                continue
            title, status = _text(item.get("title"), 60), item.get("status")
            if title and status in STATUSES:
                glyph = item.get("icon") if isinstance(item.get("icon"), str) and item["icon"].isalnum() else ""
                items.append(Item(title, _text(item.get("line"), 140), status, glyph[:20] or ICONS[part],
                                  _text(item.get("short"), 40)))
        found[part] = tuple(items)
    return found


def footers(raw):
    """{part: one line under its list}, from the file's "footers"."""
    raw = raw.get("footers") if isinstance(raw, dict) else None
    return {part: _text(raw.get(part), 160) for part in PARTS
            if isinstance(raw, dict) and _text(raw.get(part), 160)}


def headings(raw):
    """{"available": the heading over what works today, "candidates": the line over the games to vote on}."""
    raw = raw.get("headings") if isinstance(raw, dict) else None
    return {key: _text(raw.get(key), 160) for key in ("available", "candidates", "short")
            if isinstance(raw, dict) and _text(raw.get(key), 160)}


def load_headings(path=BUNDLED):
    try:
        return headings(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def load_footers(path=BUNDLED):
    try:
        return footers(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def load(path=BUNDLED):
    try:
        return parse(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        log.warning("Couldn't read the roadmap: %s", type(error).__name__)
        return parse({})
