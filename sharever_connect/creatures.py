"""The Creatures page without its widgets (0.5.5): species, how many live, and what a switch changes.

ARK's spawn zones pick a species, then the mods may swap the plain one for a kind of their own, then
NPCReplacements takes out what the world doesn't want, and the zone picks again until it is full (measured in two
worlds, 24 Dec). That is what the page can promise, and all it promises:

- One kind on or off, exactly. A kind is what a player would call one: all classes of one name from one source. A
  species has two switches: ARK's own kinds, and the ones from mods. A mod's plain copy of an ARK creature (the same
  name, another class) goes with ARK's own: to a player it is the plain one.
- Which kinds can live in this world, as far as the map's and the mods' files say (``Creature.lives``). A kind nobody
  can place stays reachable; only what surely never lives in the wild is left out.
- Switching kinds off doesn't make the world emptier, the others take the places. Only ARK's "Number of wild
  creatures" does.

- Rarer or more common, never by how much. ARK takes that per name tag, and it only counts for a creature that a
  spawn list of the map names itself (``Creature.picked``). In a plain Ragnarok a weight of 5 made 2.2 times the
  Raptors and 0.1 left a fifth of the Pteranodons (25 Dec). An Alpha has no place of its own: a fixed share of the
  plain ones turns into it, and most modded kinds come the same way (``comes_with``).

``Creature`` is one class as the installed game and mod files describe it (creature_files), ``Living`` what the
save holds (creature_count), ``Rules`` what the world's Game.ini lines say (creature_rules).
"""

import re
from collections import Counter
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache

from .creature_rules import COMMON, DEALS, OFF, UNTAMEABLE, fits

