"""Who may use ARK's admin commands in one world: the People tab's "Admin in ARK".

This isn't Sharever's own right to kick and ban (views/world_people.MANAGES). ARK reads one list per world,
AllowedCheaterSteamIDs.txt, when the server starts; world_config keeps one per world, and a save package takes
it to the next host. Here that list is read and changed one person at a time, on the PC that has the world.

A Steam ID stays inside this module and the file: the pages get rows with a name and a ``ref`` they hand back.
Neither a row's repr, a message nor a log line has the ID in it.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import admin_sources
from .command_execution import ADMIN_LIMIT
from .player_history import STEAM_ID
from .preparation_io import PrepareError
from .server_preparation import install_lock
from .world_config import ADMINS, WorldConfigs, _steam_ids, world_owner

ME = "me"            # the ref of the Steam account signed in on this PC: looked up when it is needed
NAMELESS = "A player Connect has no name for"
SIGNED_IN = "The Steam account signed in on this PC"
NO_STEAM = "Sign in to Steam on this PC first, then try again."
FULL = f"This world already has {ADMIN_LIMIT} admins in ARK. Take one away first."
MOVED = "This world has moved to another PC. Change its admins in ARK there."


@dataclass(frozen=True)
class AdminRow:
    name: str
    on: bool
    ref: str = field(repr=False)
    you: bool = False


def _lines(data):
    """The list file's lines as they are (someone may have written a note into it by hand)."""
    data = data or b""
    wide = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    return data.decode("utf-16" if wide else "utf-8-sig", "replace").splitlines()


def rows(world, players, me):
    """The world's AdminRows: you, then its admins, then who has played here (``players``: [(Steam ID, name)],
    newest first). ``me``: the Steam ID signed in on this PC, or None."""
    listed = _steam_ids(WorldConfigs(world.install).read_access(world_owner(world), ADMINS))
    names = {}
    for sid, name in players:
        names.setdefault(str(sid), name)
    me = str(me) if me is not None else None
    found = [AdminRow("You", me in listed, ME, you=True)]
    found += [AdminRow(names.get(sid) or NAMELESS, True, sid) for sid in listed if sid != me]
    found += [AdminRow(name, False, sid) for sid, name in names.items()
              if sid != me and sid not in listed and STEAM_ID.match(sid)]
    return tuple(found)


def by_hand(world, players, me):
    """AdminRows of who was added on this PC beside sharever.app's list (admin_sources). The account signed in here
    (``me``) is one of them like any other: someone else may be signed in to Steam on the creator's PC."""
    names = {} if me is None else {str(me): SIGNED_IN}
    for sid, name in players:
        if names.get(str(sid)) in (None, SIGNED_IN):
            names[str(sid)] = name
    return tuple(AdminRow(names.get(sid) or NAMELESS, True, sid) for sid in admin_sources.by_hand(world))


def change(world, ref, on, me):
    """Give or take one person's rights in ``world``'s own list, and read it back. The other lines stay."""
    sid = (str(me) if me is not None else "") if ref == ME else str(ref)
    if not STEAM_ID.match(sid):
        raise PrepareError(NO_STEAM if ref == ME else "Connect couldn’t find that player. Open this tab again.")
    with install_lock(Path(world.install)):
        configs, owner = WorldConfigs(world.install), world_owner(world)
        before = configs.read_access(owner, ADMINS)
        lines = []
        for line in _lines(before):
            rest = re.sub(rf"(?<![0-9]){sid}(?![0-9])", "", line)
            if rest == line or _steam_ids(rest.encode("utf-8")):   # someone else's line, or a line of several
                lines.append(rest)
        while lines and not lines[-1].strip():
            lines.pop()
        if on:
            if len(set(_steam_ids(before)) - {sid}) >= ADMIN_LIMIT:
                raise PrepareError(FULL)
            lines.append(sid)
        data = "".join(f"{line}\r\n" for line in lines).encode("utf-8") or None
        if world.studio:
            admin_sources.changed(configs, owner, sid, bool(on))
            if ref == ME:
                configs._settle()
                configs.settle_admins(owner)   # chosen now: the old shared list has no say any more
        configs.write_access(owner, ADMINS, data)
        if (sid in _steam_ids(configs.read_access(owner, ADMINS))) is not bool(on):
            raise PrepareError("Connect couldn’t confirm the change was saved. Try again.")
