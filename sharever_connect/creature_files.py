"""Which creatures a world really has, read from ARK's own server files and the unpacked mods on this PC.

Nothing here is a list that somebody has to keep up to date: a creature is a class that descends from the game's
PrimalDinoCharacter. Each Unreal package (.uasset) names its class, the parent class and only the values that differ
from the parent, so a value that is missing is looked up in the parent, across files and mods.

Where a creature can live comes from the same files: the spawn lists that the map's own levels use, what the mods add
to those lists or put in their place, the swaps of the map and of the mods, and the creatures that a mod's own world
actor brings. ``Creature.lives`` is the answer for one map. A map whose levels can't be read, or that use no spawn list,
gets the answer for all maps together, so the page is never empty.

Read only. Every size and count that comes out of a file is checked before it is used, links are never followed, and a
file that makes no sense is skipped and counted. What a folder holds is kept per installed version, so only a new or
updated mod is read again. ARK's own part comes with Connect for one ARK build (SHIPPED, written by
scripts/make_ark_creatures.py); with any other build it is read here.
"""

import json
import os
import struct
import time
from dataclasses import dataclass
from pathlib import Path

from .creatures import LIVES, NEVER, OTHER_MAPS, UNSURE, Creature

MAGIC = 0x9E2A83C1
WIDE_EXPORTS = 405                  # from this package version on, export sizes and offsets have 64 bits
FIRST_READ = 48 * 1024              # holds the whole header of most files
MAX_HEADER = 16 * 1024 * 1024
MAX_DEFAULTS = 8 * 1024 * 1024
MAX_ENTRIES = 200_000               # names, imports or exports of one file
MAX_NAME = 2048
MAX_FILES = 400_000
MAX_DEPTH = 32
MAX_PARENTS = 64
CREATURE = "/script/shootergame.primaldinocharacter"
SPAWN_LIST = "/script/shootergame.npcspawnentriescontainer"
GAME_DATA = "/script/shootergame.primalgamedata"
MAX_VALUES = 20_000
WANTED = {"DescriptiveName": "StrProperty", "DinoNameTag": "NameProperty", "bIsBossDino": "BoolProperty",
          "bCanBeTamed": "BoolProperty"}
OBJECTS, NUMBERS, TEXTS = "ArrayProperty:ObjectProperty", "ArrayProperty:FloatProperty", "ArrayProperty:StrProperty"
SWAP = {"FromClass": "ObjectProperty", "ToClasses": OBJECTS, "Weights": NUMBERS}
ACTOR = "actor"                     # a mod's own actor in every world: its file names the creatures it brings
A_MAP = "map:"                      # facts[A_MAP + "Ragnarok"]: the spawn lists and swaps of that map's own levels
MAX_LEVELS = 5_000                  # .umap files of one map
MAX_CUSTOM_VERSIONS = 1_000         # entries before a level's header size
ZONE = {"NPCsToSpawn": OBJECTS, "NPCsToSpawnStrings": TEXTS, "NPCRandomSpawnClassWeights": SWAP}
WANTED_ZONES = {"NPCSpawnEntries": ZONE}
MORE_ZONES = {"SpawnEntriesContainerClass": "ObjectProperty", "SpawnEntriesContainerClassString": "StrProperty",
              "AdditionalNPCSpawnEntries": ZONE}
INSTEAD = {"FromClass": "ObjectProperty", "ToClass": "ObjectProperty"}
WANTED_GAME_DATA = {"GlobalNPCRandomSpawnClassWeights": SWAP, "TheNPCSpawnEntriesContainerAdditions": MORE_ZONES,
                    "CoreNPCSpawnEntriesContainerAdditions": MORE_ZONES, "Remap_NPCSpawnEntries": INSTEAD,
                    "Remap_NPC": INSTEAD, "ServerExtraWorldSingletonActorClasses": OBJECTS}
KEPT_FORMAT = 2                     # raise it when a kept file must be read anew
MAX_KEPT = 64 * 1024 * 1024
SHIPPED = Path(__file__).parent / "assets/ark-creatures-v2.json"
SKIPPED_FOLDERS = {"maps", "movies", "ogg", "splash", "localization"}