ARK, UNKNOWN = "", "?"         # Creature.mod of the game itself, and of a class no file here describes
ON, SOME, STOPPED, NONE = "on", "some", "off", "none"     # a switch: all on, some on, all off, nothing to switch
# Where a creature lives: on this map; it is there, though nothing says how it came (a boss); on other maps only;
# nobody can tell (a mod's class that no spawn list names); never in the wild (ARK's own class that none names).
LIVES, THERE, OTHER_MAPS, UNSURE, NEVER = "lives", "there", "other maps", "unsure", "never"
_TAIL = re.compile(r"(?:_Character)?(?:_BP)?(?:_C)?$", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+")
_BRACKET = re.compile(r"\s*\([^()]*\)\s*$")
_COUNTER = re.compile(r"v?\d+")
_BASE = re.compile(r"_base(?:_\w+)?$", re.IGNORECASE)      # "Dimorphodon_Base_AE" is a mod's own Dimorphodon
_EXTRA = {"minion", "child", "base", "old", "lvl", "vers", "no", "ac", "noac"}    # after a name they say what it is for, not what it is
SHORT = 4                     # letters a shortened name has at least: "Allo"
CLOSE, LONG = 2, 7            # "Titanboa" is ARK's Titanoboa: letters that may differ, letters the name has at least
NEARLY_ALL = 0.8              # of the names that share some words: then a real name is the better title
# Two ways to say one word; "-saurus" is "-saur" as well. To players "Giga" is never the Gigantopithecus.
_SAME = {"rhinoceros": "rhino", "yuty": "yutyrannus", "giga": "giganotosaur"}
# One animal, one card (25 Dec: "not Fire Wyvern but Wyvern, and its kinds under it"). What a card is called, and the
# other names that mean the same animal, as _key writes them: what ends with one of them is a kind of it.
ONE_ANIMAL = {
    "Wyvern": "wyvern", "Dragon": "dragon", "Reaper": "reaper reaperking reaperqueen reaperprince reaperempress nameless "
    "namelessqueen", "Golem": "golem rockelemental lavaelemental rockgolem", "Jug Bug": "jugbug",
    "Dire Bear": "bear direbear polarbear", "Gigantopithecus": "bigfoot", "Ichthyosaurus": "dolphin",
    "Cnidaria": "jellyfish", "Pulmonoscorpius": "scorpion pulminoscorpius", "Meganeura": "dragonfly", "Lymantria": "moth",
    "Beelzebufo": "frog froggy", "Procoptodon": "kangaroo", "Titanoboa": "titanboa", "Triceratops": "trike",
    "Titanomyrma": "ant titanomyrmadrone titanomyrmasoldier", "Araneo": "spider tarantula spiderling",
    "Giant Bee": "bee queenbee giantqueenbee", "Direwolf": "wolf cavewolf direwolf", "Sabertooth": "saber",
    "Deathworm": "iceworm icewormmale icewormqueen", "Titan": "titan kingtitan", "Megaloceros": "stag",
    "Carbonemys": "turtle", "Gacha": "gachaclaus", "Kairuku": "penguino penguin", "Dodo": "zomdodo", "Coelacanth": "coel", "Anglerfish": "angler", "Pegasus": "legendarypegasus",
}
_ANIMAL = {word: title for title, words in ONE_ANIMAL.items() for word in words.split()}
# Animals of their own, though their name ends with (or holds) another one's.
OWN_ANIMAL = {"indominusrex": "Indominus Rex", "indomrex": "Indominus Rex", "dodorex": "DodoRex",
              "dodowyvern": "DodoWyvern", "dodoreaper": "DodoReaper", "indominusshark": "Indominus Shark",
              "indomshark": "Indominus Shark"}
# Last words that say a rank or a part, not an animal: they make no family.
_NO_ANIMAL = {"boss", "king", "queen", "prince", "guardian", "god", "unit", "drone", "mother", "male", "female", "lord",
              "overlord", "destroyer", "creator", "ocean", "sea", "stone", "school", "swarm", "one", "above", "below",
              "minion", "spirit", "ghost", "armageddon", "daddy", "monkey", "flock", "spawn", "revenge"}


@dataclass(frozen=True)
class Creature:
    cls: str                   # as the game spells it: "Rex_Character_BP_C"
    name: str                  # "Rex"
    tag: str = ""              # DinoNameTag: ARK's own word for its family
    mod: str = ARK             # the Workshop id it comes from
    boss: bool = False         # switched off only when it lives in the wild
    tameable: bool = True
    parent: str = ""           # the nearest named creature of ARK it is built on
    zones: bool = False        # a spawn zone's own list names it
    stands_in: tuple = ()      # ((class, share 0 to 1), ...): the creatures whose place a mod gives it
    lives: str = LIVES
    placed: bool = False       # only a mod's own world actor brings it here: a switch may do nothing for it
    picked: bool = False       # a spawn list of this map names it itself: how common it is can be set
    turns_from: tuple = ()     # the classes the map itself turns into this one now and then: a Rex into an Alpha

    @property
    def key(self):
        return self.cls.casefold()


@dataclass(frozen=True)
class Variety:
    """One kind of a species: every class of one name from one source, bosses by themselves."""
    classes: tuple             # Creatures, never none
    wild: int = 0

    @property
    def name(self):
        return self.classes[0].name

    @property
    def mod(self):
        return self.classes[0].mod

    @property
    def boss(self):
        return self.classes[0].boss

    @property
    def key(self):
        return self.classes[0].key

    @property
    def tameable(self):
        return any(item.tameable for item in self.classes)

    @cached_property
    def lives(self):
        found = {item.lives for item in self.classes}
        return next(place for place in (LIVES, THERE, OTHER_MAPS, UNSURE, NEVER) if place in found)

    @property
    def placed(self):
        """Whether it may still appear while it is off."""
        return any(item.placed for item in self.classes)

    @cached_property
    def here(self):
        return self.lives in (LIVES, THERE)

    @cached_property
    def elsewhere(self):
        """It may live somewhere, only nothing says it can here: behind "Show more". A boss is never offered so."""
        return not self.boss and self.lives in (OTHER_MAPS, UNSURE)

    @cached_property
    def tags(self):
        """The name tags that say how common it is here, as the game spells them. None: ARK has no way to set it."""
        found = {}
        for item in self.classes:
            if item.picked and item.tag and not item.boss and fits(COMMON, item.tag):
                found.setdefault(item.tag.casefold(), item.tag)
        return tuple(found.values())

    def about(self, names):
        """Whether one of its classes is among these casefolded ``names``."""
        return bool(names) and any(item.key in names for item in self.classes)


@dataclass(frozen=True)
class Species:
    title: str
    own: tuple                 # Varieties of ARK, and plain copies of them from mods
    mods: tuple                # Varieties from mods
    home: str = ""             # what its row goes by: the name key of the creature its kinds are variants of

    @property
    def kinds(self):
        return self.own + self.mods

    @cached_property
    def wild_mods(self):
        return sum(kind.wild for kind in self.mods)

    @cached_property
    def wild(self):
        return sum(kind.wild for kind in self.own) + self.wild_mods

    @property
    def key(self):
        return self.home or _key(self.title)


def readable(cls):
    """A name for a class no file here describes: "Mega_Dragolf_Character_BP_C" is "Mega Dragolf"."""
    words = _TAIL.sub("", cls).replace("_", " ").strip()
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words) or cls


