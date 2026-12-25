"""How many creatures of each kind live in a world, read from its ARK save (0.5.5, Creatures).

``count(path)`` reads one ``<Map>.ark`` (save format 9, what ARK: Survival Evolved writes today) and returns a
``Living``: {class: Kind(wild, tamed, babies)}. Only the save's object list is read, plus two properties of each
creature: its team (tamed or wild) and whether it is a baby. A creature is an object that has a place in the
world and owns a status component, and isn't a player.

Not in the numbers: creatures in cryopods or being uploaded, because the save keeps those as items.

The file is only opened for reading, in a way that never stops ARK from writing, renaming or deleting it. It can be half written, from another version, or not a save at all: then
``Unreadable`` is raised and the page shows no numbers. Reading takes about a second for a big world, so it runs
on a worker thread, and it steps aside for the window every few thousand objects.
"""

import os
import struct
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

VERSION = 9
MAX_BYTES = 1024**3
MAX_OBJECTS = 5_000_000
TAMED_TEAM = 50_000      # ARK gives players' tribes team numbers from here on; wild creatures have lower ones
REST_EVERY, REST_FOR = 4096, 0.001
PROPERTIES_MOST = 64 * 1024   # how far one creature's own properties are searched when its end isn't known

_HEAD = struct.Struct("<hiiiifi")    # version, hibernation, zero, names, properties, game time, saves
_INT = struct.Struct("<i")
_NAME = struct.Struct("<ii")         # place in the name table (from 1), number


class Unreadable(Exception):
    """This file can't be counted: not an ARK save of the known version, or not completely written."""


@dataclass(frozen=True)
class Kind:
    wild: int = 0
    tamed: int = 0
    babies: int = 0      # tamed ones that aren't grown up yet; they are in ``tamed`` too

    @property
    def total(self):
        return self.wild + self.tamed


@dataclass(frozen=True)
class Living:
    kinds: dict = field(default_factory=dict)    # {class name: Kind}
    game_time: float = 0.0

    @property
    def total(self):
        return sum(kind.total for kind in self.kinds.values())

    @property
    def wild(self):
        return sum(kind.wild for kind in self.kinds.values())


def count(path, *, rest=time.sleep):
    """The ``Living`` of the save at ``path``. Raises Unreadable (never anything else for a bad file)."""
    try:
        with _open(path) as source:
            data = _whole(source)
    except OSError as error:
        raise Unreadable("The save can’t be opened.") from error
    return count_bytes(data, rest=rest)


def count_bytes(data, *, rest=time.sleep, how=None):
    """The same for a save that is in memory already."""
    if len(data) > MAX_BYTES:
        raise Unreadable("The save is too large.")
    try:
        return (how or _count)(data, rest)
    except (struct.error, IndexError, UnicodeDecodeError, ValueError, OverflowError) as error:
        raise Unreadable("The save isn’t complete.") from error


@dataclass(frozen=True)
class Kept:
    """What a save holds besides wild creatures. Names are the save's own, the same from save to save."""
    game_time: float = 0.0
    characters: frozenset = frozenset()    # players' bodies
    tamed: frozenset = frozenset()
    built: frozenset = frozenset()         # structures, and what else stands in the world and belongs to a tribe
    items: int = 0                         # in those characters, creatures and structures


def kept(path, *, rest=time.sleep, seconds=20.0):
    """The ``Kept`` of the save at ``path``, only when the file is proven whole: its parts join without a gap and every
    object in it ends with its own end mark. Raises Unreadable for anything else, and after ``seconds``."""
    until = time.monotonic() + seconds

    def step(pause):
        if time.monotonic() > until:
            raise Unreadable("Reading the save took too long.")
        rest(pause)
    try:
        with _open(path) as source:
            data = _whole(source)
    except OSError as error:
        raise Unreadable("The save can’t be opened.") from error
    return count_bytes(data, rest=step, how=_kept)


def _whole(source):
    """All of an open save. Python sets aside as much memory as a read asks for while everything else waits: asking for
    the most a save may have stopped the window for 60-70 ms at every opening of Creatures (25 Dec, measured)."""
    data = source.read(min(os.fstat(source.fileno()).st_size, MAX_BYTES) + 1)
    while len(data) <= MAX_BYTES and (more := source.read(1 << 20)):    # it grew meanwhile
        data += more
    return data


