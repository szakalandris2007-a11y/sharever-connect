"""Where a web world's in-game admins on this PC come from: sharever.app's list, or added here by hand.

sharever.app sends its whole list (world.admins) ahead of each start. On a PC of the world's creator it replaces
only what came from sharever.app before: whoever the creator added on this PC by hand stays until they take them off
on People. Once sharever.app has listed someone, it decides about them, except for the creator: the Steam account they
confirmed as theirs on this PC (``confirm``) is never lost to a list that lacks it. The account that happens to be
signed in to Steam says nothing: a PC can be shared. On anyone else's PC sharever.app's list is the whole list, so a
host can't make themselves an admin of someone else's world.

``admins-web-<key>.json`` beside the world's settings copies holds both lists. A Steam ID stays in that file and the
list ARK reads: never in a log, a message or a repr.
"""

import logging
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from .ark_worlds import read_record, write_record
from .player_history import STEAM_ID
from .world_config import ACCESS_LIMIT, ADMINS, WorldConfigs, _steam_ids, id_lines, world_owner

log = logging.getLogger("sharever_connect.admin_sources")
OWNED = "owned-worlds.json"   # beside the hosting record: {world id: is this account its creator}
OWNED_MOST = 500


@dataclass(frozen=True)
class Sources:
    server: tuple | None = field(default=None, repr=False)   # sharever.app's last list here; None: none came yet
    hand: tuple = field(default=(), repr=False)              # added on this PC
    me: str | None = field(default=None, repr=False)         # the creator's Steam account, once confirmed here


def _path(configs, owner):
    return configs.root / f"admins-{owner}.json"


def _ids(values):
    if not isinstance(values, list) or len(values) > ACCESS_LIMIT:
        raise ValueError
    if not all(isinstance(value, str) and STEAM_ID.fullmatch(value) for value in values):
        raise ValueError
    return tuple(dict.fromkeys(values))


def read(configs, owner):
    """The world's Sources, or None when nothing is noted (or it can't be read: then the list on this PC counts)."""
    try:
        record = read_record(_path(configs, owner))
        if record is None:
            return None
        server, me = record["server"], record["me"]
        if record["version"] != 1 or me is not None and not (isinstance(me, str) and STEAM_ID.fullmatch(me)):
            raise ValueError
        return Sources(None if server is None else _ids(server), _ids(record["hand"]), me)
    except (ValueError, KeyError, TypeError):
        log.warning("Who added the world's admins couldn't be read: the list on this PC counts")
        return None


def _write(configs, owner, found):
    configs.root.mkdir(parents=True, exist_ok=True)
    write_record(_path(configs, owner), {"version": 1, "server": None if found.server is None else list(found.server),
                                         "hand": list(found.hand), "me": found.me})


def from_server(world):
    """True once sharever.app's list came to this PC for ``world``: a save package says so to the next host."""
    return world.studio and (found := read(WorldConfigs(world.install), world_owner(world))) is not None \
        and found.server is not None


def importing(world, admins, from_site):
    """A save's list (``admins``) is about to replace this PC's: keep in mind who was added here by hand.

    ``from_site``: the last host had sharever.app's list (True), its own (False: whoever is missing was taken off
    there), or it didn't say (None, an older Connect). Nobody becomes "added here" through a save. Holds the lock."""
    if not world.studio:
        return
    configs, owner = WorldConfigs(world.install), world_owner(world)
    configs._settle()
    found = read(configs, owner)
    before = found if found is not None else Sources(hand=tuple(_steam_ids(configs.read_access(owner, ADMINS))))
    after = before if from_site is not False else replace(
        before, hand=tuple(value for value in before.hand if value in admins))
    if after != found:
        _write(configs, owner, after)


def confirm(world, sid):
    """The world's creator said on this PC that ``sid`` is their Steam account. Holds the lock."""
    configs, owner = WorldConfigs(world.install), world_owner(world)
    configs._settle()
    found = read(configs, owner)
    before = found or Sources(hand=tuple(_steam_ids(configs.read_access(owner, ADMINS))))
    if before.me != str(sid):
        _write(configs, owner, replace(before, me=str(sid)))