@lru_cache(maxsize=20_000)
def _words(name):
    """A name's words as they are compared: "Alpha X-Allosaurus Minion" is alpha, x, allosaur."""
    name = bare = _BASE.sub("", name) or name
    while _BRACKET.search(bare):
        bare = _BRACKET.sub("", bare)
    words = [word.casefold() for word in _WORD.findall(bare)] or [word.casefold() for word in _WORD.findall(name)]
    while len(words) > 1 and (words[-1] in _EXTRA or _COUNTER.fullmatch(words[-1])):
        words.pop()
    return tuple(word[:-2] if word.endswith("saurus") else _SAME.get(word, word) for word in words)


def name_words(name):
    """A creature's name as the words it is found by: "Alpha X-Allosaurus" is alpha, x, allosaur."""
    return _words(name)


def _extra(name):
    """Whether the name says more than the creature: "Rex Minion", "Rex (Alpha)"."""
    return bool(_BRACKET.search(name)) or (_WORD.findall(name) or [""])[-1].casefold() in _EXTRA


def _key(name):
    """One key for all ways to write a name: "Direbear" and "Dire Bear", "Mosasaur" and "Mosasaurus"."""
    return "".join(_words(name)) or name.casefold()


def _says(name, key):
    """Whether ``name`` holds the name with this key as whole words: "Alpha T-Rex" says Rex, "Giant Bee" doesn't
    say Ant."""
    words = _words(name)
    return any("".join(words[start:end]) == key for start in range(len(words))
               for end in range(start + 1, len(words) + 1))


def _endings(name):
    """The keys a name ends with, longest first: "Eternal Dire Bear" is a Dire Bear, not a Bear."""
    words = _words(name)
    return ["".join(words[start:]) for start in range(len(words))]


def species(creatures, living=None):
    """[Species] by title, from the installed ``creatures`` and the save's ``living`` ones. A class that lives in
    the world but is in no file here still gets a place, under a name made from its class."""
    counts = {cls.casefold(): kind.wild for cls, kind in (living.kinds if living else {}).items()}
    known = {}
    for item in creatures:
        if item.name:
            known.setdefault(item.key, item)
    for cls in (living.kinds if living else ()):
        known.setdefault(cls.casefold(), Creature(cls, readable(cls), mod=UNKNOWN))
    for key, item in known.items():
        if counts.get(key) and item.lives != LIVES:
            known[key] = replace(item, lives=THERE if item.boss else LIVES)
    titles, groups = _homes(known)
    found = []
    for home, items in groups.items():
        items.sort(key=lambda item: (" ".join(item.name.casefold().split()), item.mod != ARK, item.boss, item.key))
        plain = {home, _key(titles[home])}
        from_ark = any(item.mod == ARK and not item.boss and item.lives != NEVER for item in items)
        own, mods = {}, {}
        for item in items:
            copy = from_ark and not item.boss and _key(item.name) in plain and not _extra(item.name)
            (own if item.mod == ARK or copy else mods).setdefault(
                (" ".join(item.name.casefold().split()), item.mod, item.boss), []).append(item)
        found.append(Species(titles[home], *(tuple(
            Variety(tuple(classes), sum(counts.get(item.key, 0) for item in classes)) for classes in side.values())
            for side in (own, mods)), home))
    return sorted(found, key=lambda item: (item.title.casefold(), item.key))