class BadPackage(ValueError):
    pass


@dataclass
class Found:
    """One class of one file, before the parents are known."""
    key: str
    parent_key: str
    class_name: str
    package: str
    mod_id: str
    path: str


class Package:
    """The header of one cooked package: its names, imports and exports."""

    def __init__(self, data, read_more):
        if len(data) < 64 or struct.unpack_from("<I", data)[0] != MAGIC:
            raise BadPackage("not a package")
        version = struct.unpack_from("<i", data, 12)[0]
        start = _size_at(data)
        size = struct.unpack_from("<i", data, start)[0]
        if not 64 <= size <= MAX_HEADER:
            raise BadPackage("header size")
        if size > len(data):
            data = read_more(size)
            if len(data) < size:
                raise BadPackage("cut off")
        self.data, self.size = data[:size], size
        _, at = self._text(start + 4)
        try:
            count, names_at, exports, exports_at, imports, imports_at = struct.unpack_from("<6i", self.data, at + 4)
        except struct.error:
            raise BadPackage("header") from None
        self.wide = version >= WIDE_EXPORTS
        for number, start, width in ((count, names_at, 5), (exports, exports_at, 76 if self.wide else 68),
                                     (imports, imports_at, 28)):
            if not 0 <= number <= MAX_ENTRIES or start < 0 or start + number * width > size:
                raise BadPackage("table")
        self.names, at = [], names_at
        for _ in range(count):
            text, at = self._text(at)
            self.names.append(text)
        self.imports_at, self.import_count = imports_at, imports
        self.exports_at, self.export_count = exports_at, exports

    def _text(self, at):
        try:
            length = struct.unpack_from("<i", self.data, at)[0]
        except struct.error:
            raise BadPackage("text") from None
        at += 4
        end = at + (length if length >= 0 else -2 * length)
        if abs(length) > MAX_NAME or end > len(self.data):
            raise BadPackage("text")
        raw = self.data[at:end]
        return raw.decode("latin-1" if length >= 0 else "utf-16-le", "replace").rstrip("\0"), end

    def name(self, data, at):
        try:
            index, number = struct.unpack_from("<2i", data, at)
        except struct.error:
            raise BadPackage("name") from None
        if not 0 <= index < len(self.names):
            raise BadPackage("name")
        return self.names[index] + (f"_{number - 1}" if number > 0 else "")

    def imported(self, reference):
        """An import (a negative number) as "/package.object" in lower case, with the object's own spelling."""
        index = -reference - 1
        if not 0 <= index < self.import_count:
            raise BadPackage("import")
        at = self.imports_at + 28 * index
        name, outer = self.name(self.data, at + 20), struct.unpack_from("<i", self.data, at + 16)[0]
        for _ in range(8):
            if outer >= 0:
                raise BadPackage("import")
            index = -outer - 1
            if index >= self.import_count:
                raise BadPackage("import")
            at = self.imports_at + 28 * index
            outer = struct.unpack_from("<i", self.data, at + 16)[0]
            if not outer:
                return f"{self.name(self.data, at + 20)}.{name}".lower(), name
        raise BadPackage("import")

    def exports(self):
        """(class reference, parent reference, name, size, offset) of each export."""
        width, form = (76, "<2q") if self.wide else (68, "<2i")
        for index in range(self.export_count):
            at = self.exports_at + width * index
            kind, parent, _ = struct.unpack_from("<3i", self.data, at)
            size, offset = struct.unpack_from(form, self.data, at + 24)
            yield kind, parent, self.name(self.data, at + 12), size, offset

    def all_imported(self):
        """The key of every import that has one."""
        for index in range(self.import_count):
            try:
                yield self.imported(-index - 1)[0]
            except BadPackage:
                continue

    def blueprint_class(self):
        """(class name, parent key) of the class this file defines, or None."""
        for kind, parent, name, _, _ in self.exports():
            if parent and kind < 0 and name.endswith("_C") and self.imported(kind)[1] == "BlueprintGeneratedClass":
                if parent > 0:
                    return None                       # the parent is in the same file: not a creature of its own
                return name, self.imported(parent)[0]
        return None

    def defaults_at(self, class_name):
        for _, _, name, size, offset in self.exports():
            if name == "Default__" + class_name:
                if not 0 < size <= MAX_DEFAULTS or offset < 0:
                    raise BadPackage("defaults")
                return offset, size
        return None

    def values(self, data, wanted, at=0, depth=0):
        """(the wanted values, where they end) out of the bytes of a class' defaults, or of one struct inside them.

        wanted: {name: kind}, or {name: {…}} for an array of structs. An object is given as its (key, name), or None.
        """
        found = {}
        for _ in range(MAX_VALUES):
            name = self.name(data, at)
            if name == "None":
                return found, at + 8
            kind = self.name(data, at + 8)
            try:
                size, index = struct.unpack_from("<2i", data, at + 16)
            except struct.error:
                raise BadPackage("value") from None
            at += 24
            inner = self.name(data, at) if kind in ("StructProperty", "ByteProperty", "ArrayProperty") else ""
            at += 8 if inner else 0
            if size < 0 or at + size > len(data):
                raise BadPackage("value")
            wish = wanted.get(name)
            if wish and index == 0:
                if isinstance(wish, dict):
                    if kind == "ArrayProperty" and inner == "StructProperty" and depth < 4:
                        found[name] = self._structs(data, wish, at, at + size, depth)
                elif wish == kind == "BoolProperty":
                    found[name] = data[at:at + 1] == b"\x01"
                elif wish == kind == "NameProperty":
                    found[name] = self.name(data, at)
                elif wish == kind == "StrProperty":
                    found[name] = _string(data[at:at + size])
                elif wish == kind == "ObjectProperty":
                    found[name] = self.object(data, at)
                elif wish == f"{kind}:{inner}":
                    found[name] = self._list(data, inner, at, size)
            at += size + (kind == "BoolProperty")
        raise BadPackage("too many values")

    def object(self, data, at):
        reference = struct.unpack_from("<i", data, at)[0] if at + 4 <= len(data) else 0
        return self.imported(reference) if reference < 0 else None

    def _count(self, data, at, size, width):
        count = struct.unpack_from("<i", data, at)[0] if size >= 4 else -1
        if not 0 <= count <= MAX_ENTRIES or 4 + count * width > size:
            raise BadPackage("array")
        return count

    def _list(self, data, inner, at, size):
        count = self._count(data, at, size, 4)
        if inner == "StrProperty":
            texts, place = [], at + 4
            for _ in range(count):
                texts.append(_string(data[place:at + size]))
                width = struct.unpack_from("<i", data, place)[0]
                place += 4 + (width if width >= 0 else -2 * width)
            return texts
        if inner == "FloatProperty":
            return list(struct.unpack_from(f"<{count}f", data, at + 4))
        return [self.object(data, at + 4 + 4 * index) for index in range(count)]

    def _structs(self, data, wanted, at, end, depth):
        items, place = [], at + 4
        for _ in range(self._count(data, at, end - at, 8)):
            item, place = self.values(data, wanted, place, depth + 1)
            if place > end:
                raise BadPackage("array")
            items.append(item)
        return items


