"""A world's creatures: which ones can appear in it, plain or from mods, and per kind how common it is, the damage it
deals and whether it can be tamed.

A sheet over the world's page, opened from its Mods tab. The world is read with ``worlds/get``; the installed
creatures and the numbers from the newest save come from ``read``, which works on its own thread and answers up
to twice (the save's numbers first, the names from the game and mod files when they are there). What you choose
stays here until Save changes, one ``worlds/update`` at the world's revision: the world's Game.ini lines
(creature_rules), and ARK's own "Number of wild creatures". Its mod list is never sent. Everything applies the
next time the world starts, and creatures that are already there stay until they are respawned.

What the list shows, its switches turn, and nothing else: "Can live here" has the kinds that the map and the mods can
bring to this world, that live in it, or that it has a choice about; "All" adds those of other maps and the ones
nobody can place. "How common" is per name tag, so it can go for several kinds at once, and the page says for which.
"""

import logging
from dataclasses import dataclass

import shiboken6
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from .. import creature_rules, creatures
from ..components import (Dialog, IconTile, OneLine, Spinner, Toggle, button, card, confirm, hint, label, lay_out_inside,
                          plain_tip, set_shown, slide_in)
from ..ark_studio_config import typed_names
from ..creature_count import Unreadable, count
from ..creature_rules import COMMON, DEALS, UNTAMEABLE, TooLong, fits
from ..frame_clock import when_hands_off
from ..plain_buttons import QCheckBox
from ..preparation_io import PrepareError
from ..social_qt import NOT_CONNECTED
from ..theme import Select, TabStrip
from ..world_saves import snapshots
from .creature_cards import OWN_WORDS, WHOLE, CreatureCards, HeadPicture, Row, head_for, tint_for
from .help import Elided
from .settings_editor import REMOVED, SEARCH_DELAY_MS, SettingEditRow, ValueSlider
from .wild_respawn import NEXT_START_BOX, STAY
from .world_settings import GAME_INI, shared_catalog

log = logging.getLogger("sharever.creatures")

READ_ONLY = "Only the world’s owner can change its creatures."
STALE = "Someone else changed this world meanwhile. Your choices are kept: press Save changes again."
STALE_CLOSED = "Someone else changed this world meanwhile. Open Creatures and choose again."
CANT_STORE = "Sharever can’t keep creature choices right now. Try again in a few minutes."
APPLIES = "They apply the next time the world starts."
HOW = ("Works from the next start. Creatures already there stay until they are respawned.")
OFF_MEANS = "Off: no new ones appear. Those already there stay until they are respawned."
PLACED = "Its mod places this one by itself, so it may still appear when it is off."
NOT_LISTED = "Not listed: bosses that don’t live in the wild, and creatures made for missions or events."
NOT_WILD = "Bosses and mission or event creatures don’t live in the wild."
TAKES_PLACES = ("Other creatures can take its place. For a less crowded world, lower the number of wild creatures.")
READING = "Reading the creatures from ARK and this world’s mods. The first time can take a minute."
NO_SAVE = "No save of this world is on this PC yet, so nothing is counted."
NOT_HERE = "Creatures are read from ARK’s server on this PC. Start this world here once, then choose them."
NOT_READ = ("Connect couldn’t read ARK’s files, so nothing can be chosen. Close this and open it again.")
NOT_YET = ("{} of this world’s mods isn’t on this PC yet. Its creatures show up after the first start here.",
           "{} of this world’s mods aren’t on this PC yet. Their creatures show up after the first start here.")
AMOUNT = "DinoCountMultiplier"
HERE, ALL, CHANGED = "here", "all", "changed"
COMMON_STEPS = (0.1, 0.4, 1, 2.5, 5)
COMMON_WORDS = ("Far fewer", "Fewer", "Normal", "More", "Many more")
COMMON_MEANS = "Next to the other creatures. ARK decides the exact number, and with mods the change can be smaller."
PLACED_NUMBER = "Its mod decides how many there are."
NOT_ALONE = "ARK has no setting for how common this one is."
DAMAGE_STEPS = (0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10)
SOURCE_LEAST = 150             # "ARK + mods", whole
LOW = 680                      # a window lower than this: the picture on a creature's page gives way first
SOURCE_WIDE = 280              # the widest the mod filter gets: a longer name ends in "…"


@dataclass(frozen=True)
class Found:
    """What ``read`` brings: the installed creatures (None: still reading), the save's Living (None: no save on
    this PC, or it can't be read), and {Workshop id: mod name}."""

    creatures: tuple | None = None
    living: object = None
    mod_names: dict | None = None
    note: str = ""                 # what the reader wants said (NOT_HERE, NOT_READ, NOT_YET)
    species: tuple | None = None   # creatures.species() of the two, when the worker has grouped them already


def newest_save(world):
    """The Living of ``world``'s save on this PC: the file ARK writes, and while that is half written the newest
    kept copy. None without any."""
    name = f"{world.map}.ark"
    places = [lambda: world.directory / name]
    places.append(lambda: snapshots(world)[-1].path / name)
    for place in places:
        try:
            return count(place())
        except Unreadable as reason:
            log.info("A save couldn't be counted: %s", reason)
        except (IndexError, OSError, ValueError, PrepareError):
            continue
    return None


def open_creatures(page):
    """The creatures of a world's page, from its Overview: the Mods tab need not be there. An open one follows a save
    here as it follows a save of any other page."""
    from .wild_respawn import once_at_next_start
    source = page.edit_source()
    if source is None or source[0] != "web":
        return None
    world, menu, mods = source[1], page.world_menu, []

    def saved():
        read_lines = getattr(getattr(page, "mods_tab", None), "read_lines", None)
        if callable(read_lines):
            read_lines()

    def stores():
        features = getattr(getattr(page.ctx, "social", None), "features", None)
        return bool(getattr(features, "overrides", False))

    sheet = CreaturesSheet(page.window(), str(world.get("worldId") or ""), world.get("mapId"), menu.call, menu.toast,
                           reader(page, page.local_world, lambda: mods), once_at_next_start(page), saved, stores, mods)
    return ask(sheet)


