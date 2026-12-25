"""Creatures as picture cards (0.5.6), painted, not built: a world with 21 mods has hundreds of
species and 3,400 kinds, and a card costs nothing until it is on the screen. It is painted once, into a picture of its
own; scrolling only moves these, and the next lines' are made before they come in.

A card is a picture, a switch in its corner, and the name with a quiet word after it. A species with kinds of ARK's own and
from mods has a small switch for each side at its foot as well. A press anywhere else opens it."""

import re
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from math import floor
from time import perf_counter

import shiboken6
from PySide6.QtCore import QByteArray, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRegion
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..components import ASSETS
from ..creatures import NONE, ON, SOME, STOPPED, name_words
from ..frame_clock import clock, when_idle
from ..painting import ends_painters
from ..theme import DISABLED_OPACITY, Tween, color, font, mix

GAP, LEAST = 14, 186          # between two cards; how narrow one may get
BAND = 0.56                   # the picture's height to its width
WORDS, FOOT = 44, 34          # px under the picture: the name's line; the sides' switches or where it is from
INSET, RADIUS = 13, 14
HEADING, GROUP_GAP = 44, 10   # a group's heading; the room after a group's cards
FACES = 90                    # how many painted cards are kept: about four windows full
TURN_S = 0.005                # how long one paint makes new ones; the rest are bare for a frame or two
OWN, MODS, WHOLE = 0, 1, 2    # a switch: ARK's own kinds, the ones from mods, all of them
OWN_WORDS = "ARK"
SIDES = (OWN_WORDS, "Mods")
UNKNOWN_HEAD = "creature-unknown"   # a footprint: nothing says what the creature looks like