def _size_at(data):
    """Where a header says its own size: behind the list of version numbers that a level has and a class file hasn't."""
    at = 24
    try:
        count = struct.unpack_from("<i", data, 20)[0]
        if not 0 <= count <= MAX_CUSTOM_VERSIONS:
            raise BadPackage("header")
        for _ in range(count):
            length = struct.unpack_from("<i", data, at + 20)[0]
            if abs(length) > MAX_NAME:
                raise BadPackage("header")
            at += 24 + (length if length >= 0 else -2 * length)
        struct.unpack_from("<i", data, at)
    except struct.error:
        raise BadPackage("header") from None
    return at


def _string(raw):
    if len(raw) < 4:
        raise BadPackage("text")
    length = struct.unpack_from("<i", raw)[0]
    wide = length < 0
    if abs(length) > MAX_NAME or 4 + (-2 * length if wide else length) > len(raw):
        raise BadPackage("text")
    text = raw[4:4 + (-2 * length if wide else length)].decode("utf-16-le" if wide else "latin-1", "replace")
    return " ".join("".join(c if c.isprintable() else " " for c in text.rstrip("\0")).split())


def read_package(path, level=False):
    """The header of a file, or None when it can't define a class. ``level``: a map's file, which defines none."""
    with open(path, "rb") as file:
        data = file.read(FIRST_READ)
        if len(data) < 64 or struct.unpack_from("<I", data)[0] != MAGIC:
            return None                               # ARK's own few files that aren't packages

        def more(size):
            file.seek(0)
            return file.read(size)
        if level:
            return Package(data, more)
        size = struct.unpack_from("<i", data, 24)[0]
        if len(data) < size <= MAX_HEADER:
            data = more(size)
        return Package(data, more) if b"BlueprintGeneratedClass\0" in data[:max(0, size)] else None