def _open(path):
    """``path`` for reading. Python's own open keeps Windows from renaming or deleting the file meanwhile; a world
    that runs must be able to do that with its save at any moment."""
    if sys.platform != "win32":
        return Path(path).open("rb")
    import _winapi
    import msvcrt
    anyone = 0x1 | 0x2 | 0x4                       # others may read, write, delete
    handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, anyone, 0, _winapi.OPEN_EXISTING, 0, 0)
    try:
        number = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        _winapi.CloseHandle(handle)
        raise
    return os.fdopen(number, "rb")


class _Cursor:
    """Reads the small parts of a save in order. Every step stays inside the file or raises."""

    def __init__(self, data, at):
        self.data, self.at = data, at

    def number(self):
        value = _INT.unpack_from(self.data, self.at)[0]
        self.at += 4
        return value

    def amount(self, most):
        value = self.number()
        if not 0 <= value <= most:
            raise ValueError("amount")
        return value

    def skip(self, size):
        if size < 0 or self.at + size > len(self.data):
            raise ValueError("size")
        self.at += size

    def text(self):
        """A string: its length with the closing zero, then latin-1; a negative length is UTF-16."""
        length = self.number()
        start, wide = self.at, length < 0
        self.skip(-2 * length if wide else length)
        if length == 0:
            return ""
        return self.data[start:self.at - (2 if wide else 1)].decode("utf-16-le" if wide else "latin-1")


def _parts(data):
    """(names, where they end, a cursor at the objects) of a save."""
    version, _objects_end, _zero, names_at, properties_at, _time, _saves = _HEAD.unpack_from(data)
    if version != VERSION:
        raise Unreadable("This save is from another version of ARK.")
    size = len(data)
    if not 0 < names_at < size or not 0 < properties_at <= size:
        raise ValueError("header")
    table = _Cursor(data, names_at)
    names = [table.text() for _ in range(table.amount(1_000_000))]

    read = _Cursor(data, _HEAD.size)
    for _ in range(read.amount(100_000)):          # the parts of the map this save belongs to
        read.text()
    for _ in range(read.amount(1_000_000)):        # embedded data: a path, then blobs in blobs
        read.text()
        for _ in range(read.amount(1_000_000)):
            for _ in range(read.amount(1_000_000)):
                read.skip(4 * read.amount(size))
    for _ in range(read.amount(1_000_000)):        # objects that live in the map's own files
        read.number()
        for _ in range(read.amount(1_000_000)):
            read.text()
    return names, table.at, read


def _count(data, rest):
    names, _names_end, read = _parts(data)
    _version, _objects_end, _zero, _names_at, properties_at, game_time, _saves = _HEAD.unpack_from(data)
    placed, owners = _objects(data, read, names, properties_at, rest)

    team, baby = _property(names, "TargetingTeam", "IntProperty"), _property(names, "bIsBaby", "BoolProperty")
    found = {}
    for number, (own, name, start, end) in enumerate(placed):
        if number % REST_EVERY == REST_EVERY - 1:
            rest(REST_FOR)
        if own not in owners:
            continue
        tally = found.setdefault(name, [0, 0, 0])
        at = data.find(team, start, end) if team else -1
        if at >= 0 and _INT.unpack_from(data, at + len(team))[0] >= TAMED_TEAM:
            tally[1] += 1
            at = data.find(baby, start, end) if baby else -1
            tally[2] += at >= 0 and data[at + len(baby)] != 0
        else:
            tally[0] += 1
    return Living({name: Kind(*tally) for name, tally in found.items()}, game_time)


# So many zeros in a row are a disk sector that was never written (power cut). The longest run in 40 real saves: 183.
_NEVER_WRITTEN = bytes(512)
# Things of a player that come and go while playing: what is in the hand, effects, bags of a death, dropped items.
_PASSING = ("Buff", "DeathItemCache", "DroppedItem")