# Which drawing a creature gets, by a word of its name (or one that starts with it, from four letters on) or by its whole
# name's end. Every animal has its own (25 Dec: "a Triceratops for the Ankylosaurus, two spiders"): only a true
# synonym or a near relative of no drawing of its own shares one. They are made by plan/0.5.6/creatures/drawings.
HEADS = {
    "emblem-rex": "rex tyranno tarbosaur",
    "creature-giga": "giganotosaur",
    "creature-carno": "carno carnotaur ceratosaur",
    "creature-allo": "allo allosaur",
    "creature-spino": "spino spinosaur ichthyovenator suchomimus",
    "creature-yutyrannus": "yutyrannus",
    "creature-acro": "acro acrocantho concavenator",
    "creature-carcharo": "carcha carcharo carcharodontosaur",
    "creature-baryonyx": "bary baryonyx",
    "creature-dimetrodon": "dimetro dimetrodon edaphosaur",
    "creature-megalosaur": "megalo megalosaur",
    "creature-therizino": "therizino therizinosaur deinocheirus",
    "emblem-raptor": "raptor utahraptor indoraptor",
    "creature-deinonychus": "deinony deinonychus",
    "creature-megaraptor": "megaraptor",
    "creature-velociraptor": "velociraptor",
    "creature-troodon": "troodon",
    "creature-compy": "compy compsognathus",
    "creature-dilophosaur": "dilo dilophosaur",
    "creature-microraptor": "microraptor",
    "creature-oviraptor": "oviraptor",
    "creature-gallimimus": "galli gallimimus ornithomimus",
    "creature-sarco": "sarco sarcosuchus croc crocodile alligator deinosuchus",
    "creature-kapro": "kapro kaprosuchus",
    "creature-megalania": "megalania lizard komodo dino",
    "creature-purlovia": "purlovia",
    "creature-thornydragon": "thorny thornydragon",
    "creature-velonasaur": "velonasaur",
    "emblem-bronto": "bronto brontosaur sauropod",
    "creature-diplodocus": "diplodocus diplo",
    "creature-brachio": "brachio brachiosaur",
    "creature-titanosaur": "titanosaur argentinosaur",
    "creature-amarga": "amarga amargasaur",
    "emblem-para": "para parasaur corytho corythosaur maiasaur lambeosaur",
    "creature-iguanodon": "iguanodon",
    "creature-pachy": "pachy pachycephalo pachycephalosaur",
    "creature-stygimoloch": "stygimoloch stygi",
    "creature-lystro": "lystro lystrosaur",
    "creature-moschops": "moschops",
    "creature-ankylo": "ankylo ankylosaur nodosaur",
    "creature-trike": "trike triceratop triceratops torosaur",
    "creature-stego": "stego stegosaur",
    "creature-kentro": "kentro kentrosaur",
    "creature-styraco": "styraco styracosaur",
    "creature-pachyrhino": "pachyrhino pachyrhinosaur nasutocera",
    "creature-doed": "doed doedicurus glyptodon armadillo",
    "creature-chalico": "chalico chalicotherium",
    "creature-paracer": "paracer paraceratherium",
    "creature-mammoth": "mammoth",
    "creature-elephant": "elephant mastodon",
    "creature-rhino": "rhino elasmotherium",
    "creature-megaloceros": "megaloceros stag deer elk moose reindeer rudolph",
    "creature-equus": "equus horse zebra",
    "creature-unicorn": "unicorn grifficorn maewicorn",
    "creature-pegasus": "pegasus",
    "creature-beaver": "beaver castoroides",
    "creature-ovis": "ovis sheep ram goat",
    "creature-phiomia": "phiomia pig boar",
    "creature-procoptodon": "procoptodon kangaroo",
    "creature-giraffe": "giraffe",
    "creature-hippo": "hippo hippopotamus",
    "creature-camel": "camel",
    "creature-morellatops": "morellatops",
    "creature-daeodon": "daeodon",
    "creature-direbear": "bear direbear steinbjorn steinbjörn grizzly ursa malin",
    "creature-panda": "panda",
    "creature-megatherium": "megatherium sloth",
    "creature-gigantopithecus": "gigantopithecus bigfoot",
    "creature-gorilla": "gorilla",
    "creature-megapithecus": "megapithecus",
    "creature-mesopithecus": "mesopithecus monkey ottan",
    "creature-dinopithecus": "dinopithecus baboon",
    "creature-sabertooth": "saber sabertooth smilodon",
    "creature-lion": "lion",
    "creature-tiger": "tiger",
    "creature-thylacoleo": "thylacoleo thyla leopard panther jaguar",
    "creature-hyaenodon": "hyaenodon hyena",
    "creature-andrewsarchus": "andrewsarchus",
    "creature-shadowmane": "shadowmane",
    "creature-fenrir": "fenrir fenrisúlfr fenrisulfr hati sköll",
    "creature-wolf": "wolf direwolf fox hound",
    "creature-managarmr": "managarmr",
    "creature-otter": "otter",
    "creature-jerboa": "jerboa",
    "creature-bunny": "bunny rabbit hare",
    "creature-rollrat": "rollrat rat",
    "creature-ferox": "ferox",
    "creature-bulbdog": "bulbdog glowbug puppy",
    "creature-glowtail": "glowtail",
    "creature-shinehorn": "shinehorn",
    "creature-featherlight": "featherlight lanternbird",
    "creature-griffin": "griffin gryphon",
    "creature-phoenix": "phoenix",
    "creature-owl": "owl",
    "creature-terrorbird": "terrorbird",
    "creature-parrot": "parrot parakeet",
    "creature-kairuku": "kairuku penguin",
    "creature-hesperornis": "hesperornis duck",
    "creature-pelagornis": "pelagornis pela",
    "creature-gull": "gull ichthyornis",
    "creature-archaeopteryx": "archaeopteryx archa",
    "creature-bird": "argentavis argent bird eagle falcon hawk adminbird",
    "creature-vulture": "vulture",
    "creature-raven": "raven crow",
    "creature-turkey": "turkey",
    "creature-fjordhawk": "fjordhawk",
    "creature-mosa": "mosa mosasaur",
    "creature-plesio": "plesio plesiosaur",
    "creature-dolphin": "dolphin ichthyosaur ichthy",
    "creature-whale": "whale leviathan spacewhale narwhal",
    "creature-astro": "astrodelphis astrocetus",
    "creature-dunkle": "dunkle dunkleosteus",
    "creature-leeds": "leedsichthys leeds",
    "emblem-mega": "megalodon shark hammerhead mega",
    "creature-salmon": "salmon fish",
    "creature-piranha": "piranha",
    "creature-coel": "coel coelacanth",
    "creature-angler": "angler anglerfish",
    "creature-manta": "manta ray",
    "creature-eel": "eel electrophorus moeder eelboss",
    "creature-tuso": "tuso tusoteuthis squid kraken",
    "creature-ammonite": "ammonite hildoceras",
    "creature-jelly": "cnidaria jellyfish",
    "creature-liopleurodon": "liopleurodon lioplerodon lioplero",
    "creature-basilo": "basilo basilosaur",
    "creature-seaturtle": "megachelon archelon seaturtle tortuga",
    "creature-turtle": "turtle carbonemys carbo tortoise",
    "creature-trilobite": "trilobite",
    "creature-crab": "crab karkinos karkin",
    "creature-frog": "frog froggy beelzebufo toad",
    "creature-diplocaulus": "diplocaulus",
    "creature-leech": "leech lamprey",
    "creature-euryp": "euryp eurypterid",
    "creature-scorpion": "scorpion pulmonoscorpius pulminoscorpius",
    "creature-centipede": "arthropluera arthro centipede",
    "creature-ant": "ant titanomyrma",
    "creature-beetle": "beetle dungbeetle scarab",
    "creature-mantis": "mantis",
    "creature-moth": "moth lymantria butterfly",
    "creature-bee": "bee beyla",
    "creature-dragonfly": "dragonfly meganeura",
    "creature-snail": "achatina snail",
    "creature-bloodstalker": "bloodstalker",
    "creature-spider": "araneo spider tarantula spiderling",
    "creature-broodmother": "broodmother lysrix",
    "creature-snake": "boa titanoboa snake serpent crotaloides dragonsnake",
    "creature-deathworm": "deathworm iceworm graboid worm",
    "creature-rhynio": "rhyniognatha rhynio",
    "creature-ptera": "ptera pteranodon ptero flyer",
    "creature-quetzal": "quetz quetzal hatzegopteryx",
    "creature-tapejara": "tapejara",
    "creature-dimorphodon": "dimorph dimorphodon",
    "creature-tropeo": "tropeo tropeognathus",
    "creature-onyc": "onyc bat",
    "creature-desmodus": "desmodus",
    "creature-pego": "pego pegomastax",
    "creature-wyvern": "wyvern drake wyrm",
    "creature-rockdrake": "rockdrake",
    "creature-basilisk": "basilisk",
    "creature-magmasaur": "magmasaur cherufe",
    "creature-reaper": "reaper",
    "creature-nameless": "nameless xenomorph",
    "creature-golem": "golem elemental colossus",
    "creature-ravager": "ravager",
    "creature-seeker": "seeker",
    "creature-gacha": "gacha",
    "creature-gasbags": "gasbags",
    "creature-manticore": "manticore",
    "creature-dragon": "dragon",
    "creature-dragolf": "dragolf",
    "creature-voidwyrm": "voidwyrm",
    "creature-dodo": "dodo",
    "creature-dodorex": "dodorex",
    "creature-dodowyvern": "dodowyvern",
    "creature-dodoreaper": "dodoreaper",
    "creature-indominus": "indominus indominusrex indom",
    "creature-indomshark": "indominusshark indomshark",
    "creature-titan": "titan",
    "creature-jugbug": "jugbug",
    "creature-sinomacrops": "sinomacrops",
    "creature-maewing": "maewing",
    "creature-noglin": "noglin",
    "creature-enforcer": "enforcer",
    "creature-scout": "scout drone defenseunit",
    "creature-mek": "mek exomek",
    "creature-stryder": "stryder",
    "creature-rockwell": "rockwell rockwelltentacle tentacle macrophage",
    "creature-chest": "lootboss",
    "creature-yeti": "yeti",
    "creature-skiff": "skiff hoverskiff",
    "creature-hoversail": "hoversail",
    "creature-boat": "raft canoe motorboat motorraft",
    "creature-buggy": "buggy tekatv",
    "creature-swarm": "swarm insectswarm insectswarmchar",
}
_BY_WORD = {word: head for head, words in HEADS.items() for word in words.split()}