def files_in(root, rest=lambda: None, kind=".uasset"):
    """The files of one kind below a folder, without following a link."""
    waiting, seen = [(str(root), 0)], 0
    while waiting:
        rest()
        folder, depth = waiting.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or entry.is_junction():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth < MAX_DEPTH:
                        waiting.append((entry.path, depth + 1))
                elif entry.name.lower().endswith(kind):
                    seen += 1
                    if seen > MAX_FILES:
                        return
                    yield entry.path
            except OSError:
                continue


def own_package(package, tail):
    """The name a file has inside the game. A mod's folder is its number here, but its name in the game."""
    end = "/" + tail.lower()
    for name in package.names:
        if name.startswith("/Game/") and name.lower().endswith(end):
            return name
    return ""


def scan_folder(content, folder, mod_id, rest=lambda: None, looked=lambda files: None):
    """Every class that the files of one folder define: (list of Found, files looked at, files skipped)."""
    found, files, skipped = [], 0, 0
    base = Path(folder)
    for path in files_in(base, rest):
        files += 1
        rest()
        if files % 500 == 0:
            looked(500)
        try:
            package = read_package(path)
            made = package and package.blueprint_class()
            if not made:
                continue
            tail = Path(path).relative_to(base).with_suffix("").as_posix()
            name = own_package(package, tail) or "/Game/" + Path(path).relative_to(content).with_suffix("").as_posix()
            found.append(Found(f"{name}.{made[0]}".lower(), made[1], made[0], name, mod_id, path))
        except (BadPackage, OSError):
            skipped += 1
    looked(files % 500)
    return found, files, skipped


def _values(found, wanted=WANTED):
    package = read_package(found.path)
    place = package and package.defaults_at(found.class_name)
    if not place:
        return {}
    with open(found.path, "rb") as file:
        file.seek(place[0])
        return package.values(file.read(place[1]), wanted)[0]


def _swap(item):
    """[class key, class, [[key, share], …]] out of one entry, or None when it says nothing."""
    source, targets, weights = item.get("FromClass"), item.get("ToClasses", []), item.get("Weights", [])
    pairs = [(target[0], weight) for target, weight in zip(targets, weights + [1.0] * (len(targets) - len(weights)))
             if target and 0 < weight < 1e9]                  # also leaves out "not a number"
    whole = sum(weight for _, weight in pairs)
    return [source[0], source[1], [[key, weight / whole] for key, weight in pairs]] if source and whole else None


def _zone(entries):
    """The keys of the creatures that these spawn entries name, by reference or by path."""
    keys = set()
    for entry in entries:
        keys.update(item[0] for item in entry.get("NPCsToSpawn", ()) if item)
        keys.update(filter(None, map(_as_key, entry.get("NPCsToSpawnStrings", ()))))
    return keys


def _as_key(path):
    """The key that a class' path in a text means, or None: "Blueprint'/Game/A/B.B'"."""
    path = path.split("'")[1] if path.count("'") == 2 else path
    if not path.startswith("/") or "." not in path:
        return None
    return path.lower() if path.lower().endswith("_c") else path.lower() + "_c"


def _swaps(items):
    return [swap for swap in map(_swap, items) if swap]


def _entries(items):
    """[the creatures these spawn entries name, the ones an entry swaps some of them for]"""
    named, swapped = _zone(items), set()
    for item in items:
        swapped |= reach(_zone([item]), _swaps(item.get("NPCRandomSpawnClassWeights", ())))
    return [sorted(named), sorted(swapped - named)]