def _close(one, other):
    """Whether two words differ in at most CLOSE letters: one more, one less or another one each."""
    if abs(len(one) - len(other)) > CLOSE:
        return False
    row = list(range(len(other) + 1))
    for number, letter in enumerate(one, 1):
        before, row = row, [number]
        for place, against in enumerate(other, 1):
            row.append(min(before[place] + 1, row[-1] + 1, before[place - 1] + (letter != against)))
    return row[-1] <= CLOSE


def _homes(known):
    """({species key: its title}, {species key: [Creature]}): where every creature belongs. It goes by its name, never
    only because it takes another one's place or is built on it: a row is what a player would call one animal."""
    ark = {key: item for key, item in known.items() if item.mod == ARK}
    groups, named = {}, {}

    def root(item):
        """ARK's own creature that ``item`` is a variant of: "Alpha T-Rex" is built on "Rex" and says so."""
        for _ in range(20):
            above = ark.get(item.parent.casefold())
            if above is None or above is item or not (
                    item.tag and item.tag.casefold() == above.tag.casefold() or _says(item.name, _key(above.name))):
                break
            item = above
        return item

    for item in ark.values():
        groups.setdefault(_key(root(item).name), []).append(item)
    titles = {}
    for home, items in groups.items():               # the plain one that spawns by itself gives the name: "Dire Bear"
        plain = sorted((item for item in items if _key(item.name) == home), key=lambda item: not item.zones)
        titles[home] = plain[0].name if plain and plain[0].zones else _title(items, plain[0].name if plain else "")
    for home in list(groups):                        # never two rows of one name: "Alpha Abyssal T-Rex" is a Rex
        same = _key(titles[home])
        if same != home and same in groups:
            groups[same] += groups.pop(home)
            del titles[home]
    home_of = {item.key: home for home, items in groups.items() for item in items}
    for home in groups:                              # what a name can end with: a species' own name first
        named[home] = home
    for home, title in titles.items():
        named.setdefault(_key(title), home)
    short = {}                                       # "owl" is short for the one species that ends so, Snow Owl
    for home, title in titles.items():
        short.setdefault(_words(title)[-1:], set()).add(home)
    for key, item in ark.items():
        named.setdefault(_key(item.name), home_of[key])
    called = {home: {_words(item.name)[-1:] for item in items} for home, items in groups.items()}   # "Trike"
    variants = {}                                    # "golem", when just one species has variants that end so
    for home, lasts in called.items():
        for last in lasts:
            variants.setdefault(last, set()).add(home)

    def meant(name, home):
        """Whether ``name`` says the species it is related to, in full or as players shorten it: "Eternal Ankylo"."""
        last = _words(name)[-1:]
        return (_says(name, home) or _says(name, _key(titles[home])) or last in called[home]
                or bool(last) and len(last[0]) >= SHORT and home.startswith(last[0]))

    def by_name(name):
        ending = next((named[ending] for ending in _endings(name) if ending in named), None)
        if ending:
            return ending
        last = _words(name)[-1:]
        if not last:
            return None
        begins = {home for home in titles if home.startswith(last[0])} if len(last[0]) >= SHORT else ()
        for homes in (short.get(last), begins, {home for home in titles if home + "saur" == last[0]},
                      variants.get(last)):
            if homes:
                return next(iter(homes)) if len(homes) == 1 else None
        return None

    rest = {}
    for key, item in known.items():
        if item.mod == ARK:
            continue
        related = [home_of[cls.casefold()] for cls, _share in sorted(item.stands_in, key=lambda each: -each[1])
                   if cls.casefold() in ark]
        if item.parent.casefold() in home_of:
            related.append(home_of[item.parent.casefold()])
        home = next((each for each in related if meant(item.name, each)), None) or by_name(item.name)
        # Or another spelling of the very animal it replaces or is built on.
        home = home or next((each for each in related if len(_key(titles[each])) >= LONG and any(
            _close(ending, _key(titles[each])) for ending in _endings(item.name))), None)
        if home:
            groups[home].append(item)
        else:
            rest[key] = item, related[0] if related else ""
    names = {_key(item.name) for item, _related in rest.values()}
    home_in = {key: next(ending for ending in reversed(_endings(item.name)) if ending in names)
               for key, (item, _related) in rest.items()}   # "Alpha Styracosaurus" ends with a mod's Styracosaurus
    size = Counter(home_in.values())
    # The rest: one last word, and one tag, one creature replaced, or one last word in the class' name as well: Fire
    # Megaraptor and Ice Megaraptor, FireMicroraptor and IceMicroraptor of one mod.
    alike = {}
    for key, (item, related) in rest.items():
        last = _words(item.name)[-1:]
        if last and len(last[0]) >= LONG:
            alike.setdefault((last, item.mod, _words(readable(item.cls))[-1:]), []).append(key)
        if size[home_in[key]] == 1:
            for what in filter(None, (item.tag.casefold(), related and "/" + related)):
                alike.setdefault((_words(item.name)[-1:], what), []).append(key)
    for keys in alike.values():
        first = home_in[keys[0]]
        for key in keys[1:]:
            old = home_in[key]
            for each in home_in:
                if home_in[each] == old:
                    home_in[each] = first
    for key, (item, _related) in rest.items():
        groups.setdefault(home_in[key], []).append(item)
    for home, items in groups.items():
        if home not in titles:
            titles[home] = _title(items)
    return _one_animal(titles, groups)