def take(world, listed, *, mine):
    """sharever.app's list (``listed``) arrived: write what ARK reads at the next start. ``mine``: this PC's account
    is the world's creator. Holds the lock."""
    configs, owner = WorldConfigs(world.install), world_owner(world)
    configs._settle()
    listed = tuple(dict.fromkeys(map(str, listed)))
    current = _steam_ids(configs.read_access(owner, ADMINS))
    found = read(configs, owner)
    before = found or Sources(hand=tuple(current))   # the first list: everyone here was added by hand
    me, keep = before.me, []
    if mine:
        if me is not None and me not in listed and (me in current or me in (before.server or ())):
            log.warning("sharever.app's admin list lacks the world's creator: their own entry stays")
            keep.append(me)
        keep += [value for value in before.hand if value not in listed]
    # First what came from where: a write that stops in between leaves the old list, sorted right next time.
    _write(configs, owner, Sources(listed, tuple(value for value in before.hand if value not in listed), me))
    configs.write_access(owner, ADMINS, id_lines(list(dict.fromkeys([*listed, *keep]))[:ACCESS_LIMIT]))


def changed(configs, owner, sid, on):
    """The creator gave or took ``sid``'s right on this PC. Holds the lock."""
    found = read(configs, owner)
    if found is None:
        return   # no list came yet: everyone on it counts as added here
    listed = on and sid in (found.server or ())   # sharever.app has them: it decides about them
    hand = tuple(value for value in found.hand if value != sid) + ((sid,) if on and not listed else ())
    server = found.server if on or found.server is None else tuple(v for v in found.server if v != sid)
    if (hand, server) != (found.hand, found.server):
        _write(configs, owner, replace(found, hand=hand, server=server))


def owed(world, folder):
    """True while ``world``, created by this PC's player, may still have a right from the old shared list."""
    return bool(world.studio and is_owner(folder, world.key)
                and WorldConfigs(world.install).owed_admins(world_owner(world)))


def keep_creator(world, folder):
    """Up to 0.5.2 all web worlds on a PC shared one admin list. It went to the world it was last for; a friend's world
    gets nothing from it. In the worlds this PC's player created they keep the right they gave themselves there: their
    own Steam account, and nobody else on the list, who may belong to a friend's world. Until sharever.app said whose world
    it is and Steam who is signed in, nothing is given and nothing is forgotten: it is tried again once Steam is
    signed in (ArkHosting.keep_creators_later) and at each start. Holds the lock."""
    if not owed(world, folder):
        return
    from .ark_join import active_steam_account
    configs, owner = WorldConfigs(world.install), world_owner(world)
    configs._settle()
    shared, me = configs.owed_admins(owner), active_steam_account()
    keep = [value for value in shared if me is not None and value == str(me)]
    if not keep:
        return   # nobody is signed in to Steam, or another account
    for value in keep:
        changed(configs, owner, value, True)
    listed = _steam_ids(configs.read_access(owner, ADMINS))
    configs.write_access(owner, ADMINS, id_lines(list(dict.fromkeys([*listed, *keep]))[:ACCESS_LIMIT]))
    configs.settle_admins(owner, kept=True)


def by_hand(world):
    """The Steam IDs added on this PC beside sharever.app's list: admins at the next start here, also while the
    file is still the one that came back with a save from another PC."""
    configs, owner = WorldConfigs(world.install), world_owner(world)
    found = read(configs, owner)
    if found is None or found.server is None:
        return ()
    return tuple(value for value in found.hand if value != found.me)


# Whose world it is, as sharever.app's list of worlds last said (kept for a start before that list is read) ------
def owned(folder):
    """{world id: True when this account created it}; empty when unknown."""
    try:
        worlds = (read_record(Path(folder) / OWNED) or {}).get("worlds")
        return {key: value for key, value in worlds.items() if type(value) is bool} if isinstance(worlds, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def note_owned(folder, worlds):
    """Keep who created each of ``worlds`` (worlds/list entries). Written only when something changed."""
    known, now = owned(folder), {}
    for world in worlds:
        try:
            now[str(uuid.UUID(world["worldId"]))] = world.get("role") == "owner"
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    merged = {**now, **{key: value for key, value in known.items() if key not in now}}
    merged = dict(list(merged.items())[:OWNED_MOST])
    if merged != known:
        write_record(Path(folder) / OWNED, {"version": 1, "worlds": merged})


def is_owner(folder, world_id):
    try:
        return owned(folder).get(str(uuid.UUID(world_id))) is True
    except (ValueError, TypeError, AttributeError):
        return False