def reach(keys, swaps):
    """``keys`` with everything that swaps can make of them, one after the other."""
    makes = {}
    for source, _, targets in swaps:
        makes.setdefault(source, set()).update(key for key, _share in targets)
    found, waiting = set(keys), list(keys)
    while waiting:
        new = makes.get(waiting.pop(), set()) - found
        found |= new
        waiting += new
    return found


def _facts(found, root):
    """What one class' own file says, as plain lists and texts that can be kept."""
    if root == SPAWN_LIST:
        entries = _values(found, WANTED_ZONES).get("NPCSpawnEntries")
        return {"entries": _entries(entries)} if entries else {}
    if root == GAME_DATA:
        data, adds = _values(found, WANTED_GAME_DATA), []
        for field in ("TheNPCSpawnEntriesContainerAdditions", "CoreNPCSpawnEntriesContainerAdditions"):
            for addition in data.get(field, ()):
                known = addition.get("SpawnEntriesContainerClass")
                target = known[0] if known else _as_key(addition.get("SpawnEntriesContainerClassString", ""))
                adds.append([target or "", *_entries(addition.get("AdditionalNPCSpawnEntries", ()))])

        def instead(field):
            return [[item["FromClass"][0], item["ToClass"][0]] for item in data.get(field, ())
                    if item.get("FromClass") and item.get("ToClass")]
        return {"adds": adds, "swaps": _swaps(data.get("GlobalNPCRandomSpawnClassWeights", ())),
                "lists": instead("Remap_NPCSpawnEntries"), "others": instead("Remap_NPC"),
                "actors": [item[0] for item in data.get("ServerExtraWorldSingletonActorClasses", ()) if item]}
    if root == ACTOR:
        package = read_package(found.path)
        return {"names": sorted({key for key in package.all_imported() if key.endswith("_c")
                                 and not key.startswith("/script/")}) if package else []}
    return _values(found)


def map_facts(first, lists, rest=lambda: None):
    """What a map's own levels say: {"used": the spawn lists among ``lists`` that they name, "swaps": the map's own}.
    ``first`` is the map's main level; the others are in its folder, and few of them are named by it."""
    used, swaps = set(), []
    for number, path in enumerate(files_in(Path(first).parent, rest, ".umap")):
        if number >= MAX_LEVELS:
            break
        rest()
        try:
            package = read_package(path, level=True)
            if package is None:
                continue
            used.update(key for key in package.all_imported() if key in lists)
            if os.path.normcase(path) == os.path.normcase(str(first)):
                swaps = _map_swaps(package, path)
        except (BadPackage, OSError, struct.error):
            continue
    return {"used": sorted(used), "swaps": swaps}


def _map_swaps(package, path):
    """ARK's Alphas come this way: the main level's world settings swap some Rexes for the Alpha."""
    for kind, _, _, size, offset in package.exports():
        if kind < 0 and "WorldSettings" in package.imported(kind)[1] and 0 < size <= MAX_DEFAULTS and offset > 0:
            with open(path, "rb") as file:
                file.seek(offset)
                return _swaps(package.values(file.read(size), {"NPCRandomSpawnClassWeights": SWAP})[0].get(
                    "NPCRandomSpawnClassWeights", ()))
    return []


def add_maps(content, classes, facts, rest=lambda: None):
    """Reads ARK's maps whose facts aren't known yet. ``classes``: ARK's own, with all that lead to a spawn list."""
    from .ark_worlds import MAPS
    missing = {map_id: Path(content) / level for map_id, (_name, level) in MAPS.items() if A_MAP + map_id not in facts}
    missing = {map_id: level for map_id, level in missing.items() if level.is_file()}
    if missing:
        by_key = {item.key: item for item in classes}
        lists = {key for key in by_key if _chain(by_key, key)[1] == SPAWN_LIST}
        for map_id, level in missing.items():
            facts[A_MAP + map_id] = map_facts(level, lists, rest)


def _chain(by_key, key):
    """(a class and its parents, the class of the game's own code they lead to)"""
    chain = []
    while key in by_key and len(chain) < MAX_PARENTS:
        chain.append(by_key[key])
        key = by_key[key].parent_key
    return chain, key