def _one_animal(titles, groups):
    """The same, one animal a card: every Wyvern is a Wyvern, the Skeletal Rex is a Rex, an Indominus Rex is none."""
    apart, called = {}, {}
    for home, items in groups.items():
        for item in items:                           # one by one: a family may hold a few of another animal
            words = _words(item.name)
            title = next((title for key, title in OWN_ANIMAL.items() if _says(item.name, key)), None) or next(
                (_ANIMAL[ending] for ending in _endings(item.name) if ending in _ANIMAL), None)
            to = _key(title) if title else home
            apart.setdefault(to, []).append(item)
            called.setdefault(to, title or titles[home])
    if len(apart) > 1:
        ends = Counter(words[start:] for words in map(_words, called.values()) for start in (-1, -2) if len(words) > -start)
        moves = {}
        for home, title in called.items():
            words = _words(title)
            if title in ONE_ANIMAL or home in OWN_ANIMAL or len(words) < 2:
                continue
            rank = words[-1] in _NO_ANIMAL
            into = next((ending for ending in _endings(title)[1:] if ending in called), None)
            if rank and into is None:                       # "Graboid Queen"; "Ancient Loot Boss" and "Loot Boss"
                into = "".join(words[:-1]) if "".join(words[:-1]) in called else (
                    "".join(words[-2:]) if len(words[-2]) >= SHORT and ends[words[-2:]] > 1 else None)
                title = " ".join((_WORD.findall(title) or [title])[-2:])
            if not rank and into is None and len(words[-1]) >= SHORT:
                begins = [other for other in called if other != home and other.startswith(words[-1])]
                if len(begins) == 1:                        # "Skeletal Stego"
                    into = begins[0]
                elif ends[words[-1:]] > 1:                  # "Fizz Panda" and "Gold Panda": both are a Panda
                    into, title = words[-1], (_WORD.findall(title) or [title])[-1]
            if into is not None and into != home:
                moves[home] = into, title
        for home, (into, title) in moves.items():
            while into in moves:
                into = moves[into][0]
            apart.setdefault(into, []).extend(apart.pop(home))
            called.setdefault(into, title)
            called.pop(home)
    titles, same = {}, {}
    for home, title in called.items():               # never two cards of one name
        first = same.setdefault(_key(title), home)
        if first == home:
            titles[home] = _BRACKET.sub("", title) or title
        else:
            apart[first] = apart[first] + apart.pop(home)
    return titles, apart