@lru_cache(maxsize=8192)
def head_for(*names, classes=()):
    """The drawing for the first of ``names`` that says what it is, else for what ``classes`` (a tuple) are called."""
    for name in names:
        words = name_words(name)
        for start in range(len(words) - 1):        # "Rock Drake", "Terror Bird", "Indominus Shark"
            for end in range(start + 2, len(words) + 1):
                if "".join(words[start:end]) in _BY_WORD:
                    return _BY_WORD["".join(words[start:end])]
        for word in reversed(words):               # "Alpha Fire Wyvern": its last word says what it is
            if word in _BY_WORD:
                return _BY_WORD[word]
            for end in range(len(word) - 1, 3, -1) if word != "mother" else ():   # no Moth
                if word[:end] in _BY_WORD:
                    return _BY_WORD[word[:end]]
    return class_head(classes)


NO_CLASS_WORDS = {"bird", "mega", "dino", "minion", "boss"}   # in a class's name they don't say which animal it is
NO_ENDS = {"horse", "puppy"}   # a seahorse is no horse, and a mudpuppy no Bulbdog


def class_head(classes):
    """What the makers of a mod called its file: "Mongo" is Mongo_Argent_Character_BP_C, an Argentavis. A part of it is
    that animal's name, ends with it (MongaPhoenix) or begins with it (WyvernGuardian, six letters or more)."""
    for key in classes:
        for part in key.casefold().split("_"):
            for start in range(max(1, len(part) - 4)):       # the end of a longer word: five letters or more
                word = part[start:]
                if word in _BY_WORD and word not in NO_CLASS_WORDS and not (start and word in NO_ENDS):
                    return _BY_WORD[word]
            for end in range(len(part) - 1, 5, -1):
                if part[:end] in _BY_WORD:
                    return _BY_WORD[part[:end]]
    return UNKNOWN_HEAD