def _places(by_key, facts, says, lists, actors, map_id):
    """(names that can live on this map, names that can on some map, those that only a mod's own actor brings, those
    that a spawn list of this map names itself, {name: the classes that the map's own swaps give its place}), from what
    the files say. ``lists``: the one swap list that counts for each creature (as in creatures())."""
    adds, swaps, instead = [], [[source, name, targets] for source, (_, name, targets) in lists.items()], {}
    for each in says:
        adds += each.get("adds", ())
        swaps += [[source, "", [[target, 1.0]]] for source, target in each.get("others", ())]
        for source, target in each.get("lists", ()):
            instead.setdefault(source, target)
    held = {key: facts[key]["entries"] for key in by_key if "entries" in facts.get(key, ())}
    brought = {key for actor in actors for key in facts.get(actor, {}).get("names", ())}
    maps = {key[len(A_MAP):]: each for key, each in facts.items() if key.startswith(A_MAP)}

    def names(entries, own, more=()):
        keys = set(more).union(*(part for entry in entries for part in entry))
        return {by_key[key].class_name.casefold() for key in reach(keys, swaps + own) if key in by_key}

    by_actors = names((), [], brought)
    anywhere = names([*held.values(), *(entry for _, *entry in adds)],
                     [swap for each in maps.values() for swap in each["swaps"]])
    used = set(maps.get(map_id, {}).get("used", ()))
    def listed(entries):
        return {by_key[key].class_name.casefold() for entry in entries for key in entry[0] if key in by_key}
    if not used:
        return (anywhere, anywhere, by_actors - anywhere,
                listed([*held.values(), *(entry for _, *entry in adds)]), {})
    zones = {instead.get(key, key) for key in used}
    entries = [entry for target, *entry in adds if target in used or target in zones]
    for key in zones:                                           # a list without entries has those of its parent
        entries += [held[item.key] for item in _chain(by_key, key)[0] if item.key in held][:1]
    here, gives = names(entries, maps[map_id]["swaps"]), {}
    for _source, name, targets in maps[map_id]["swaps"]:
        for key, _share in targets:
            if key in by_key and by_key[key].class_name != name:
                gives.setdefault(by_key[key].class_name.casefold(), set()).add(name)
    return here, anywhere, by_actors - here, listed(entries), gives


def creatures(classes, facts, order, rest=lambda: None, map_id=""):
    """(creatures, files skipped) out of all classes, with each missing value taken from the parent.

    facts: {class key: what its file says}, as far as it is known already; what had to be read is added to it.
    order: the mods as the world loads them. Where several of them swap the same creature, the first one's list counts,
    and ARK's own only where no mod has one (as counted in two real worlds, 24 Dec).
    """
    by_key, skipped = {}, 0
    for found in classes:
        by_key.setdefault(found.key, found)

    def told(found, root):
        nonlocal skipped
        if found.key not in facts:
            try:
                facts[found.key] = _facts(found, root)
            except (BadPackage, OSError, AttributeError):       # the file is damaged, or went away meanwhile
                facts[found.key] = {}
                skipped += 1
        return facts[found.key]

    zones, dinos, lists, sources, actors = set(), [], {}, [], []
    rank = {mod: place for place, mod in enumerate(order)}
    for found in by_key.values():
        rest()
        chain, key = _chain(by_key, found.key)
        if key == CREATURE:
            dinos.append((found, chain))
        elif key in (SPAWN_LIST, GAME_DATA):
            says = told(found, key)
            sources.append(says)
            zones.update(says.get("entries", ((),))[0], *(named for _, named, _swapped in says.get("adds", ())))
            for actor in says.get("actors", ()):
                if actor in by_key:
                    actors.append(actor)
                    told(by_key[actor], ACTOR)
            place = rank.get(found.mod_id, len(rank))
            for source, name, targets in says.get("swaps", ()):
                if source not in lists or place < lists[source][0]:
                    lists[source] = place, name, targets
    stands_in = {}
    for _, name, targets in lists.values():
        for key, share in targets:
            stands_in.setdefault(key, {}).setdefault(name, 0.0)
            stands_in[key][name] += share

    here, anywhere, by_actors, listed, gives = _places(by_key, facts, sources, lists, actors, map_id)

    def lives(found, boss):
        """(Creature.lives, Creature.placed). ARK's lines and saves know a class only by its name. That a mod's actor
        knows a boss says nothing: it may only watch over its arena."""
        name = found.class_name.casefold()
        placed = name in by_actors and not boss
        return (LIVES if name in here or placed else OTHER_MAPS if name in anywhere
                else NEVER if found.mod_id == "0" else UNSURE), placed

    def value(chain, name, otherwise):
        return next((says[name] for says in (told(item, CREATURE) for item in chain) if name in says), otherwise)

    result = []
    for found, chain in dinos:
        rest()
        name, tag = value(chain, "DescriptiveName", ""), value(chain, "DinoNameTag", "")
        if not name:
            continue                                            # a base for other classes, not a creature
        parent = next((item.class_name for step, item in enumerate(chain[1:], 1)
                       if item.mod_id == "0" and value(chain[step:], "DescriptiveName", "")), "")
        boss = value(chain, "bIsBossDino", False)
        result.append(Creature(found.class_name, name, "" if tag == "None" else tag,
                               "" if found.mod_id == "0" else found.mod_id, boss,
                               value(chain, "bCanBeTamed", True), parent, found.key in zones,
                               tuple(sorted(stands_in.get(found.key, {}).items())), *lives(found, boss),
                               found.class_name.casefold() in listed,
                               tuple(sorted(gives.get(found.class_name.casefold(), ())))))
    return tuple(sorted(result, key=lambda item: (rank.get(item.mod, -1), item.cls.lower()))), skipped