def ask(sheet):
    return sheet.exec()


def reader(holder, local_world, mods):
    """``read(then)`` for the sheet: this world's creatures, once ``mods()`` (id, title, on) are known.
    ``local_world()`` is this PC's own World for it, or None. The save's numbers come first; ARK's and the mods'
    files take longer the first time, so they follow. They are read on after the sheet closes, because what was
    read is kept for the next time."""
    from ..background import read_later

    def read(then):
        world = local_world()
        if world is None:
            then(Found((), None, {}, NOT_HERE))
            return
        listed = tuple(mods())
        ids = tuple(number for number, _title, on in listed if on)
        names = {number: title for number, title, _on in listed if title}

        def counted(living):
            then(Found(None, living, names))

            def files():
                found, note = installed(world, ids)
                return Found(found, living, names, note, tuple(creatures.species(found, living)))

            read_later(holder, "creature files", files, then,
                       lambda error: then(Found((), living, names,
                                                NOT_HERE if isinstance(error, FileNotFoundError) else NOT_READ)))

        read_later(holder, "creature save", lambda: newest_save(world), counted, lambda _error: counted(None))

    return read


def installed(world, ids):
    """(every creature of the installed game and the mods ``ids`` in load order, what to say about mods that
    aren't here yet). Blocking: a worker thread. FileNotFoundError without the game's own server on this PC."""
    content = world.server / "ShooterGame/Content"
    if not content.is_dir():
        raise FileNotFoundError("ARK's server isn't installed here")
    from .. import creature_files
    from ..local import Paths
    away = sum(not (content / "Mods" / number).is_dir() for number in ids)
    found = creature_files.read(world.install, ids, map_id=world.map,
                                kept=creature_files.Kept(Paths.for_user().root / "creatures"))
    return tuple(found), NOT_YET[away > 1].format(away) if away else ""


def many(number):
    return f"{number:,}"


def named(kinds, name=lambda kind: kind.name):
    """"Rex, Tek Rex and 3 more": no more than two names."""
    names = list(dict.fromkeys(map(name, kinds)))
    if len(names) > 2:
        return f"{names[0]}, {names[1]} and {len(names) - 2} more"
    return " and ".join(names)


def here_words(number):
    return f"{many(number)} wild" if number else "None wild"


class StepRow(QWidget):
    """A title with its "?", and a slider over a few sensible steps with its value beside it. A value from
    somewhere else (an imported file) shows as it is, with the handle at the nearest step."""

    moved = Signal(float)

    def __init__(self, title, help_text, steps, names=(), picture="spark"):
        """``names``: what the steps are called, instead of their numbers."""
        super().__init__()
        self.steps, self.names, self.value = steps, names, 1.0
        line = pictured(self, picture)
        self.about = told(line, title, help_text)
        self.slider = ValueSlider(steps.index(1))
        self.slider.setRange(0, len(steps) - 1)
        self.slider.setPageStep(1)
        self.slider.setAccessibleName(title)
        self.slider.setFixedWidth(260)
        self.slider.valueChanged.connect(self._slid)
        line.addWidget(self.slider, 0, Qt.AlignmentFlag.AlignVCenter)
        self.words = label(self.said(1), "fact-value")
        # one width for every row, so that the sliders stand under one another
        self.words.setFixedWidth(max(self.words.fontMetrics().horizontalAdvance(name) for name in COMMON_WORDS) + 12)
        self.words.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(self.words, 0, Qt.AlignmentFlag.AlignVCenter)

    def nearest(self, value):
        """The step for ``value``: only 1 itself is Normal, 1.5 is already More."""
        side = [place for place, step in enumerate(self.steps) if (step > 1) == (value > 1) and (step < 1) == (value < 1)]
        return min(side or range(len(self.steps)), key=lambda place: abs(self.steps[place] - value))

    def said(self, value):
        return self.names[self.nearest(value)] if self.names else f"{value:g}×"

    def show_value(self, value):
        self.value = value
        blocked = self.slider.blockSignals(True)
        self.slider.setValue(self.nearest(value))
        self.slider.blockSignals(blocked)
        self.slider.update()
        self.words.setText(self.said(value))

    def _slid(self, place):
        self.value = self.steps[place]
        self.words.setText(self.said(self.value))
        self.moved.emit(float(self.value))


def pictured(holder, picture):
    """The line of a tile: its picture, then what is added to it."""
    outer = QVBoxLayout(holder)
    outer.setContentsMargins(0, 0, 0, 0)
    frame, box = card(margins=(14, 12, 18, 12))
    outer.addWidget(frame)
    line = QHBoxLayout()
    line.setSpacing(14)
    line.addWidget(IconTile(picture), 0, Qt.AlignmentFlag.AlignVCenter)
    box.addLayout(line)
    return line


def told(line, title, tip):
    """``title`` with its "?" on the ``line`` of a tile, and under it what goes for this one creature only (none yet)."""
    words = QHBoxLayout()
    words.setSpacing(6)
    words.addWidget(label(title, "row-title"))
    if tip:
        words.addWidget(hint(tip), 0, Qt.AlignmentFlag.AlignVCenter)
    words.addStretch(1)
    about = label("", "small", wrap=True)
    about.hide()
    line.addLayout(stacked(words, about), 1)
    return about


def say(about, words):
    about.setText(words)
    set_shown(about, bool(words))


def named_line(title, *after):
    """A page's name and the quiet facts ``after`` it, on one line."""
    line = QHBoxLayout()
    line.setSpacing(10)
    line.addWidget(title, 1)
    for widget in after:
        line.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
    return line


def stacked(*widgets):
    column = QVBoxLayout()
    column.setSpacing(2)
    for widget in widgets:
        column.addLayout(widget) if isinstance(widget, QHBoxLayout) else column.addWidget(widget)
    return column


