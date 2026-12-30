"""A world's saves as the player lived them (29 Dec, the owner: "I didn't go back to the 02:04 save").

Going back to a save keeps it again as the newest copy (reason "go-back"), so the crew gets it. That copy is not a moment
of its own: it is the save that was gone back to. ``timeline`` shows each moment once, and tells the saves the world
goes on from apart from the ones left behind by going back. Pure: no disk, no Qt."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Moment:
    item: object              # a world_saves.Snapshot (or a save from another PC, not in place yet)
    back_at: str | None = None   # when the player last went back to it (UTC, as in the manifests)
    left: bool = False        # made before the player went back past it: kept, but the world doesn't go on from it


@dataclass(frozen=True)
class Timeline:
    moments: tuple = ()       # newest first
    back: Moment | None = None   # the save the world was put back to, with nothing saved since

    def line(self):
        """The saves the world goes on from, newest first."""
        return [moment for moment in self.moments if not moment.left]


def _files(item):
    return {(name.casefold(), size, digest) for name, size, digest, *_ in getattr(item, "files", None) or ()}


def _source(copy, older):
    """The save in ``older`` (newest first) that the go-back copy ``copy`` is: the one its manifest notes, else (0.5.10
    and before noted none) the newest with the very same files. None when it is gone."""
    noted = getattr(copy, "back_to", None)
    if noted is not None:
        found = next((item for item in older if item.seq == noted[0]), None)
        if found is not None:
            return found
    files = _files(copy)
    return next((item for item in older if files and _files(item) == files), None)


def timeline(items, waiting=()):
    """``items``: this PC's own saves. ``waiting``: newer ones from another PC, not in place yet: they come first.

    From the newest save down: a go-back copy leads to the save it is, and what was made in between is left behind."""
    items = sorted(items, key=lambda item: -item.seq)
    source = {}   # seq of a go-back copy -> the save it is, itself maybe such a copy
    for index, item in enumerate(items):
        found = _source(item, items[index + 1:]) if getattr(item, "reason", "") == "go-back" else None
        if found is not None:
            source[item.seq] = found
    line, went, back, index = set(), {}, None, 0
    while index < len(items):
        item = items[index]
        if item.seq not in source:
            line.add(item.seq)
            index += 1
            continue
        found = item
        while found.seq in source:
            found = source[found.seq]
        went.setdefault(found.seq, item.created_at)
        if not line:
            back = found.seq
        index = items.index(found)
    own = [Moment(item, went.get(item.seq), item.seq not in line) for item in items if item.seq not in source]
    return Timeline((*(Moment(item) for item in waiting), *own),
                    next((moment for moment in own if moment.item.seq == back), None) if not waiting else None)
