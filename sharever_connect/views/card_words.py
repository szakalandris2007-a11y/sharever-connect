"""The words of a Worlds card (0.5.6), all in one form: under the name "Map · one thing", on the picture where the
newest save is and how the mods stand. Each is given as a few ways to say it, the longest first, and a card shows the
longest that fits, so nothing on it is ever cut. The world's page has the whole story."""

import re

from ..words import pc_words
from .state import OFFLINE_HOST, OFFLINE_JOIN

ON_THIS_PC = "on this PC"
FAILED = "last start didn’t finish"
STUCK, CLEARABLE = "stuck on an unfinished start", "stuck, but you can clear it"
SEE_PAGE = "needs a look"
_SAVE_ON = re.compile(r"^(?:Newest|Latest) save on (?P<pc>.+)$")
_LOWER = ("The ", "Waiting ", "Stuck ", "Last ", "Another ", "It ")   # a sentence's first word, never a name

# Why a world can't be started or joined from here, as its button tells it, in the few words a card has for it.
WHY = (
    ("Save and stop the world running", "another world is running"),
    ("Stop the running world first", "another world is running"),
    ("Download the ARK server files", "needs the server files"),
    ("Wait until the ARK server files", "server files are downloading"),
    ("Hosting on your PCs is turned off", "hosting is off on your PCs"),
    ("Hosting isn’t available", "can’t run on this PC"),
    (OFFLINE_HOST, "you’re offline"),
    (OFFLINE_JOIN, "you’re offline"),
    ("Connect is still connecting", "connecting to Sharever"),
    ("Connect is still busy", "Connect is busy"),
    ("Connect is still checking", "checking this PC"),
    ("You’re in another world", "you’re in another world"),
    ("Sharever doesn’t let you join", "you can’t join it now"),
    ("Connect can’t reach this world", "connecting to its PC"),
    ("The host PC isn’t reachable", "connecting to its PC"),
)


def line(place, *ways):
    """"The Island · on Anna’s PC" and its shorter ways, for the line under a card's name. ``place``: the map, or ""
    when the name says it already."""
    ways = tuple(filter(None, ways))
    if not ways:
        return (place,) if place else ()
    if not place:
        return tuple(way[:1].upper() + way[1:] for way in ways)
    return tuple(f"{place} · {way}" for way in ways)


def on_pc(name):
    """Where a world runs when that is another PC."""
    where = pc_words(name)
    return tuple(dict.fromkeys((f"on {where}", "on another PC")))


def players(count):
    """Who plays in the world running here; its PC while that isn't known."""
    return (ON_THIS_PC,) if count is None else ("nobody playing",) if not count else \
        (f"{count} player{'' if count == 1 else 's'}",)


def saved(text):
    """The ways to say where a world's newest save is; ``text`` as crew_hosting.card_status and the page have it."""
    if not text:
        return ()
    there = _SAVE_ON.match(text)
    if there is not None:
        ways = (f"Newest save on {there['pc']}", f"Save on {there['pc']}", "Newest save on another PC",
                "Save on another PC", "On another PC")
        return ways if "…" not in there["pc"] else ways[2:]
    if text.startswith("The newest save is on a PC"):   # crew_hosting.LOST
        return "Its newest save is gone", "Newest save gone"
    if text == "No copy on this PC yet":
        text = "No save on this PC yet"
    if text == "No save on this PC yet":
        return text, "No save here yet"
    first, dot, _rest = text.partition(" · ")
    return (text, first) if dot else (text,)


def mods(text, count):
    """The ways to say how a world's mods stand; ``count``: how many it has, None while that isn't known."""
    if count == 0:
        return ("No mods",)
    some = "" if not count else f"{count} mod{'' if count == 1 else 's'}"
    if text in ("", "Mods on this PC"):
        return (some,) if some else ()
    if text in ("Mods ready", "Ready to join"):
        return (f"{some} ready",) if some else ("Mods ready",)
    if re.fullmatch(r"\d+ of \d+( in Steam)?", text):
        return (f"Getting mods · {text.removesuffix(' in Steam')}",)
    return {"Getting mods in Steam": ("Getting mods in Steam", "Getting mods"),
            "Steam is downloading": ("Steam is getting the mods", "Getting mods"),
            "Download stopped": ("Mod download stopped", "Download stopped"),
            "Not enough space": ("No space for the mods", "No space")}.get(text) or (
        text, text.replace("the server’s mods", "server mods"), text.partition(" · ")[0])


def problem(text, name=""):
    """The ways to say what went wrong with a world: short, without its name again, and in the end only that its page
    has more."""
    text = " ".join(str(text or "").split()).rstrip(".")
    if name:
        text = text.replace(f" of {name}", "").replace(f"starting {name}", "starting it")
        text = text.removeprefix(f"{name} is ").removeprefix(f"{name} ").replace(f" {name}", "")
    if not text:
        return ()
    if text.startswith("Last start didn’t finish"):
        return FAILED,
    if text.startswith(_LOWER):
        text = text[0].lower() + text[1:]
    return text, text.partition(". ")[0], SEE_PAGE


def why_not(reason):
    """The ways to say why a world can't be started or joined now; ``reason``: its button's whole sentence."""
    if not reason:
        return ()
    for start, words in WHY:
        if reason.startswith(start):
            return words,
    first = reason.partition(". ")[0].rstrip(".")
    return first, "can’t start right now"