# On an animal's own page its kinds have the colour their name speaks of: a Skeletal Rex is bone, an Ice Wyvern ice.
# (hue in degrees, how strong 0 to 1); the first word that fits, from the left.
TINTS = {(38, 0.28): "skeletal bone skeleton", (205, 0.62): "ice frost snow frozen", (22, 0.95): "fire lava magma ember "
         "infernal volcano", (108, 0.62): "poison toxic acid forest", (48, 0.85): "lightning electric elec storm",
         (190, 0.4): "celestial spirit light", (278, 0.55): "chaos necrotic dark shadow omega", (310, 0.5): "corrupted "
         "corrupt", (215, 0.18): "tek robot bionic malfunctioned mek", (150, 0.25): "zombie resurrected undead ghost "
         "spectral", (44, 0.75): "gold golden", (232, 0.6): "abyssal rift tropical"}
_TINT_OF = {word: tint for tint, words in TINTS.items() for word in words.split()}


def tint_for(name):
    return next((_TINT_OF[word] for word in name_words(name) if word in _TINT_OF), None)


def _dyed(tint):
    """A colour of a drawing (its reds) in ``tint``; the light and the dark of each stays."""
    def to(found):
        old = QColor(found.group().decode())
        if old.hslSaturationF() < 0.35 or old.lightnessF() > 0.8:
            return found.group()                      # bone, teeth and eyes
        light = min(0.93, old.lightnessF() * (1.25 if tint[1] < 0.5 else 1.0) + (0.1 if tint[1] < 0.3 else 0.03))
        return QColor.fromHslF(tint[0] / 360, tint[1], light).name().encode()
    return to


@lru_cache(maxsize=64)
def _drawing(head, tint=None):
    path = ASSETS / "emblems" / f"{head}.svg"
    if tint is None:
        return QSvgRenderer(str(path))
    return QSvgRenderer(QByteArray(re.sub(rb"#[0-9A-Fa-f]{6}", _dyed(tint), path.read_bytes())))


@lru_cache(maxsize=64)
@ends_painters
def head_picture(head, width, height, ratio, tint=None):
    """The drawing ``head`` on its dark ground, ``width`` x ``height`` px, its corners square."""
    made = QPixmap(QSize(round(width * ratio), round(height * ratio)))
    made.setDevicePixelRatio(ratio)
    painter = QPainter(made)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    ground = QLinearGradient(0, 0, width, height)
    ground.setColorAt(0, QColor("#35161B") if tint is None else QColor.fromHslF(tint[0] / 360, tint[1] * 0.5, 0.15))
    ground.setColorAt(1, QColor("#161012"))
    painter.fillRect(QRect(0, 0, width, height), ground)
    side = height * 0.96
    _drawing(head, tint).render(painter, QRectF((width - side) / 2, height * 0.1, side, side))
    painter.end()
    return made


def whole_state(states):
    """One state for a row's switches together."""
    there = {state for state in states if state != NONE}
    return NONE if not there else there.pop() if len(there) == 1 else SOME


@dataclass(frozen=True)
class Row:
    key: str
    title: str
    detail: str = ""         # the quiet word after its name
    number: str = ""         # how many lived at the last save
    states: tuple = ()       # one of creatures.ON, SOME, STOPPED, NONE per switch: ARK's own, mods
    opens: bool = True       # a press on it opens something
    marked: bool = False     # it differs from what is saved
    head: str = ""           # a card's drawing (creature_cards)
    source: str = ""         # where it is from, at a card's foot
    group: str = ""          # the heading it stands under; rows of one group follow each other
    tint: tuple | None = None   # the colour its kind has (TINTS)
    ending: str = ""         # what a long name can go without: "Elemental Corrupted Lightning (Rex)" on the Rex's page


def side_of(state):
    return {ON: 1.0, SOME: 0.5}.get(state, 0.0)


