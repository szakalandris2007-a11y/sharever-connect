"""What a world is, as Connect shows it: decided here and nowhere else.

A world from sharever.app that has run on this PC has two records: sharever.app's own (a worlds/list row) and this
PC's (ark_worlds.World), written at its last start here. Its name, map, mods, player limit, password on or off, play
style and the day it was made are sharever.app's to say. This PC's record says only what no one else knows (the
files, the backups, what runs here), and stands in for the rest while sharever.app can't be reached.

A fact neither of them has is None: the page then leaves it out or says NOT_KNOWN, never a guess ("Mods: None" for
a world with 21 of them). A world made on this PC has only its own record, and everything comes from it.
"""

import time
from dataclasses import is_dataclass, replace
from datetime import datetime
from functools import cached_property

NOT_KNOWN = "Not known right now"
ARK_CAME_OUT = 2015   # no world is older


def made_at(value):
    """When a world was made (epoch seconds) from sharever.app's "createdAt", or None for anything that isn't a
    believable moment: it is ISO text with its time zone."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.strip())
        if moment.tzinfo is None or moment.year < ARK_CAME_OUT:
            return None
        seconds = moment.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    return seconds if seconds < time.time() + 24 * 3600 else None   # sharever.app's clock may be a little ahead


def site_name(summary):
    """The world's name in sharever.app's row as this PC may keep it (1 to 64 characters, no hidden ones), or None."""
    from .command_journal import display_name
    return display_name((summary or {}).get("name"))


def shown_map(summary, fallback=""):
    """The map to show: sharever.app's. This PC's record keeps its own, which finds the save's files."""
    found = (summary or {}).get("mapId")
    return found if isinstance(found, str) and found else fallback


def named(world, summary):
    """``world`` with the name sharever.app has for it. Its map stays: a save belongs to the map it was made on."""
    name = site_name(summary) if getattr(world, "studio", False) else None
    return replace(world, title=name) if name and name != world.title and is_dataclass(world) else world


def _count(value):
    return value if type(value) is int and value >= 0 else None