def _title(items, plain=""):
    """What a family is called: the one of its names that nearly all the others say, or else the words that more of
    them share: "Reaper" for Reaper King, Queen and Prince. ``plain``: the name to take when it is as good."""
    bare = {_BRACKET.sub("", item.name).strip() or item.name for item in items}
    runs, ends, spelled = Counter(), Counter(), {}
    for item in items:
        words = _WORD.findall(_BRACKET.sub("", item.name)) or [item.name]
        mine = {}
        for start in range(len(words)):
            for end in range(start + 1, len(words) + 1):
                mine.setdefault(tuple(word.casefold() for word in words[start:end]), " ".join(words[start:end]))
        runs.update(mine.keys())
        ends.update(run for run in mine if run[-1] == words[-1].casefold())
        for run, words in mine.items():
            spelled.setdefault(run, words)
    said = {name: sum(_says(item.name, _key(name)) for item in items) for name in bare}
    name = min(said, key=lambda each: (-said[each], each != plain, len(each), each))
    run = min(runs, key=lambda each: (-runs[each], -len(each), -ends[each], each))
    return name if said[name] >= NEARLY_ALL * runs[run] and not _extra(name) else spelled[run]


def _switched(kind, rules):
    """The classes behind ``kind`` that a switch turns: what can live in the wild, and what is off already. Never one
    the world's own lines replace with another creature, nor a class whose name ARK's lines can't hold."""
    return [item for item in kind.classes
            if (item.lives == LIVES or not item.boss and item.lives not in (THERE, NEVER) or item.key in rules.off)
            and item.key not in rules.replaced and fits(OFF, item.cls)]


def state(kinds, rules):
    """What one switch for all these ``kinds`` shows: ON, SOME, STOPPED, or NONE when there is nothing to switch."""
    seen = set()
    for kind in kinds:
        classes = _switched(kind, rules)
        if classes:
            off = [item.key in rules.off for item in classes]
            here = [item.key in rules.off for item in classes if item.lives == LIVES]
            # It is off as well when all that is left on doesn't live here.
            seen.add(ON if not any(off) else STOPPED if all(off) or here and all(here) else SOME)
    return NONE if not seen else seen.pop() if len(seen) == 1 else SOME


def switch(kinds, rules, on):
    """creature_rules changes that turn ``kinds`` on or off; only what really changes."""
    return {(OFF, item.cls): not on for kind in kinds for item in _switched(kind, rules)
            if (item.key in rules.off) == on}


def _living(kind, key, chosen):
    """The classes a choice about the living ones is for, with those that have one already (``chosen``)."""
    return [item for item in kind.classes if fits(key, item.cls) and (
        item.lives in (LIVES, THERE) or not kind.boss and item.lives != NEVER or item.key in chosen)]


def damage(kind, rules):
    """How much damage ``kind`` deals, 1 as ARK has it."""
    return next((rules.deals[item.key] for item in kind.classes if rules.deals.get(item.key, 1) != 1), 1.0)


def set_damage(kind, rules, value):
    return {(DEALS, item.cls): value for item in _living(kind, DEALS, rules.deals)}


def tamed(kind, rules):
    """Whether somebody can tame ``kind`` in this world."""
    classes = _living(kind, UNTAMEABLE, rules.untameable) or kind.classes
    return any(item.key not in rules.untameable for item in classes)