def game_folders(content):
    """ARK's own folders and the folders of its official maps: everything but the Workshop mods."""
    content = Path(content)
    folders = []
    for parent, wanted in ((content, lambda name: name.lower() not in SKIPPED_FOLDERS | {"mods"}),
                           (content / "Mods", lambda name: not name.isdigit())):
        try:
            entries = sorted(os.scandir(parent), key=lambda entry: entry.name.lower())
        except OSError:
            continue
        folders += [Path(entry.path) for entry in entries if wanted(entry.name) and not entry.is_symlink()
                    and not entry.is_junction() and entry.is_dir(follow_symlinks=False)]
    return folders


class Kept:
    """What the folders of ARK and of each mod hold, one small file per mod, valid for one installed version."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def load(self, content, mod_id, version):
        """(classes, facts, files, skipped), or None when it has to be read."""
        return _from_file(self.folder / f"creatures-{mod_id}.json", content, mod_id, version)

    def save(self, content, mod_id, version, *known):
        """Losing this only means reading the folder again, so a failure is no error."""
        path = self.folder / f"creatures-{mod_id}.json"
        partial = path.with_suffix(".tmp")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            partial.write_text(as_text(content, mod_id, version, *known), encoding="utf-8")
            os.replace(partial, path)
        except (OSError, ValueError):
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass


def as_text(content, mod_id, version, classes, facts, files, skipped):
    """What is kept of one mod, or of ARK ("0"). A mod's class may descend from another mod's, so all of them stay; of
    ARK only what leads to a creature, a spawn list or game data."""
    if mod_id == "0":
        classes = [item for item in classes if item.key in facts]
    return json.dumps({
        "format": KEPT_FORMAT, "version": version, "files": files, "skipped": skipped,
        "classes": [[item.class_name, item.parent_key, item.package,
                     Path(item.path).relative_to(content).as_posix()] for item in classes],
        "facts": facts}, separators=(",", ":"))


def _from_file(path, content, mod_id, version):
    try:
        if not version or path.stat().st_size > MAX_KEPT:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["format"] != KEPT_FORMAT or data["version"] != version:
            return None
        classes = []
        for class_name, parent_key, package, place in data["classes"]:
            if ".." in place or ":" in place or place.startswith(("/", "\\")):
                return None
            classes.append(Found(f"{package}.{class_name}".lower(), parent_key, class_name, package, mod_id,
                                 str(Path(content) / place)))
        facts = data["facts"]
        if not all(isinstance(value, dict) and _sound(value) for value in facts.values()):
            return None
        return classes, facts, int(data["files"]), int(data["skipped"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


KEPT_KINDS = {"DescriptiveName": str, "DinoNameTag": str, "bIsBossDino": bool, "bCanBeTamed": bool}


def _sound(facts):
    """Whether kept facts have the shape that creatures() expects."""
    return (all(isinstance(facts[name], kind) for name, kind in KEPT_KINDS.items() if name in facts)
            and all(isinstance(key, str) for field in ("actors", "names", "used") for key in facts.get(field, ()))
            and all(isinstance(target, str) and all(isinstance(key, str) for key in (*named, *swapped))
                    for target, named, swapped in (*facts.get("adds", ()), *(
                        [("", *facts["entries"])] if "entries" in facts else ())))
            and all(isinstance(source, str) and isinstance(target, str)
                    for field in ("lists", "others") for source, target in facts.get(field, ()))
            and all(isinstance(source, str) and isinstance(name, str)
                    and all(isinstance(key, str) and isinstance(share, (int, float)) for key, share in targets)
                    for source, name, targets in facts.get("swaps", ())))


class Stopped(Exception):
    """The reading was cancelled. Nothing half-read is kept."""


class Pauses:
    """Gives the window its turn: after WORK seconds of reading, PAUSE seconds of nothing. Raises Stopped."""
    WORK, PAUSE = 0.008, 0.004

    def __init__(self, stop):
        self.stop, self.since = stop, time.monotonic()

    def __call__(self):
        if time.monotonic() - self.since >= self.WORK:
            if self.stop():
                raise Stopped
            time.sleep(self.PAUSE)
            self.since = time.monotonic()


def versions(install, mod_ids):
    """{"0": ARK's build, Workshop id: installed version}, "" where Connect has no receipt."""
    from .ark_workshop import Workshop, read_record
    from .server_preparation import RECEIPT

    found = {"0": str((read_record(Path(install) / RECEIPT) or {}).get("buildId", ""))}
    workshop = Workshop(Path(install), Path(install) / "studio")
    for mod in mod_ids:
        found[mod] = str((read_record(workshop._receipt(mod)) or {}).get("version", ""))
    return found


def read(install, mod_ids, *, map_id="", stop=lambda: False, progress=lambda files: None, kept=None,
         known_versions=None):
    """The creatures of ARK itself and of these mods, given in their load order, and whether each can live on the map
    ``map_id``. Slow the first time.

    Raises Stopped when stop() says so. progress(files looked at so far).
    """
    content = Path(install) / "server/ShooterGame/Content"
    mods = list(dict.fromkeys(str(mod) for mod in mod_ids if str(mod).isdigit() and str(mod) != "0"))
    version = known_versions or versions(install, mods)
    rest, done, parts = Pauses(stop), 0, []

    def looked(files):
        nonlocal done
        done += files
        progress(done)
    for mod_id in ["0"] + mods:
        known = _from_file(SHIPPED, content, "0", version.get("0", "")) if mod_id == "0" else None
        if not known and kept:
            known = kept.load(content, mod_id, version.get(mod_id, ""))
        before = len(known[1]) if known else -1
        if not known:
            classes, files, skipped = [], 0, 0
            for folder in game_folders(content) if mod_id == "0" else [content / "Mods" / mod_id]:
                found, some, bad = scan_folder(content, folder, mod_id, rest, looked)
                classes, files, skipped = classes + found, files + some, skipped + bad
            known = classes, {}, files, skipped
        parts.append((mod_id, known, before))
    everything = [found for _, known, _ in parts for found in known[0]]
    facts = {key: says for _, known, _ in parts for key, says in known[1].items()}
    add_maps(content, parts[0][1][0], facts, rest)
    result, _ = creatures(everything, facts, mods, rest, map_id)
    for mod_id, known, before in parts:
        mine = {item.key: facts[item.key] for item in known[0] if item.key in facts}
        if mod_id == "0":
            mine.update({key: says for key, says in facts.items() if key.startswith(A_MAP)})
        if kept and version.get(mod_id) and before != len(mine):
            kept.save(content, mod_id, version[mod_id], known[0], mine, known[2], known[3])
    return result