class WorldTruth:
    """The facts of one world, each read when it is asked for: a fact sharever.app has said costs no look at the disk.

    ``world``: this PC's record, None for a world that never ran here. ``summary``: its worlds/list row, None when it
    isn't known. ``hosting``: HostingJobs, for this PC's own answers. ``lists``: ClientModsModel, which reads each
    world's mod list. ``files``: HostingJobs.world_facts, when the caller has read it."""

    def __init__(self, world, summary=None, hosting=None, lists=None, files=None):
        self.world, self.hosting, self.lists, self.files = world, hosting, lists, files or {}
        self.of_site = world is None or bool(getattr(world, "studio", False))
        self.summary = summary if self.of_site and isinstance(summary, dict) else None

    def _ask(self, name, *args):
        """This PC's own answer from hosting, or None when it can't say."""
        ask = getattr(self.hosting, name, None)
        if self.world is None or not callable(ask):
            return None
        try:
            return ask(self.world, *args)
        except Exception:   # noqa: BLE001 - a file being written, or not there yet
            return None

    @cached_property
    def name(self):
        return site_name(self.summary) or getattr(self.world, "title", "") or "World"

    @cached_property
    def map(self):
        return shown_map(self.summary, getattr(self.world, "map", ""))

    # Mods ------------------------------------------------------------------------------------------
    @cached_property
    def _prepared(self):
        """[(id, name or None)] as last put in place on this PC: older than the world's list after any change."""
        found = self._ask("world_mods") if self.of_site else None
        return list(found) if isinstance(found, (list, tuple)) else []

    @cached_property
    def listed(self):
        """The ids of the world's own list as sharever.app last sent it, or None: not read, or changed since."""
        known, summary = getattr(self.lists, "lists", None), self.summary
        if not isinstance(known, dict) or not self.of_site:
            return None
        world_id = (summary or {}).get("worldId")
        if world_id not in known and self.world is not None:
            import uuid
            try:
                world_id = str(uuid.UUID(hex=self.world.key))
            except (ValueError, TypeError, AttributeError):
                return None
        if world_id not in known:
            return None
        stamp = (getattr(self.lists, "stamps", None) or {}).get(world_id)
        if summary is not None and stamp is not None:
            from .client_mods_qt import world_stamp
            if stamp != world_stamp(summary):
                return None
        return tuple(known[world_id][0])

    @cached_property
    def mods(self):
        """How many mods the world has, or None: not known right now."""
        if not self.of_site:
            return 0
        if self.listed is not None:
            return len(self.listed)
        said = _count(self.summary.get("modsCount")) if self.summary is not None else None
        return said if said is not None else len(self._prepared) or None

    @cached_property
    def mod_list(self):
        """((id, name or None), ...) in load order, or None while the list itself isn't known."""
        if not self.of_site:
            return ()
        if self.listed is not None:
            names, title = dict(self._prepared), getattr(self.lists, "title", None)
            return tuple((number, (title(number) if callable(title) else "") or names.get(number))
                         for number in self.listed)
        if self.mods == 0:
            return ()
        if self.summary is not None and _count(self.summary.get("modsCount")) is not None:
            return None   # the mods put in place here may be older ones
        return tuple(self._prepared) or None

    # Who may join ----------------------------------------------------------------------------------
    @cached_property
    def _access(self):
        return self._ask("world_access")

    @cached_property
    def players(self):
        """The player limit, or None: the game's own, or not known (players_text tells them apart)."""
        if self.world is not None and not self.of_site:
            from .world_access import DEFAULT_LOCAL_PLAYERS
            return None if self._access is None else self._access.max_players or DEFAULT_LOCAL_PLAYERS
        if self.summary is not None and "maxPlayers" in self.summary:
            return _count(self.summary["maxPlayers"]) or None
        return _count(self._ask("web_max_players")) or None

    @property
    def players_text(self):
        if self.players:
            return str(self.players)
        if not self.of_site:
            return "Unknown"
        return "On its Settings tab" if self.world is not None else "Game default"

    @cached_property
    def password(self):
        """Whether ARK asks for a password: True, False, or None when that isn't known. The password lives on the PCs
        that host the world, so sharever.app hears of a change only once the world runs with it."""
        evidence = getattr(self.hosting, "evidence", None)
        if self.world is not None and self.of_site and self.summary is not None:
            if getattr(evidence, "process_running", None) and getattr(evidence, "world", None) == self.world.key:
                ask = getattr(self.hosting, "running_with_password", None)
                runs = ask() if callable(ask) else None
                if type(runs) is bool:
                    return runs
            if getattr(self._access, "password_unsent", False) is True:
                return self._access.protected
        said = (self.summary or {}).get("passwordProtected")
        if type(said) is bool:
            return said
        return None if self._access is None else bool(self._access.protected)

    # How it plays, and since when ------------------------------------------------------------------
    @cached_property
    def style(self):
        """(PvE, gamma allowed, damage numbers), each True, False or None (not known); None for none of them."""
        said = (self.summary or {}).get("pve")
        if type(said) is bool:
            return said, None, None
        return self._ask("play_style") or None

    @cached_property
    def created(self):
        """When the world was made (epoch seconds), or None. The day its folder came to this PC says nothing about a
        world from sharever.app."""
        if not self.of_site:
            return self.files.get("created")   # the folder's own date: it was made here
        return made_at((self.summary or {}).get("createdAt"))

    @property
    def created_day(self):
        """"02 Nov 2026" in this PC's time zone, or "": not known."""
        return "" if self.created is None else datetime.fromtimestamp(self.created).strftime("%d %b %Y")


def _switch(value):
    if type(value) is bool:
        return value
    text = str(value).strip().casefold()
    return text == "true" if text in ("true", "false") else None


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number >= 1 and number == int(number) else None


def facts_sent(body, reply):
    """What a worlds/update that went through says about the world's worlds/list row: shown at once, before the list
    is read again."""
    found = {key: body[sent] for key, sent in (("name", "name"), ("mapId", "mapId")) if isinstance(body.get(sent), str)}
    if isinstance(body.get("mods"), list):
        found["modsCount"] = sum(1 for mod in body["mods"] if isinstance(mod, dict) and mod.get("enabled") is not False)
    settings = body.get("settings")
    settings = {str(key).casefold(): value for key, value in settings.items()} if isinstance(settings, dict) else {}
    limit, pve = _number(settings.get("maxplayers")), _switch(settings.get("serverpve"))
    if limit:
        found["maxPlayers"] = limit
    if pve is not None:
        found["pve"] = pve
    revision = reply.get("revision") if isinstance(reply, dict) else None
    if type(revision) is int:
        found["revision"] = revision
    return found