def _kept(data, rest):
    if _NEVER_WRITTEN in data:
        raise Unreadable("A part of the save is empty.")
    names, names_end, read = _parts(data)
    _version, objects_end, _zero, names_at, properties_at, game_time, _saves = _HEAD.unpack_from(data)
    unpack = _INT.unpack_from
    amount, at, rows = read.amount(MAX_OBJECTS), read.at, []
    for number in range(amount):
        if number % REST_EVERY == REST_EVERY - 1:
            rest(REST_FOR)
        kind, is_item, many = unpack(data, at + 16)[0], unpack(data, at + 24)[0], unpack(data, at + 28)[0]
        if not 0 <= many <= 64 or not 1 <= kind <= len(names):
            raise ValueError("object")
        first = at + 32
        at = first + 8 * many + 8
        has_place = unpack(data, at)[0]
        at += 28 if has_place else 4
        rows.append((kind, is_item, data[first:first + 8 * many], has_place, properties_at + unpack(data, at)[0]))
        at += 8
    if not rows or at != objects_end or not at <= names_at or names_end != properties_at or rows[0][4] != properties_at:
        raise Unreadable("The parts of the save don’t join.")

    end_mark = _NAME.pack(names.index("None") + 1, 0) + bytes(4)
    ends = [row[4] for row in rows[1:]] + [len(data)]
    status = {number for number, name in enumerate(names, 1) if "StatusComponent" in name}
    player = {number for number, name in enumerate(names, 1) if "PlayerPawn" in name}
    passing = {number for number, name in enumerate(names, 1)
               if name.startswith("Weap") or any(word in name for word in _PASSING)}
    alive = {row[2][8:16] for row in rows if row[0] in status and len(row[2]) > 8}
    team, holder = _property(names, "TargetingTeam", "IntProperty"), _property(names, "OwnerInventory", "ObjectProperty")
    characters, tamed, built, owned = set(), set(), set(), set()
    for number, ((kind, _item, chain, has_place, start), end) in enumerate(zip(rows, ends)):
        if number % REST_EVERY == REST_EVERY - 1:
            rest(REST_FOR)
        mark = data.rfind(end_mark, start, end) if start < end else -1
        if mark < 0 or end == len(data) and end - mark - len(end_mark) not in (0, 4, 8):
            raise Unreadable("An object of the save isn’t whole.")       # after the last one the file ends
        if not has_place or not chain:
            continue
        own = chain[:8]
        if kind in player:
            characters.add(own)
        else:
            at = data.find(team, start, end) if team else -1
            if at < 0 or unpack(data, at + len(team))[0] < TAMED_TEAM:
                continue
            if own in alive:
                tamed.add(own)
            elif kind not in passing:
                built.add(own)
        owned.add(own)

    items = 0
    for number, ((_kind, is_item, _chain, _place, start), end) in enumerate(zip(rows, ends)):
        if number % REST_EVERY == REST_EVERY - 1:
            rest(REST_FOR)
        at = data.find(holder, start, end) if is_item and holder else -1
        if at < 0:
            continue
        where, inside = unpack(data, at + len(holder))[0], unpack(data, at + len(holder) + 4)[0]
        items += where == 0 and 0 <= inside < len(rows) and rows[inside][2][8:16] in owned

    def named(found):
        return frozenset((names[place - 1], number) for place, number in map(_NAME.unpack, found))
    return Kept(game_time, named(characters), named(tamed), named(built), items)


def _objects(data, read, names, properties_at, rest):
    """([(own name, class, properties start, properties end)] of everything that has a place, {own names that
    have a status component}). Own names stay the save's 8 bytes: comparing them needs no text."""
    unpack, size = _INT.unpack_from, len(data)
    status = {number for number, name in enumerate(names, 1) if "StatusComponent" in name}
    player = {number for number, name in enumerate(names, 1) if "PlayerPawn" in name}
    placed, owners, waiting = [], set(), None
    amount, at = read.amount(MAX_OBJECTS), read.at
    for number in range(amount):
        if number % REST_EVERY == REST_EVERY - 1:
            rest(REST_FOR)
        kind = unpack(data, at + 16)[0]            # after the 16-byte id: the class, then "is an item"
        many = unpack(data, at + 28)[0]
        if not 0 <= many <= 64 or not 1 <= kind <= len(names):
            raise ValueError("object")
        first = at + 32
        at = first + 8 * many + 8                  # its names, then two numbers about the map's own files
        has_place = unpack(data, at)[0]
        at += 28 if has_place else 4
        start = properties_at + unpack(data, at)[0]
        at += 8
        if waiting is not None:                    # an object's properties end where the next one's begin
            own, name, begin = waiting
            placed.append((own, name, begin, start if begin < start <= size else min(size, begin + PROPERTIES_MOST)))
            waiting = None
        if many > 1 and kind in status:
            owners.add(data[first + 8:first + 16])
        elif many and has_place and kind not in player:
            waiting = (data[first:first + 8], names[kind - 1], start)
    if waiting is not None:
        placed.append((*waiting, min(size, waiting[2] + PROPERTIES_MOST)))
    return placed, owners


def _property(names, name, kind):
    """The bytes a property starts with up to its value (name, type, size, place), or None when this save has no
    such property at all. A yes/no property has size 0: its value follows the head. One that names an object has 8."""
    try:
        return (_NAME.pack(names.index(name) + 1, 0) + _NAME.pack(names.index(kind) + 1, 0)
                + _NAME.pack({"BoolProperty": 0, "ObjectProperty": 8}.get(kind, 4), 0))
    except ValueError:
        return None