def scroller(*widgets):
    area = QScrollArea()
    area.setObjectName("dialogScroll")
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    holder = QWidget()
    holder.setObjectName("dialogContent")
    column = QVBoxLayout(holder)
    column.setContentsMargins(0, 0, 12, 0)
    column.setSpacing(0)
    for widget in widgets:
        column.addWidget(widget)
    column.addStretch(1)
    area.setWidget(holder)
    for part in (area.viewport(), holder, widgets[0]):   # the sheet's own colour behind the cards
        part.setAutoFillBackground(False)
    return area


class CreaturesSheet(Dialog):
    """``call(path, body, then, action)`` and ``toast(title, body, tone)`` as on the world's other tabs.
    ``read(then)`` works on a thread of its own and calls ``then(Found)`` here. ``respawn(on)``: asks for the
    one-time respawn after the next start (0.5.4), None when this world can't do that. ``saved()`` after every
    save, also one that ends once the sheet is closed. ``stores()``: Sharever's server keeps a world's lines.
    ``mods``: a list the world's own mods go in once the world is read; ``read`` waits for them then."""

    WIDTH, HIGH, SIDE = 1180, 860, 48
    picture_size, kind_picture = (208, 117), None

    def __init__(self, parent, world_id, map_id, call, toast, read, respawn=None, saved=lambda: None,
                 stores=lambda: True, mods=None):
        super().__init__(parent, "Creatures", header_icon="Paw", confirm="Save changes", cancel="Close")
        self.world_id, self.map_id, self.call, self.toast, self.respawn = world_id, map_id, call, toast, respawn
        self.saved, self.stores = saved, stores
        self.found, self.species, self.by_key = Found(), [], {}
        self.owners = {}                             # a class -> its species' key: who a choice is about
        self.tagged = {}                             # a name tag -> the classes whose number it sets here
        self.chosen = frozenset()                    # the classes this world, or a change here, says something about
        self.marked = set()                          # the keys of the species that differ from what is saved
        self.text, self.rules, self.changes = "", creature_rules.Rules(), {}
        self.saved_rules = self.rules
        self.amount, self.amount_edit, self.old_tame = None, None, False
        self.sent = None                             # (changes, amount_edit) of the save that is on its way
        self.revision, self.can_edit, self.saving, self.loaded_world = None, False, False, False
        self.open_species = self.open_kind = None
        self.more = False                            # the open species shows the kinds of other maps too
        self.confirm_button.clicked.disconnect()
        self.confirm_button.clicked.connect(self.save_changes)
        self.confirm_button.setDefault(False)
        self.how = hint(HOW)                         # after the title: a "?", and the world's numbers at the row's end
        self.title_row.setStretchFactor(self.heading, 0)
        self.heading.setWordWrap(False)
        self.numbers = OneLine("", "small")
        self.numbers.setToolTip("At the last save")
        self.title_row.insertWidget(1, self.how, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_row.insertStretch(2, 1)
        self.title_row.insertWidget(3, self.numbers, 0, Qt.AlignmentFlag.AlignVCenter)
        self.detail.setText("Reading this world…")
        set_shown(self.detail, True)
        self._build_main()
        self.one, self.kind = self._page(), self._page()
        self.unbuilt = [self._build_species, self._build_kind]   # what is on them comes once the sheet stands
        self._build_footer()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)   # typing goes nowhere until the search is there
        self.setFocus()
        self.show_page(None)
        self.mods, self.read_files = mods, None if mods is None else read
        self.load()
        if mods is None:
            read(self.arrived)

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        self._build_soon()

    # Building ------------------------------------------------------------------------------------
    def _build_soon(self):
        """The two pages behind the list, one a turn, once nothing moves: built with the sheet they made its opening
        wait a third longer (25 Dec, 54 ms on the owner's PC)."""
        if self.unbuilt:
            QTimer.singleShot(0, self, lambda: when_hands_off(("creature pages", id(self)), self._build_next))

    def _build_next(self):
        if shiboken6.isValid(self) and self.unbuilt:
            self.unbuilt.pop(0)()
            self._build_soon()

    def _build_rest(self):
        while self.unbuilt:
            self.unbuilt.pop(0)()

    def _page(self):
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.body.addWidget(page, 1)
        return page

    def _build_main(self):
        self.main = self._page()
        column = self.main.layout()
        self.amount_box = QVBoxLayout()
        column.addLayout(self.amount_box)
        self.waiting = QWidget()                     # until the files are read, in the list's place
        line = QHBoxLayout(self.waiting)
        line.setSpacing(12)
        line.addStretch(1)
        self.spinner = Spinner(self.waiting)
        line.addWidget(self.spinner)
        self.waiting_words = label(READING, "muted")
        line.addWidget(self.waiting_words)
        line.addStretch(1)
        column.addWidget(self.waiting, 1)
        self.browse = QWidget()
        column.addWidget(self.browse, 1)
        column = QVBoxLayout(self.browse)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        tools = QHBoxLayout()
        tools.setSpacing(10)
        self.tabs = TabStrip()
        for key, words in ((HERE, "Can live here"), (ALL, "All"), (CHANGED, "Changed")):
            self.tabs.add(key, words, lambda key=key: self.pick(key))
        self.shown = HERE
        self.tabs.select(HERE, animate=False)
        tools.addWidget(self.tabs)
        self.search = QLineEdit()
        self.search.setMinimumWidth(120)
        self.search.setPlaceholderText("Search")
        self.search.setAccessibleName("Search creatures")
        self.search.setClearButtonEnabled(True)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(SEARCH_DELAY_MS)
        self.timer.timeout.connect(self.show_rows)
        self.search.textChanged.connect(lambda _text: self.timer.start())
        tools.addWidget(self.search, 1)
        self.source = Select()
        self.source.setAccessibleName("From")
        self.source.addItem("ARK + mods", None)
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.source.setMinimumWidth(SOURCE_LEAST)
        self.source.setMaximumWidth(SOURCE_WIDE)
        self.source.currentIndexChanged.connect(lambda _index: self.show_rows())
        self.order = Select()
        self.order.setAccessibleName("Order")
        for words in ("Most first", "Fewest first", "A to Z"):
            self.order.addItem(words)
        self.order.currentIndexChanged.connect(lambda _index: self.show_rows())
        column.addLayout(tools)
        picks = QHBoxLayout()
        picks.setSpacing(2)
        self.count = label("", "small")
        picks.addWidget(self.count)
        picks.addSpacing(8)
        self.all_off = button("Turn all off", lambda: self.switch_shown(False), "ghost")
        self.all_on = button("Turn all on", lambda: self.switch_shown(True), "ghost")
        for control in (self.all_off, self.all_on):
            picks.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        picks.addStretch(1)
        picks.addWidget(self.source)
        picks.addSpacing(8)
        picks.addWidget(self.order)
        column.addLayout(picks)
        self.list = CreatureCards()
        self.list.switched.connect(self.switch_species)
        self.list.opened.connect(self.open_one)
        self.list_area = scroller(self.list)
        column.addWidget(self.list_area, 1)
        self.empty = label("", "muted", wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.empty, 1)
        self.empty.hide()

    def _build_species(self):
        column = self.one.layout()
        column.addWidget(button("Creatures", lambda: self.show_page(None), "link", "Back"), 0,
                         Qt.AlignmentFlag.AlignLeft)
        self.one_title = Elided("", "panel-title")   # a mod can call its creature anything
        self.one_words = label("", "small")
        self.one_words.setToolTip("At the last save")
        column.addLayout(named_line(self.one_title, self.one_words, hint(TAKES_PLACES)))
        self.kinds = CreatureCards(foot=False)
        self.kinds.switched.connect(self.switch_kind)
        self.kinds.opened.connect(self.open_one_kind)
        self.kinds.group_switched.connect(self.switch_group)
        self.more_link = button("", self.show_more, "link")
        self.end_line = label(NOT_LISTED, "small", wrap=True)
        below = QWidget()                            # inside the list, after its last row
        line = QVBoxLayout(below)
        line.setContentsMargins(0, 14, 0, 12)
        line.setSpacing(8)
        line.addWidget(self.more_link, 0, Qt.AlignmentFlag.AlignLeft)
        line.addWidget(self.end_line)
        self.kinds_area = scroller(self.kinds, below)
        column.addWidget(self.kinds_area, 1)

    def _build_kind(self):
        column = self.kind.layout()
        self.kind_back = button("Creatures", lambda: self.show_page(self.open_species), "link", "Back")
        column.addWidget(self.kind_back, 0, Qt.AlignmentFlag.AlignLeft)
        self.kind_title = Elided("", "panel-title")
        self.kind_words = label("", "small")
        self.kind_picture = HeadPicture(*self.picture_size)
        head = QHBoxLayout()
        head.setSpacing(18)
        head.addWidget(self.kind_picture)
        head.addLayout(named_line(self.kind_title, self.kind_words), 1)
        column.addLayout(head)
        self.kind_on = Toggle("Can appear in this world")
        self.kind_on.clicked.connect(lambda: self.switch_kind(self.open_kind, 0))
        self.kind_tame = Toggle("Can be tamed")
        self.kind_tame.clicked.connect(self.set_tameable)
        self.kind_on_row = self._switch_line(
            "Can appear in this world", OFF_MEANS, self.kind_on, "paw")
        self.kind_tame_row = self._switch_line("Can be tamed", "", self.kind_tame, "heart")
        self.kind_damage = StepRow("Damage it deals", "While it is wild. 1× is the game’s own.", DAMAGE_STEPS,
                                   picture="sword")
        self.kind_damage.moved.connect(self.set_damage)
        self.kind_common = StepRow("How common", COMMON_MEANS, COMMON_STEPS, COMMON_WORDS, "tree")
        self.kind_common.moved.connect(self.set_common)
        self.kind_source = button("", self.open_source, "secondary")
        self.kind_with = self._switch_line("How common", "", self.kind_source, "tree")
        for row in (self.kind_on_row, self.kind_common, self.kind_with, self.kind_damage, self.kind_tame_row):
            column.addWidget(row)
        column.addStretch(1)

    def _switch_line(self, title, help_text, control, picture):
        holder = QWidget()
        line = pictured(holder, picture)
        holder.about = told(line, title, help_text)
        line.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        return holder

    def _build_footer(self):
        self.note = label("", "small", wrap=True)
        self.respawn_box = QCheckBox(NEXT_START_BOX)
        self.respawn_box.setChecked(True)
        self.respawn_box.setToolTip(plain_tip(f"{STAY} Tamed ones are never touched."))
        self.discard = button("Discard", self.discard_changes, "secondary")
        self.actions.insertWidget(0, self.note, 1)
        self.actions.insertWidget(1, self.respawn_box)
        self.actions.insertWidget(self.actions.indexOf(self.confirm_button), self.discard)
        self.show_changes()

    def fit(self):
        """One size, whatever the page inside: as large as the window leaves room for, up to WIDTH x HIGH."""
        host = self.host()
        room = host.size() if host is not None else QSize(self.WIDTH + self.SIDE, self.HIGH + self.SIDE)
        wide, high = min(self.WIDTH, room.width() - self.SIDE), min(self.HIGH, room.height() - self.SIDE)
        self.picture_size = (208, 117) if room.height() >= LOW else (128, 72)
        if self.kind_picture is not None:
            self.kind_picture.setFixedSize(*self.picture_size)
        self.setMinimumWidth(min(wide, self.WIDTH))
        self.resize(wide, max(high, self.layout().minimumSize().height()))

    def keyPressEvent(self, event):   # noqa: N802
        """Enter in the search or a number field stays there: it never presses Close or Save changes."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)

    # Reading -------------------------------------------------------------------------------------
    def load(self):
        if not self.call("worlds/get", {"worldId": self.world_id}, self.world_read, "read this world’s creatures"):
            self.not_read(NOT_CONNECTED)

    def files_too(self, reply=None):
        """The world is read, or can't be: now the files of its mods."""
        read, self.read_files = self.read_files, None
        if read is not None:
            from .world_mods import WorldModsTab
            self.mods[:] = WorldModsTab.mods_in(reply) or ()
            read(self.arrived)

    def not_read(self, reason):
        self.files_too()
        if self.loaded_world:                        # after a save met a newer version: the old one stays shown
            self.toast("This world couldn’t be read again", reason, "error")
            self.show_changes()
        else:
            self.detail.setText(reason)

    def world_read(self, reply, error, _code=None):
        if not shiboken6.isValid(self):
            return
        if error or not isinstance(reply, dict) or not isinstance(reply.get("settings"), dict):
            self.not_read(f"Connect couldn’t read this world. {error or ''}".strip())
            return
        self.files_too(reply)
        self.revision, settings = reply.get("revision"), reply["settings"]
        self.can_edit = bool(reply.get("canEdit")) and reply.get("role") == "owner" and GAME_INI in reply
        self.text = reply.get(GAME_INI) or ""
        self.map_id = reply.get("mapId") or self.map_id
        self.amount = settings.get(AMOUNT)
        # Up to 0.5.4 names could be typed on the Settings tab: they move to the lines with the first save (the
        # host writes them as lines at every start until then, ark_studio_config.render).
        self.old_tame = settings.get(UNTAMEABLE) is not None
        try:
            self.text = creature_rules.write(self.text, {
                (UNTAMEABLE, name): True for name in typed_names(settings.get(UNTAMEABLE))})
        except TooLong:
            self.old_tame = False                    # no room for them: they stay where they are
        self.saved_rules = creature_rules.read(self.text)
        self.loaded_world = True
        try:
            self.apply_changes()
        except TooLong as error:                     # the newer version left no room for what was chosen here
            self.changes = {}
            self.apply_changes()
            self.toast("Your choices no longer fit", str(error), "error")
        self.build_amount()
        self.show_all()

    def arrived(self, found):
        if not shiboken6.isValid(self):
            return
        waited = not self.ready
        self.found = found
        self.species = found.species if found.species is not None else (
            creatures.species(found.creatures, found.living) if self.ready else ())
        self.by_key = {item.key: item for item in self.species}
        self.owners = {one.key: item.key for item in self.species for kind in item.kinds for one in kind.classes}
        self.tagged = {}
        for item in self.species:
            for kind in item.kinds:
                for tag in kind.tags:
                    self.tagged.setdefault(tag.casefold(), set()).update(one.key for one in kind.classes)
        names = found.mod_names or {}
        ids = sorted({kind.mod for item in self.species for kind in item.kinds} - {creatures.ARK, creatures.UNKNOWN},
                     key=lambda mod: names.get(mod, mod).casefold())
        blocked = self.source.blockSignals(True)
        chosen = self.source.currentData()
        self.source.clear()
        self.source.addItem("ARK + mods", None)
        self.source.addItem("ARK only", creatures.ARK)
        for mod in ids:
            self.source.addItem(names.get(mod, f"Mod {mod}"), mod)
        self.source.setCurrentIndex(max(0, self.source.findData(chosen) if chosen is not None else 0))
        self.source.blockSignals(blocked)
        if self.open_species is not None and self.open_species not in self.by_key:
            self.show_page(None)
        elif self.open_kind is not None and self.one_kind() is None:
            self.show_page(self.open_species)
        self.show_all()
        if self.ready and waited:
            if self.focusWidget() in (None, self):
                self.search.setFocus()
            if self.isVisible():
                slide_in(self.browse, 0)

    def build_amount(self):
        while self.amount_box.count():
            widget = self.amount_box.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        setting = shared_catalog().setting(AMOUNT)
        row = SettingEditRow(setting, self.amount, self.amount_edit, unset=self.amount is None, removal="send")
        row.setEnabled(self.can_edit)
        row.edited.connect(self.set_amount)
        self.amount_box.addWidget(row)

    # Showing -------------------------------------------------------------------------------------
    @property
    def ready(self):
        """ARK's and the mods' files are read. The save alone doesn't say what is a boss, what is from a mod or
        what a creature is called, so there is no list before that."""
        return bool(self.found.creatures)

    @property
    def may_choose(self):
        return self.can_edit and self.ready

    def show_all(self):
        self.chosen = creatures.choices(self.rules, self.saved_rules, tagged=self.tagged)
        self.mark(self.species)
        self.show_head()
        self.show_rows()
        if self.open_species is not None:
            self.show_species()
        if self.open_kind is not None:
            self.show_kind()
        self.show_changes()

    def show_head(self):
        if not self.loaded_world:
            return
        living = self.found.living
        numbers = ""
        if living is not None:
            modded = sum(item.wild_mods for item in self.species)
            share = f" · {round(100 * modded / living.wild)}% from mods" if modded else ""
            numbers = f"{many(living.wild)} wild creatures{share}"
        self.numbers.setText(numbers)
        words = " ".join(part for part in (
            NO_SAVE if living is None and self.found.creatures is not None else "",
            self.found.note if self.ready else "", READ_ONLY if not self.can_edit else "") if part)
        self.detail.setText(words)
        set_shown(self.detail, bool(words) and self.open_species is None)

    def pick(self, key):
        self.shown = key
        self.tabs.select(key)
        self.show_rows()

    def kinds_of(self, item):
        """The kinds of a species that the list stands for: its numbers and its switches are about these."""
        return creatures.shown(item, self.shown == ALL, self.chosen)

    def picked(self):
        """[(species, its kinds)] as the list shows them, in its order."""
        words, source = self.search.text(), self.source.currentData()
        items = [(item, kinds) for item in self.species if (kinds := self.kinds_of(item))
                 and creatures.matches(item, kinds, words, source)
                 and (self.shown != CHANGED or any(kind.about(self.chosen) for kind in kinds))]
        order = self.order.currentIndex()
        if order < 2:
            items.sort(key=lambda each: each[0].wild if order else -each[0].wild)
        return items

    def row(self, item, kinds):
        number = many(item.wild) if self.found.living is not None else "–"
        states = tuple(creatures.state(side, self.rules) for side in self.sides(item, kinds))
        mods = {kind.mod for kind in kinds} - {creatures.ARK}
        source = OWN_WORDS if not mods else self.mod_name(*mods) if len(mods) == 1 else f"{len(mods)} mods"
        return Row(item.key, item.title, creatures.summary(kinds, self.rules), number, states,
                   marked=item.key in self.marked, source=source,
                   head=head_for(item.title, kinds[0].name, classes=(kinds[0].key,)))

    @staticmethod
    def sides(item, kinds):
        """``kinds`` as the two switches turn them: ARK's own, and the ones from mods."""
        own = {kind.key for kind in item.own}
        return [kind for kind in kinds if kind.key in own], [kind for kind in kinds if kind.key not in own]

    def nothing_fits(self):
        """What the empty list says. A search that only finds bosses says why they aren't here."""
        words = self.search.text()
        source = self.source.currentData()
        if self.shown == CHANGED:
            return "No changed creature matches." if self.chosen and (words or source is not None) else \
                "Nothing is changed in this world yet."
        if self.shown == HERE and any(creatures.matches(item, creatures.shown(item, True, self.chosen), words, source)
                                      for item in self.species):
            return "Nothing here matches. All also shows the creatures of other maps."
        if words and any(creatures.matches(item, item.kinds, words, source) for item in self.species):
            return NOT_WILD
        return "No creature matches."

    def show_rows(self):
        reading = self.found.creatures is None
        set_shown(self.browse, self.ready)
        set_shown(self.waiting, not self.ready)
        set_shown(self.spinner, reading)
        self.waiting_words.setText(READING if reading else self.found.note or NOT_READ)
        items = self.picked()
        self.list.setEnabled(self.may_choose)
        self.list.set_rows(self.row(*each) for each in items)
        self.list_area.verticalScrollBar().setValue(0)
        self.count.setText(f"{many(len(items))} species" if items else "")
        for control in (self.all_off, self.all_on):
            set_shown(control, self.may_choose and bool(items))
        if not items:
            self.empty.setText(self.nothing_fits())
        set_shown(self.empty, not items)
        set_shown(self.list_area, bool(items))

    def show_page(self, species, kind=None):
        before = (self.open_species, self.open_kind)
        if species is not None:
            self._build_rest()
        if species != before[0]:
            self.more = self.shown == ALL            # as many kinds as the row in the list spoke of
            if species is not None:
                self.kinds_area.verticalScrollBar().setValue(0)
        self.open_species, self.open_kind = species, kind
        shown = self.kind if kind is not None else self.one if species is not None else self.main
        for page in (self.main, self.one, self.kind):   # the old one goes first: with two there the window grew
            if page is not shown:
                page.hide()
        set_shown(self.detail, species is None and bool(self.detail.text()))
        if species is not None:
            self.show_species()
        if kind is not None:
            self.show_kind()
        shown.show()
        if self.isVisible() and before != (species, kind):
            lay_out_inside(self)
            self.fit()
            slide_in(shown, 0)

    def open_one(self, key):
        item = self.by_key.get(key)
        if item is not None:                         # a species of one kind opens that kind
            kinds = creatures.shown(item, True, self.chosen)
            self.show_page(key, kinds[0].key if len(kinds) == 1 else None)

    def open_one_kind(self, key):
        self.show_page(self.open_species, key)

    def mod_name(self, mod):
        if mod == creatures.ARK:
            return "ARK"
        return "A mod" if mod == creatures.UNKNOWN else (self.found.mod_names or {}).get(mod, f"Mod {mod}")

    def beside(self, kind):
        """How other kinds are called in a line about ``kind``: one with the same name says whose it is."""
        return lambda other: f"{other.name} ({self.mod_name(other.mod)})" if other.name == kind.name else other.name

    def here_words(self, number):
        return here_words(number) if self.found.living is not None else ""

    def show_more(self):
        self.more = True
        self.show_species()

    def show_species(self):
        item = self.by_key.get(self.open_species)
        if item is None:
            return
        self.one_title.set_text(item.title)
        parts = [self.here_words(item.wild), f"{many(item.wild_mods)} from mods" if item.wild_mods else ""]
        self.one_words.setText(" · ".join(part for part in parts if part))
        set_shown(self.one_words, bool(self.one_words.text()))
        every = creatures.shown(item, True, self.chosen)
        first = every if self.more else creatures.shown(item, False, self.chosen) or every
        rest = len(every) - len(first)
        self.more_link.setText(f"Show {many(rest)} more kind{'s' if rest != 1 else ''}")
        set_shown(self.more_link, rest > 0)
        set_shown(self.end_line, len(item.kinds) > len(every))
        # Under whose they are: ARK's own first, then the mod with the most of them alive; the most common kind first
        alive = {}
        for kind in first:
            alive[kind.mod] = alive.get(kind.mod, 0) + kind.wild
        kinds = sorted(first, key=lambda kind: (kind.mod != creatures.ARK, -alive[kind.mod], self.mod_name(kind.mod), kind.mod,
                                                -kind.wild, kind.elsewhere, kind.name.casefold()))
        rows = [self.kind_row(kind) for kind in kinds]
        if [row.key for row in rows] == [row.key for row in self.kinds.rows]:
            for row in rows:
                self.kinds.set_row(row)
        else:
            self.kinds.set_rows(rows)
        self.kinds.setEnabled(self.can_edit)

    def kind_row(self, kind):
        parts = []
        if kind.boss:
            parts.append("Boss" if creatures.state((kind,), self.rules) != creatures.NONE else "Boss, always on")
        elif kind.lives == creatures.OTHER_MAPS:
            parts.append("Other maps")
        elif kind.placed:
            parts.append("Added by the mod itself")
        other = next((self.rules.replaced[one.key] for one in kind.classes if one.key in self.rules.replaced), None)
        if other:
            parts.append(f"Replaced by {creatures.readable(other)}")
        if creatures.common(kind, self.rules) != 1:
            parts.append(creatures.how_common(creatures.common(kind, self.rules)))
        if creatures.damage(kind, self.rules) != 1:
            parts.append(f"{creatures.damage(kind, self.rules):g}× damage")
        if kind.tameable and not creatures.tamed(kind, self.rules):
            parts.append("Can’t be tamed here")
        return Row(kind.key, kind.name, " · ".join(parts), many(kind.wild) if self.found.living is not None else "–",
                   (creatures.state((kind,), self.rules),), marked=self.kind_differs(kind),
                   group=self.mod_name(kind.mod), tint=tint_for(kind.name), ending=self.by_key[self.open_species].title,
                   head=head_for(kind.name, self.by_key[self.open_species].title, classes=(kind.key,)))

    def one_kind(self):
        item = self.by_key.get(self.open_species)
        return next((kind for kind in item.kinds if kind.key == self.open_kind), None) if item else None

    def show_kind(self):
        kind = self.one_kind()
        if kind is None:
            return
        species = self.by_key[self.open_species]
        self.kind_back.setText(self.kind_back.fontMetrics().elidedText(species.title, Qt.TextElideMode.ElideRight, 360))
        self.kind_back.setAccessibleName(f"Back to {species.title}")
        self.kind_title.set_text(kind.name)
        self.kind_picture.show_row(self.kinds, self.kind_row(kind))
        source = self.kind_words.fontMetrics().elidedText(self.mod_name(kind.mod), Qt.TextElideMode.ElideRight, 240)
        self.kind_words.setText(" · ".join(part for part in (self.here_words(kind.wild), source) if part))
        self.kind_words.setToolTip(plain_tip(self.mod_name(kind.mod)))
        state = creatures.state((kind,), self.rules)
        for control, on in ((self.kind_on, state == creatures.ON),
                            (self.kind_tame, creatures.tamed(kind, self.rules))):
            blocked = control.blockSignals(True)
            control.setChecked(on)
            control.blockSignals(blocked)
            control.knob.to(1.0 if on else 0.0, animate=control.isVisible())
            control.setEnabled(self.can_edit)
        others = creatures.on_its_own(kind, species, self.rules) if state == creatures.STOPPED else ()
        say(self.kind_on_row.about, PLACED if kind.placed else f"{named(others)} "
            f"{'has its own switch' if len(others) == 1 else 'have their own switches'}." if others else "")
        self.show_common(kind, state)
        set_shown(self.kind_on_row, state != creatures.NONE)
        set_shown(self.kind_tame_row, kind.tameable and any(fits(UNTAMEABLE, one.cls) for one in kind.classes))
        set_shown(self.kind_damage, any(fits(DEALS, one.cls) for one in kind.classes))
        self.kind_damage.show_value(creatures.damage(kind, self.rules))
        self.kind_damage.setEnabled(self.can_edit)

    def show_common(self, kind, state):
        """The slider where ARK has a way to set it, else in words which creature it comes with."""
        self.source_kind = None
        here = kind.here and not kind.boss and state != creatures.STOPPED
        set_shown(self.kind_common, here and bool(kind.tags))
        set_shown(self.kind_with, here and not kind.tags)
        if not here:
            return
        if kind.tags:
            others = creatures.shares_tag(kind, self.species)
            say(self.kind_common.about, f"Also changes {named(others, self.beside(kind))}." if others else "")
            self.kind_common.show_value(creatures.common(kind, self.rules))
            self.kind_common.setEnabled(self.can_edit)
            return
        sources = creatures.comes_with(kind, self.species)
        self.source_kind = sources[0] if len(sources) == 1 else None
        say(self.kind_with.about,
            f"Some {named(sources, self.beside(kind))} turn into this one. More of them means more of these."
            if sources
            else PLACED_NUMBER if kind.placed else NOT_ALONE)
        if self.source_kind:
            self.kind_source.setText(self.kind_source.fontMetrics().elidedText(
                f"Open {self.source_kind.name}", Qt.TextElideMode.ElideRight, 200))
        set_shown(self.kind_source, self.source_kind is not None)

    def open_source(self):
        kind = self.source_kind
        if kind is not None:
            self.show_page(self.owners[kind.key], kind.key)

    # Choosing ------------------------------------------------------------------------------------
    def apply_changes(self):
        """The world's rules with the choices made here; choices that are what is saved anyway are forgotten."""
        self.rules = creature_rules.read(creature_rules.write(self.text, self.changes))

    def take(self, changes):
        """What was chosen, also while a save is on its way: then it waits for the next one."""
        changes = {(key, name): value for (key, name), value in changes.items() if fits(key, name)}
        if not self.may_choose or not changes:
            return
        before = dict(self.changes)
        self.changes.update(changes)
        try:
            self.apply_changes()
        except TooLong as error:
            self.changes = before
            self.apply_changes()
            self.toast("That’s too many", str(error), "error")
        self.chosen = creatures.choices(self.rules, self.saved_rules, tagged=self.tagged)
        touched = {self.owners.get(one) for key, name in changes for one in (
            self.tagged.get(name.casefold(), ()) if key == COMMON else (name.casefold(),))} - {None}
        items = [self.by_key[key] for key in touched]
        self.mark(items)
        for item in items:
            self.list.set_row(self.row(item, self.kinds_of(item)))
        if self.open_species is not None:
            self.show_species()
        if self.open_kind is not None:
            self.show_kind()
        self.show_changes()

    def switch_species(self, key, index):
        item = self.by_key[key]
        shown = self.kinds_of(item)
        kinds = shown if index == WHOLE else self.sides(item, shown)[index]
        self.take(creatures.switch(kinds, self.rules, creatures.state(kinds, self.rules) != creatures.ON))

    def switch_kind(self, key, _index):
        kind = next(kind for kind in self.by_key[self.open_species].kinds if kind.key == key)
        self.take(creatures.switch((kind,), self.rules, creatures.state((kind,), self.rules) != creatures.ON))

    def switch_group(self, name):
        """All the kinds under one heading of the open animal's page."""
        shown = {row.key for row in self.kinds.rows if row.group == name}
        kinds = [kind for kind in self.by_key[self.open_species].kinds if kind.key in shown]
        self.take(creatures.switch(kinds, self.rules, creatures.state(kinds, self.rules) != creatures.ON))

    def switch_shown(self, on):
        """The kinds the list shows; with one mod chosen, only that mod's. A class that no file here describes could
        be a boss: it is switched only by itself."""
        source = self.source.currentData()
        kinds = [kind for _item, shown in self.picked() for kind in shown
                 if (kind.mod != creatures.UNKNOWN if source is None else kind.mod == source)]
        self.take(creatures.switch(kinds, self.rules, on))

    def set_common(self, value):
        self.take(creatures.set_common(self.one_kind(), value))

    def set_damage(self, value):
        self.take(creatures.set_damage(self.one_kind(), self.rules, value))

    def set_tameable(self):
        self.take(creatures.set_tamed(self.one_kind(), self.rules, self.kind_tame.isChecked()))

    def set_amount(self, _key, value):
        self.amount_edit = value
        self.show_changes()

    # Saving --------------------------------------------------------------------------------------
    def kind_differs(self, kind):
        now, then = self.rules, self.saved_rules
        return kind.about(self.chosen) and any(
            (one.key in now.off) != (one.key in then.off) or now.deals.get(one.key) != then.deals.get(one.key)
            or (one.key in now.untameable) != (one.key in then.untameable) for one in kind.classes) or now.common != then.common and any(
            now.common.get(tag.casefold()) != then.common.get(tag.casefold()) for tag in kind.tags)

    def differs(self, item):
        return any(self.kind_differs(kind) for kind in item.kinds)

    def mark(self, items):
        for item in items:
            (self.marked.add if self.differs(item) else self.marked.discard)(item.key)

    def changed_words(self):
        self.marked &= self.by_key.keys()
        count = len(self.marked)
        parts = [f"{many(count)} species changed"] if count else []
        if self.amount_edit is not None:
            parts.append("number of creatures changed")
        if not parts and self.rules != self.saved_rules:   # a choice about a creature that isn't read (yet)
            parts.append("creatures changed")
        words = ", ".join(parts)
        return words[:1].upper() + words[1:]

    def show_changes(self):
        words = self.changed_words()
        changed = bool(words)
        self.note.setText(words)
        self.confirm_button.setEnabled(changed and self.can_edit and not self.saving)
        self.confirm_button.setText("Saving…" if self.saving else "Save changes")
        set_shown(self.discard, changed)
        set_shown(self.cancel_button, not changed)   # the × closes too, and asks
        self.discard.setEnabled(not self.saving)
        set_shown(self.confirm_button, self.can_edit)
        set_shown(self.respawn_box, changed and self.respawn is not None)

    def reject(self):
        """Close, or Esc: choices that aren't saved, or on their way, are only dropped once you say so."""
        waiting = self.changed_words() and self.sent != (self.changes, self.amount_edit)
        if waiting and self.can_edit and not confirm(
                self, "Close without saving?", f"{self.changed_words()}. These choices would be lost.",
                "Close without saving"):
            return
        super().reject()

    def discard_changes(self):
        self.changes, self.amount_edit = {}, None
        self.apply_changes()
        self.build_amount()
        self.show_all()

    def save_changes(self):
        if self.saving or not self.can_edit or not self.changed_words():
            return
        if not self.stores():                        # the lines would be left out on their way
            self.toast("Creatures weren’t saved", CANT_STORE, "error")
            return
        text = creature_rules.write(self.text, self.changes)
        body = {"worldId": self.world_id, "expectedRevision": self.revision, GAME_INI: text}
        settings = {}
        if self.amount_edit is not None:
            settings[AMOUNT] = None if self.amount_edit is REMOVED else self.amount_edit
        if self.old_tame:
            settings[UNTAMEABLE] = None
        if settings:
            body["settings"] = settings
        self.saving, self.sent = True, (dict(self.changes), self.amount_edit)
        respawns = self.respawn is not None and self.respawn_box.isChecked()
        self.show_changes()
        if not self.call("worlds/update", body, lambda reply, error, code=None: self.save_answered(
                text, respawns, reply, error, code), "save this world’s creatures"):
            self.saving, self.sent = False, None
            self.toast("Creatures weren’t saved", NOT_CONNECTED, "error")
            self.show_changes()

    def save_answered(self, text, respawns, reply, error, code):
        """What the save came to. The sheet may be closed by now: the player still hears about it."""
        (changes, amount), self.saving, self.sent = self.sent, False, None
        here = shiboken6.isValid(self) and not self.isHidden()
        if error:
            stale = code == "stale_revision"
            self.toast("Creatures weren’t saved", (STALE if here else STALE_CLOSED) if stale else
                       READ_ONLY if code == "forbidden" else error, "error")
            if here:
                if stale:
                    self.load()                      # the newest version, with the choices made here on top
                self.show_changes()
            return
        if respawns:
            self.respawn(True)
        self.toast("Creatures saved", APPLIES + (" Wild creatures respawn then." if respawns else ""), "success")
        self.saved()
        if not here:
            return
        # what was chosen while the save was on its way is still to be saved
        self.text, self.saved_rules, self.old_tame = text, creature_rules.read(text), False
        self.changes = {what: value for what, value in self.changes.items()
                        if what not in changes or changes[what] != value}
        self.apply_changes()
        if amount is not None:
            self.amount = None if amount is REMOVED else amount
            if self.amount_edit == amount:
                self.amount_edit = None
            self.build_amount()
        self.show_all()
        self.revision = reply.get("revision") if isinstance(reply, dict) else None
        if type(self.revision) is not int:
            self.load()