def set_tamed(kind, rules, on):
    return {(UNTAMEABLE, item.cls): not on for item in _living(kind, UNTAMEABLE, rules.untameable)
            if (item.key in rules.untameable) == on}


def common(kind, rules):
    """The weight ``kind`` has in this world, 1 as ARK has it."""
    return next((rules.common[tag.casefold()] for tag in kind.tags if rules.common.get(tag.casefold(), 1) != 1), 1.0)


def set_common(kind, value):
    return {(COMMON, tag): value for tag in kind.tags}


def shares_tag(kind, everything):
    """The other kinds that live here and get rarer or more common together with ``kind``."""
    tags = {tag.casefold() for tag in kind.tags}
    return [other for item in everything for other in item.kinds if other.key != kind.key and other.here
            and any(tag.casefold() in tags for tag in other.tags)]


def comes_with(kind, everything):
    """The kinds whose places ``kind`` takes here, when no spawn list names it itself."""
    names = {name.casefold() for one in kind.classes
             for name in (*one.turns_from, *(name for name, _share in one.stands_in))}
    return [] if kind.tags else [other for item in everything for other in item.kinds
                                 if other.key != kind.key and other.tags and other.about(names)]


def on_its_own(kind, item, rules):
    """The other kinds of the Species ``item`` that may still appear while ``kind`` is off, though a player could take
    them for it: ARK's own ones with its name in theirs, such as the Alpha Fire Wyvern of a Fire Wyvern."""
    key = _key(kind.name)
    return [other for other in item.kinds if other.key != kind.key and other.mod == kind.mod and other.here
            and _says(other.name, key) and state((other,), rules) in (ON, SOME)]


def choices(*rules, tagged=None):
    """The classes that these Rules say something about, as one set. ``tagged``: {casefolded name tag: the classes
    whose number it sets}."""
    tags = {tag for each in rules for tag in each.common}
    return frozenset().union(*(place for each in rules for place in (
        each.off, each.replaced, each.deals, each.takes, each.untameable)),
        *(keys for tag, keys in (tagged or {}).items() if tag in tags))


def shown(item, everything, chosen=frozenset()):
    """The kinds of a Species to show: what can live here, lives here, or has a choice in this world (``chosen``, see
    ``choices``); with ``everything`` also what may live on other maps. In the species' own order."""
    return [kind for kind in item.kinds
            if kind.here or everything and kind.elsewhere or chosen and kind.about(chosen)]


def matches(item, kinds, words, mod):
    """Whether a list that shows these ``kinds`` of a Species shows it for the ``words`` typed in the search (each in
    the title or a kind's name) and the source ``mod`` ("" ARK, a Workshop id, None for all)."""
    if not kinds or mod is not None and all(kind.mod != mod for kind in kinds):
        return False
    if not words:
        return True
    names = " ".join((item.title, *(kind.name for kind in kinds))).casefold()
    return all(word in names for word in words.casefold().split())


def summary(kinds, rules):
    """The word after a card's name: what this world has chosen for the ``kinds`` it shows, or else how many they are."""
    parts, number = [], len(kinds)
    off = sum(state((kind,), rules) == STOPPED for kind in kinds) if rules.off else 0
    if off:
        parts.append(f"{off} of {number} off" if off < number else "Off")
    if rules.replaced and any(kind.about(rules.replaced) for kind in kinds):
        parts.append("Replaced")
    weights = {common(kind, rules) for kind in kinds if kind.tags} if rules.common else set()
    if any(weight != 1 for weight in weights):
        parts.append(how_common(next(weight for weight in weights if weight != 1)) if len(weights) == 1
                     else "Mixed")
    if parts:
        return " · ".join(parts)
    return "" if number == 1 else f"{number} kinds"


def how_common(weight):
    return "Rarer" if weight < 1 else "More common" if weight > 1 else "As ARK has it"