class CreatureCards(QWidget):
    """As tall as its cards, inside whatever area scrolls it. A press on a switch is ``switched(row key, switch)``;
    the owner answers by giving the row its new state (``set_row``), and the knob glides there. A press anywhere else
    is ``opened(row key)``. ``foot``: room for the two sides' switches, or where a creature is from."""

    switched = Signal(str, int)
    opened = Signal(str)
    group_switched = Signal(str)     # the switch at a heading: all of that group

    def __init__(self, foot=True):
        super().__init__()
        self.foot = FOOT if foot else 0
        self.rows, self.places = (), {}
        self.groups = ()             # (heading, its first place, the place after its last)
        self.hot, self.hot_switch, self.pressed = None, None, None
        self.hot_group = self.pressed_group = None   # the heading whose switch the pointer is on, was pressed on
        self.warm = {}               # row key -> Tween of its hover
        self.knobs = {}              # (row key, switch) -> Tween, only while one moves
        self.faces = OrderedDict()   # (row, its size, ratio, enabled) -> the painted card, the last used at the end
        self.bare = QRegion()        # the cards the last paint had no time for
        self.seen_top = 0            # where the screen began when a card was last made ahead
        self.ahead = QTimer(self, singleShot=True, interval=0)
        self.ahead.timeout.connect(self._look_ahead)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(0)

    # Rows ----------------------------------------------------------------------------------------
    def set_rows(self, rows):
        """All of them anew (a search, another order): nothing glides."""
        self.rows = tuple(rows)
        self.places = {row.key: place for place, row in enumerate(self.rows)}
        for tween in (*self.knobs.values(), *self.warm.values()):
            tween.stop()
            tween.deleteLater()
        self.knobs, self.warm = {}, {}
        starts = [place for place, row in enumerate(self.rows) if not place or row.group != self.rows[place - 1].group]
        self.groups = tuple((self.rows[start].group, start, end)
                            for start, end in zip(starts, (*starts[1:], len(self.rows))))
        self.hot = self.hot_switch = self.pressed = self.hot_group = self.pressed_group = None
        self.setFixedHeight(self.full_height())
        self.setAccessibleName(f"{len(self.rows)} creatures")
        self.update()

    def set_row(self, row):
        """One of them changed: a switch that turned glides to its new side."""
        place = self.places.get(row.key)
        if place is None or self.rows[place] == row:
            return
        old = self.rows[place]
        self.rows = (*self.rows[:place], row, *self.rows[place + 1:])
        seen = self.isVisible() and self.visibleRegion().boundingRect().intersects(self.row_rect(place))
        for index, (before, after) in enumerate(zip(old.states, row.states) if seen else ()):
            if before != after:
                self._glide(row.key, index, side_of(before), side_of(after))
        before, after = whole_state(old.states), whole_state(row.states)
        if seen and before != after and WHOLE in self.switches_of(row):
            self._glide(row.key, WHOLE, side_of(before), side_of(after))
        self.update(self.row_rect(place))
        if row.group:
            self.update()                             # its heading's switch says it too

    def _glide(self, key, index, start, end):
        tween = self.knobs.get((key, index))
        if tween is None:
            tween = self.knobs[key, index] = Tween(self, start, "switch")
            tween.changed.connect(lambda _value: self._refresh(key))
            tween.finished.connect(lambda: self._settled(self.knobs, (key, index)))
        tween.to(end, animate=self.isVisible())

    def _settled(self, tweens, key):
        tween = tweens.pop(key, None)
        if tween is not None:
            tween.deleteLater()

    def _refresh(self, key):
        place = self.places.get(key)
        if place is not None:
            self.update(self.row_rect(place))

    # Places --------------------------------------------------------------------------------------
    @property
    def columns(self):
        return max(1, (self.width() + GAP) // (LEAST + GAP))

    def card_size(self):
        width = (self.width() - (self.columns - 1) * GAP) // self.columns
        return QSize(width, round(width * BAND) + WORDS + self.foot)

    def tops(self):
        """Where each group begins: the y of its heading."""
        step, columns, y, found = self.card_size().height() + GAP, self.columns, 0, []
        for name, start, end in self.groups:
            found.append(y)
            y += (HEADING if name else 0) + -(-(end - start) // columns) * step + (GROUP_GAP if name else 0)
        return found, y

    def full_height(self):
        if not self.rows:
            return 0
        return self.tops()[1] - GAP - (GROUP_GAP if self.groups[-1][0] else 0)

    def row_rect(self, place):
        number = bisect_right([start for _name, start, _end in self.groups], place) - 1
        name, start, _end = self.groups[number]
        return self._rect_in(self.tops()[0][number] + (HEADING if name else 0), place - start)

    def _rect_in(self, top, place):
        size, (line, column) = self.card_size(), divmod(place, self.columns)
        return QRect(QPoint(column * (size.width() + GAP), top + line * (size.height() + GAP)), size)

    def heading_rect(self, number):
        return QRect(0, self.tops()[0][number], self.width(), HEADING)

    def places_in(self, area):
        """The cards that touch ``area``."""
        step, columns, found = self.card_size().height() + GAP, self.columns, []
        for (name, start, end), top in zip(self.groups, self.tops()[0]):
            top += HEADING if name else 0
            first = start + max(0, (area.top() - top) // step) * columns
            last = min(end, start + ((area.bottom() - top) // step + 1) * columns)
            found += [place for place in range(first, last) if self._rect_in(top, place - start).intersects(area)]
        return found

    def group_at(self, position):
        """The heading whose switch is at ``position``."""
        return next((number for number, (name, start, end) in enumerate(self.groups) if name
                     and self.group_state(number) != NONE and self.group_switch(number).contains(position)), None)

    def group_state(self, number):
        _name, start, end = self.groups[number]
        return whole_state([state for row in self.rows[start:end] for state in row.states])

    def group_switch(self, number):
        rect = self.heading_rect(number)
        return QRect(rect.right() - 66, rect.top(), 67, HEADING)

    def switches_of(self, row):
        """The switches a card has, the corner's first."""
        there = [index for index, state in enumerate(row.states) if state != NONE]
        return (WHOLE, *there) if len(there) == 2 else tuple(there)

    def switch_rect(self, place, index):
        """Where a switch can be pressed. The one of a card with only one is in the corner."""
        rect = self.row_rect(place)
        if index == WHOLE or WHOLE not in self.switches_of(self.rows[place]):
            return QRect(rect.right() - 66, rect.top(), 67, 48)
        half = (rect.width() - 2 * INSET + 8) // 2
        return QRect(rect.left() + INSET - 4 + index * half, rect.bottom() - FOOT - 2, half, FOOT)

    def at(self, position):
        for place in self.places_in(QRect(position, QSize(1, 1))):
            for index in self.switches_of(self.rows[place]):
                if self.switch_rect(place, index).contains(position):
                    return place, index
            return place, None
        return None, None

    # The mouse -----------------------------------------------------------------------------------
    def _point(self, position):
        group = self.group_at(position) if position is not None and self.isEnabled() else None
        if group != self.hot_group:
            self.hot_group = group
            self.update()
        place, switch = self.at(position) if position is not None else (None, None)
        row = self.rows[place] if place is not None else None
        live = row is not None and self.isEnabled() and (switch is not None or row.opens)
        key = row.key if live else None
        if key != self.hot:
            for name, level in ((self.hot, 0.0), (key, 1.0)):
                if name is not None:
                    self._warm(name, level)
            self.hot = key
        if switch != self.hot_switch:
            self.hot_switch = switch
            self._refresh(key)
        shape = Qt.CursorShape.PointingHandCursor if live or group is not None else Qt.CursorShape.ArrowCursor
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    def _warm(self, key, level):
        tween = self.warm.get(key)
        if tween is None:
            if level == 0.0:
                return
            tween = self.warm[key] = Tween(self, 0.0, "press")
            tween.changed.connect(lambda _value: self._refresh(key))
            tween.finished.connect(lambda: tween.value == 0.0 and self._settled(self.warm, key))
        tween.to(level)

    def mouseMoveEvent(self, event):   # noqa: N802
        self._point(event.position().toPoint())

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width() and self.height() != self.full_height():
            self.setFixedHeight(self.full_height())   # fewer beside each other, more lines

    def leaveEvent(self, event):   # noqa: N802
        super().leaveEvent(event)
        self._point(None)

    def mousePressEvent(self, event):   # noqa: N802
        self.pressed_group = self.group_at(event.position().toPoint()) if event.button() == Qt.MouseButton.LeftButton \
            else None
        self.pressed = self.at(event.position().toPoint()) if event.button() == Qt.MouseButton.LeftButton else None

    def mouseReleaseEvent(self, event):   # noqa: N802
        pressed, self.pressed = self.pressed, None
        group, self.pressed_group = self.pressed_group, None
        if group is not None:
            if group == self.group_at(event.position().toPoint()):
                self.group_switched.emit(self.groups[group][0])
            return
        if pressed is None or pressed[0] is None or pressed != self.at(event.position().toPoint()):
            return
        row, switch = self.rows[pressed[0]], pressed[1]
        if switch is not None:
            self.switched.emit(row.key, switch)
        elif row.opens:
            self.opened.emit(row.key)

    def picture(self, row, width, height):
        return head_picture(row.head or UNKNOWN_HEAD, width, height, self.devicePixelRatioF(), row.tint)

    # Painting ------------------------------------------------------------------------------------
    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        until, bare = perf_counter() + TURN_S, QRegion()
        for place in self.places_in(event.rect()):
            row, corner = self.rows[place], self.row_rect(place).topLeft()
            painter.save()
            painter.translate(self._to_whole_pixels(painter, corner))
            if self._moves(row.key):
                self._paint_row(painter, place, row)
            elif perf_counter() < until or self._face_key(place) in self.faces:
                painter.drawPixmap(corner, self.face(place))
            else:
                self._paint_ground(painter, self.row_rect(place), 0.0)
                bare += self.row_rect(place)
            painter.restore()
        for number, (name, start, end) in enumerate(self.groups):
            if name and self.heading_rect(number).intersects(event.rect()):
                self._paint_heading(painter, number, name, end - start)
        painter.end()
        self.bare = bare
        self.ahead.start()

    def _moves(self, key):
        """Whether a card is under the pointer, or one of its switches glides."""
        return key == self.hot or key in self.warm or any(key == moving for moving, _index in self.knobs)

    def _to_whole_pixels(self, painter, corner):
        """How far a card moves so that it begins on a pixel of the screen, at 125 and 150 % too: its picture stays
        sharp there, and the card looks the same painted afresh (under the pointer)."""
        at, ratio = painter.deviceTransform().map(QPointF(corner)), self.devicePixelRatioF()
        return QPointF(floor(at.x() + 0.5) - at.x(), floor(at.y() + 0.5) - at.y()) / ratio

    def _face_key(self, place):
        return self.rows[place], self.card_size(), self.devicePixelRatioF(), self.isEnabled()

    @ends_painters
    def face(self, place):
        """The card at ``place`` as it rests, painted once."""
        key = row, size, ratio, _enabled = self._face_key(place)
        made = self.faces.get(key)
        if made is None:
            made = QPixmap(QSize(-int(-size.width() * ratio // 1), -int(-size.height() * ratio // 1)))
            made.setDevicePixelRatio(ratio)
            made.fill(Qt.GlobalColor.transparent)
            painter = QPainter(made)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(-self.row_rect(place).topLeft())
            self._paint_row(painter, place, row)
            painter.end()
            self.faces[key] = made
            if len(self.faces) > FACES:
                self.faces.popitem(last=False)
        else:
            self.faces.move_to_end(key)
        return made

    def _look_ahead(self):
        """Paint one card of the line above the screen or the two below it, and look again: one a turn, so that
        scrolling never waits for a line of new ones. While something else moves (the sheet opens), it waits."""
        if not self.bare.isEmpty():
            bare, self.bare = self.bare, QRegion()
            self.update(bare)
            return
        seen, step = self.visibleRegion().boundingRect(), self.card_size().height() + GAP
        if seen.isEmpty():
            return
        scrolled, self.seen_top = seen.top() != self.seen_top, seen.top()
        if clock().running and not scrolled:
            when_idle(("creature cards", id(self)), lambda: shiboken6.isValid(self) and self.ahead.start())
            return
        for place in self.places_in(seen.adjusted(0, -step, 0, 2 * step)):
            if self._face_key(place) not in self.faces:
                self.face(place)
                self.ahead.start()
                return

    def _paint_heading(self, painter, number, name, count):
        rect, state = self.heading_rect(number), self.group_state(number)
        used = self._words(painter, name, "rowTitle", "text", QRectF(rect.left(), rect.top(), rect.width() - 150, HEADING))
        self._words(painter, str(count), "small", "muted", QRectF(rect.left() + used + 10, rect.top() + 1, 60, HEADING))
        if state != NONE:
            if not self.isEnabled():
                painter.setOpacity(DISABLED_OPACITY)
            self.draw_track(painter, QPointF(rect.right() - 34, rect.top() + HEADING / 2), side_of(state),
                            1.0 if self.hot_group == number else 0.0)
            painter.setOpacity(1.0)

    @staticmethod
    def _paint_ground(painter, rect, warm):
        """A card with nothing on it."""
        shape = QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mix("#151314", "#1D1A1C", warm))
        painter.drawRoundedRect(shape, RADIUS, RADIUS)
        return shape

    def _paint_row(self, painter, place, row):
        rect, warm = self.row_rect(place), self.warm[row.key].value if row.key in self.warm else 0.0
        shape = self._paint_ground(painter, rect, warm)
        band = round(rect.width() * BAND)
        off = whole_state(row.states) == STOPPED
        # The picture, round at the top only
        painter.save()
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(rect.left() + 1, rect.top() + 1, rect.width() - 2, band + RADIUS), RADIUS - 1,
                               RADIUS - 1)
        painter.setClipPath(outline)
        painter.setClipRect(QRect(rect.left(), rect.top(), rect.width(), band), Qt.ClipOperation.IntersectClip)
        painter.drawPixmap(rect.topLeft(), self.picture(row, rect.width(), band))
        if off:
            painter.fillRect(QRect(rect.topLeft(), QSize(rect.width(), band)), QColor(12, 10, 11, 175))
        painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(mix("rgba(255,255,255,0.08)", "rgba(255,255,255,0.22)", warm), 1))
        painter.drawRoundedRect(shape, RADIUS, RADIUS)
        if row.number not in ("", "0", "–"):
            self._paint_number(painter, rect, f"{row.number} wild")
        left, room, top = rect.left() + INSET, rect.width() - 2 * INSET, rect.top() + band
        if row.marked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color("accent"))
            painter.drawEllipse(QPointF(left + 3, top + 23), 3, 3)
        dot = 12 if row.marked else 0
        used = dot + self._words(painter, self.short(row, room - dot), "rowTitle", "muted" if off else "text",
                                 QRectF(left + dot, top + 11, room - dot, 22)) + 10
        quiet = QFontMetrics(font("small", self.font())).horizontalAdvance(row.detail)
        if row.detail and quiet <= room - used:      # the name comes first; what doesn't fit whole is on its page
            self._words(painter, row.detail, "small", "muted", QRectF(left + used, top + 12, room - used, 22),
                        Qt.AlignmentFlag.AlignRight)
        switches = self.switches_of(row)
        if WHOLE in switches:
            for index in switches[1:]:
                self._paint_side(painter, place, index, row)
        elif row.source and self.foot:
            self._words(painter, row.source, "small", "muted", QRectF(left, rect.bottom() - FOOT - 2, room, FOOT - 6))
        if switches:
            self._paint_corner(painter, place, switches[0], row)

    def short(self, row, room):
        """A card's name; one too long for it goes without the animal's own name, which the page's title says."""
        face = font("rowTitle", self.font())
        face.setPixelSize(15)
        bare = row.title.removesuffix(row.ending).strip() if row.ending else ""
        return bare if bare and QFontMetrics(face).horizontalAdvance(row.title) > room else row.title

    def _words(self, painter, text, role, tone, rect, side=Qt.AlignmentFlag.AlignLeft):
        """``text`` in ``rect``, ended by "…" where it must; returns how wide it came out."""
        face = font(role, self.font())
        if role == "rowTitle":
            face.setPixelSize(15)
        painter.setFont(face)
        painter.setPen(color(tone))
        shown = QFontMetrics(face).elidedText(text, Qt.TextElideMode.ElideRight, int(rect.width()))
        painter.drawText(rect, side | Qt.AlignmentFlag.AlignVCenter, shown)
        return QFontMetrics(face).horizontalAdvance(shown)

    def _paint_number(self, painter, rect, words):
        face = QFont(font("small", self.font()))
        face.setWeight(QFont.Weight.DemiBold)
        painter.setFont(face)
        area = QRectF(rect.left() + 10, rect.top() + 10, QFontMetrics(face).horizontalAdvance(words) + 20, 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(12, 10, 11, 205))
        painter.drawRoundedRect(area, 12, 12)
        painter.setPen(QColor("#F5F5F7"))
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, words)

    def _paint_corner(self, painter, place, index, row):
        """The switch in the corner, on a dark ground so that it shows on every picture."""
        area = self.switch_rect(place, index)
        middle = QPointF(area.right() - 34, area.top() + 24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(12, 10, 11, 205))
        painter.drawRoundedRect(QRectF(middle.x() - 25, middle.y() - 14, 50, 28), 14, 14)
        self.paint_track(painter, middle, row.key, index, row.states[index] if index != WHOLE else whole_state(row.states))

    def _paint_side(self, painter, place, index, row):
        """"ARK" or "Mods" with a small switch before it."""
        area, state = self.switch_rect(place, index), row.states[index]
        painter.save()
        painter.translate(area.left() + 4 + 14, area.top() + (FOOT - 6) / 2)
        painter.scale(0.7, 0.7)
        self.paint_track(painter, QPointF(0, 0), row.key, index, state)
        painter.restore()
        hot = self.hot == row.key and self.hot_switch == index
        self._words(painter, SIDES[index], "small", "text" if hot or state in (ON, SOME) else "muted",
                    QRectF(area.left() + 38, area.top(), area.width() - 38, FOOT - 6))

    def paint_track(self, painter, middle, key, index, state):
        """theme.Switch's own look around ``middle``. With only some kinds on, the knob rests in the middle."""
        painter.save()
        if not self.isEnabled():
            painter.setOpacity(DISABLED_OPACITY)
        moving = self.knobs.get((key, index))
        t = moving.value if moving is not None else side_of(state)
        self.draw_track(painter, middle, t, 1.0 if self.hot == key and self.hot_switch == index else 0.0)
        painter.restore()

    @staticmethod
    def draw_track(painter, middle, t, warm):
        """The switch itself around ``middle``: ``t`` 0 to 1, how far it is on; ``warm``: the pointer is over it."""
        track = QRectF(middle.x() - 20, middle.y() - 10, 40, 20)
        off_fill = mix("rgba(255,255,255,0.08)", "rgba(255,255,255,0.14)", warm)
        painter.setPen(QPen(mix("rgba(255,255,255,0.22)", "accentDark", t), 1))
        painter.setBrush(mix(off_fill, mix("accentDark", "accent", warm), t))
        painter.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(mix("muted", "#FFFFFF", t))
        size = 12 * (1 + 0.08 * warm)
        x = track.left() + 4 + (track.width() - 8 - 12) * t - (size - 12) / 2
        painter.drawRoundedRect(QRectF(x, track.center().y() - size / 2, size, size), size / 2, size / 2)


class HeadPicture(QWidget):
    """One creature's picture by itself, with a card's round corners."""

    def __init__(self, width, height):
        super().__init__()
        self.setFixedSize(width, height)
        self.cards = self.row = None

    def show_row(self, cards, row):
        """``row`` as ``cards`` would show it: they hold the mods' pictures."""
        self.cards, self.row = cards, row
        self.update()

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        if self.row is not None:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            outline = QPainterPath()
            outline.addRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
            painter.setClipPath(outline)
            painter.drawPixmap(0, 0, self.cards.picture(self.row, self.width(), self.height()))
        painter.end()
