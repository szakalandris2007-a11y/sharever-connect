"""All of a world's ARK settings in three views (0.5.6): Simple, the few that decide how a world feels, in plain
words; All, every setting in twelve foldable categories; Changed, only what isn't the game's own. The search above
them always looks through every setting.

A world's Settings tab, New world and a settings profile all show this one board (``WorldSettingsTab`` and
``SettingsEditor`` add where the values come from and where they go). A Simple row and the full row of the same
setting are two looks at one value: what one changes the other shows at once.
"""

import time

import shiboken6
from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QBoxLayout, QGridLayout, QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from .. import level_lines
from ..ark_catalog import CATEGORIES, catalog, typed_value
from ..components import (COLORS, FOLD_INSET, Column, FoldCard, IconTile, Reveal, Toggle, button, card, divider, label,
                          settle_page, slide_in)
from ..painting import ends_painters
from ..simple_settings import GROUPS, PACES, pace_of, pace_values
from ..theme import TabStrip
from .settings_editor import (BOX_WIDTH, CATEGORY_ICONS, ENGRAM_CATEGORY, HIGHLIGHT_MS, LEFT_OUT,
                              REMOVED, NOT_SAVED, SEARCH_DELAY_MS, SEARCH_LIMIT, EditRow, EngramRow,
                              NumberBox, SettingEditRow, ValueSlider, dim_rows, engram_matches, named_settings, reveal,
                              search_settings, set_toggle, start_value)

SIMPLE, ALL, CHANGED = "simple", "all", "changed"
NOTHING_FOUND = "Nothing matches that."
NOTHING_CHANGED = "Everything is as ARK has it."
RARELY = "Rarely needed"
STACK_HEAD = 640     # narrower than this, the three views go under the search
SIDE = 20            # a card's rows start this far in
NEXT_MS = 6          # between two of those
SLICE_S = 0.004      # how long the Simple view's cards are built at a time, besides the row under way
PICTURE = 34         # a Simple row's picture, and the room its words leave for it
PICTURE_ROOM = PICTURE + 14
TILE_SWITCH = 46
TILE_LEAST, TILE_GAP, MOST_TILES = 330, 10, 3   # the switches' tiles, side by side


class Bars(QWidget):
    """Three bars, ``filled`` of them lit: how fast a pace is, seen at a glance."""

    def __init__(self, filled):
        super().__init__()
        self.filled = filled
        self.setFixedSize(QSize(30, 28))

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(3):
            painter.setBrush(QColor(COLORS["accentHighlight" if index < self.filled else "border"]))
            height = 10 + 9 * index
            painter.drawRoundedRect(QRectF(index * 11, self.height() - height, 7, height), 2.5, 2.5)
        painter.end()


class PaceCard(QWidget):
    """One pace to start from: bars and its name. A click sets the four Pace rows."""

    def __init__(self, index, action):
        super().__init__()
        name, _values = PACES[index]
        self.action = action
        self.setObjectName("paceCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(name)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 14, 16, 14)
        row.setSpacing(14)
        row.addWidget(Bars(index + 1), 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(label(name, "row-heading"), 1)
        self.chosen = None
        self.choose(False)

    def choose(self, on):
        if on != self.chosen:
            self.chosen = on
            self.setProperty("chosen", on)
            self.style().unpolish(self)
            self.style().polish(self)
            self.setAccessibleDescription("Chosen" if on else "")

    def mousePressEvent(self, event):   # noqa: N802
        self._pressed = event.button() == Qt.MouseButton.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):   # noqa: N802
        pressed, self._pressed = getattr(self, "_pressed", False), False
        if pressed and self.rect().contains(event.position().toPoint()):
            self.action()
        event.accept()


class SimpleRow(EditRow):
    """One of simple_settings' rows: its name with a "?" (which also says what its value means in the game) and the
    control. It may stand for several ARK settings. ``moved`` carries {key: stored value, or None for the game's own}."""

    moved = Signal(object)

    def __init__(self, row, catalog_, parent=None):
        super().__init__(row.label, row.tip(None), parent)
        self.row, self.catalog = row, catalog_
        self.outer.setContentsMargins(SIDE + PICTURE_ROOM, 12, SIDE, 12)
        self.setObjectName("simpleRow")
        self.picture = IconTile(row.icon, PICTURE)
        self.picture.setParent(self)
        self.picture.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.apart = self.under("Its parts are set one by one") if row.more else None
        if self.apart is not None:
            self.apart.hide()
        self.slider = self.box = self.toggle = self.spec = None
        self.value, self.together, self.default = None, True, True
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        if row.switch:
            line.addStretch(1)
            self.toggle = Toggle(row.label)
            self.toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.toggle.toggled.connect(self.take)
            line.addWidget(self.toggle)
        else:
            self.spec = row.spec()
            self.slider = ValueSlider(self.spec.to_position(row.normal))
            self.slider.setRange(*self.spec.positions())
            self.slider.setAccessibleName(f"{row.label} slider")
            self.slider.valueChanged.connect(self.slid)
            line.addWidget(self.slider, 1)
            self.box = NumberBox(bool(row.step), row.normal)
            self.box.setAccessibleName(row.label)
            self.box.setFixedWidth(BOX_WIDTH // 2)
            self.box.setPlaceholderText(f"{row.normal:g}")
            self.box.valueChanged.connect(self.take)
            line.addWidget(self.box)
            self.box.set_unit(row.unit)
        self.stack.addWidget(holder)
        self.mark.setText(NOT_SAVED)
        self.mark.setToolTip("Waits for Save changes")
        self.mark.hide()
        self.reset.hide()

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        left = self.outer.contentsMargins().left() - PICTURE_ROOM
        middle = self.height() / 2 if self.line.direction() == QBoxLayout.Direction.LeftToRight \
            else self.outer.contentsMargins().top() + PICTURE / 2   # beside the words, not the slider under them
        self.picture.move(left, round(middle - PICTURE / 2))

    def show_values(self, values, waiting):
        """The row as ``values`` {key: stored value} have it; ``waiting``: one of them isn't saved yet."""
        self.value, self.together = self.row.read(values)
        self.default = all(value_is_default(self.catalog.setting(key), values.get(key)) for key in self.row.keys)
        self.show_state()
        self.problem.hide()
        if self.toggle is not None:
            set_toggle(self.toggle, self.value)
        else:
            spec = self.row.spec(self.value)
            if spec != self.spec:
                self.spec = spec
                blocked = self.slider.blockSignals(True)
                self.slider.setRange(*spec.positions())
                self.slider.mark = spec.to_position(self.row.normal)
                self.slider.blockSignals(blocked)
            if self.box.value() != self.value or self.box.is_empty() != (self.value is None):
                self.box.set_silently(self.value)
            self.place_slider()
        self.say()
        if self.mark.isHidden() == waiting:
            self.mark.setVisible(waiting)
            self.refit()
        self.show_reset()

    def show_state(self):
        """A tile looks on or off."""

    def show_reset(self):
        self.reset.setVisible(not self.default)
        self.reset.setToolTip(self.DEFAULT)

    def place_slider(self):
        position = self.spec.to_position(self.row.normal if self.value is None else float(self.value))
        if not self.slider.isSliderDown() and self.slider.value() != position:
            blocked = self.slider.blockSignals(True)
            self.slider.setValue(position)
            self.slider.blockSignals(blocked)
        self.slider.update()

    def say(self):
        """What the "?" says about the value it has now."""
        if self.why is not None:
            self.name.set_tip(self.row.tip(self.value) if self.together else self.row.why)
        if self.apart is not None and self.apart.isHidden() != self.together:
            self.apart.setVisible(not self.together)
            self.refit()

    def slid(self, position):
        value = self.spec.to_value(position, bool(self.row.step))
        if self.box.is_empty() or self.spec.to_position(float(self.box.value())) != position:
            self.box.set_silently(value)
            self.take(value)

    def take(self, value):
        if value is None:
            self.moved.emit(dict.fromkeys(self.row.keys))
            return
        try:
            if not self.row.switch and value <= 0:
                raise ValueError("Keep it above 0.")
            stored = {key: typed_value(self.catalog.setting(key), number)
                      for key, number in self.row.write(value).items()}
        except ValueError as reason:
            self.problem.setText(str(reason))
            self.problem.show()
            return
        self.moved.emit(stored)

    def put_back(self):
        self.moved.emit(dict.fromkeys(self.row.keys))


class SwitchTile(SimpleRow):
    """A switch as a tile: its picture, name and what it means now. A click anywhere on it turns it."""

    def __init__(self, row, catalog_, parent=None):
        super().__init__(row, catalog_, parent)
        self.outer.setContentsMargins(14 + PICTURE_ROOM, 10, 14, 10)
        self.setObjectName("switchTile")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.controls.removeWidget(self.reset)   # the switch itself is the way back
        self.reset.setParent(self)
        self.reset.hide()
        self.on = None
        self._pressed = False

    def flat(self):
        """A row like those above it, for the only switch of a card."""
        self.outer.setContentsMargins(SIDE + PICTURE_ROOM, 12, SIDE, 12)
        self.setObjectName("switchRow")
        return self

    def fit_column(self, width):
        self.column.setFixedWidth(TILE_SWITCH)

    def set_editable(self, on):
        super().set_editable(on)
        self.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor)

    def show_state(self):
        if self.value != self.on:
            self.on = self.value
            self.setProperty("on", bool(self.on))
            self.style().unpolish(self)
            self.style().polish(self)

    def show_reset(self):
        """None: the switch itself is the way back."""

    def mousePressEvent(self, event):   # noqa: N802
        self._pressed = event.button() == Qt.MouseButton.LeftButton and self.column.isEnabled()
        event.accept()

    def mouseReleaseEvent(self, event):   # noqa: N802
        pressed, self._pressed = self._pressed, False
        if pressed and self.rect().contains(event.position().toPoint()):
            self.toggle.toggle()
        event.accept()


class Tiles(QWidget):
    """Tiles in as many equal columns as fit; one marked ``whole`` takes a line of its own."""

    def __init__(self, tiles, most=MOST_TILES):
        super().__init__()
        self.tiles, self.most = list(tiles), most
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(SIDE, 8, SIDE, 14)
        self.grid.setSpacing(TILE_GAP)
        self.columns = 0
        self.place(2)

    def place(self, columns):
        if columns == self.columns:
            return
        for tile in self.tiles:
            self.grid.removeWidget(tile)
        for column in range(max(columns, self.columns)):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)
        self.columns = columns
        line = column = 0
        for tile in self.tiles:
            if tile.row.whole:
                self.grid.addWidget(tile, line, 0, 1, columns)
                line += 1
                continue
            self.grid.addWidget(tile, line, column)
            line, column = (line + 1, 0) if column == columns - 1 else (line, column + 1)
        self.fit(self.width())

    def fit(self, width):
        """Each tile's words at the width it is about to get, so the lines' heights are right at once."""
        room = width - 2 * SIDE
        each = (room - TILE_GAP * (self.columns - 1)) // self.columns
        for tile in self.tiles:
            tile.fit_width(room if tile.row.whole else each)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        room = self.width() - 2 * SIDE
        count = sum(not tile.row.whole for tile in self.tiles)
        columns = max(1, min(self.most, count, (room + TILE_GAP) // (TILE_LEAST + TILE_GAP)))
        if columns > 2 and count % columns == 1:
            columns -= 1   # two and two, not one left alone under three
        if columns != self.columns:
            self.place(columns)
        else:
            self.fit(self.width())


def value_is_default(setting, value):
    """Whether ``value`` (None: not set) is what the game does anyway."""
    if value is None or value is REMOVED:
        return True
    try:
        default = typed_value(setting, setting.default) if setting.default is not None else None
    except ValueError:
        default = None
    if default is None and setting.key.startswith("PerLevelStatsMultiplier"):
        default = 1.0   # the catalog leaves it blank
    return default is not None and value == default


class SettingsBoard(QWidget):
    """The three views and the search. A subclass gives ``settings()``, holds ``base`` (saved or starting values)
    and ``edits`` (changes to them), and hears of every change in ``after_take``."""

    PACE_CARDS = True

    def __init__(self):
        super().__init__()
        self.catalog = catalog()
        self.base, self.edits, self.rows = {}, {}, {}
        self.map_id = self.removal = self.engram_row = None
        self.can_edit = True
        self.simple_made, self.pace_cards, self.folds = [], [], {}
        self.to_make = []   # the Simple view's cards that wait for their turn
        self.making = None   # the card under way (card_in_steps)
        self.view = SIMPLE

    def make_board(self, column):
        """The search with the three views beside it, then the view."""
        self.head = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.head.setSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search all settings")
        self.search.setAccessibleName("Search all settings")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(42)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(SEARCH_DELAY_MS)
        self.timer.timeout.connect(self.show_search)
        self.search.textChanged.connect(lambda _text: self.timer.start())
        self.views = TabStrip()
        for key, text in ((SIMPLE, "Simple"), (ALL, "All"), (CHANGED, "Changed")):
            self.views.add(key, text, lambda k=key: self.show_view(k))
        self.views.select(SIMPLE, animate=False)
        self.head.addWidget(self.search, 1)
        self.place_views()
        self.head_holder = QWidget()
        self.head_holder.setLayout(self.head)
        self.head.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.head_holder)
        self.body = QWidget()   # what the views change; it slides, the search and the tabs stay
        column.addWidget(self.body)
        inside = QVBoxLayout(self.body)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(12)
        # What a search found, and Changed: rows on one card.
        self.found_note = label("", "small")
        self.found_note.hide()
        inside.addWidget(self.found_note)
        self.found, self.found_layout = card(spacing=0, margins=(SIDE, 4, SIDE, 4))
        self.found.hide()
        inside.addWidget(self.found)
        self.all_back = button("Put everything back to the game’s own", self.put_all_back, "secondary", "Refresh")
        self.all_back.hide()
        inside.addWidget(self.all_back, 0, Qt.AlignmentFlag.AlignLeft)
        self.simple = QWidget()
        self.simple_layout = Column(self.simple)
        self.simple_layout.setContentsMargins(0, 0, 0, 0)
        self.simple_layout.setSpacing(12)
        inside.addWidget(self.simple)
        self.folds_holder = QWidget()
        self.folds_layout = Column(self.folds_holder)
        self.folds_layout.setContentsMargins(0, 0, 0, 0)
        self.folds_layout.setSpacing(12)
        self.folds_holder.hide()
        inside.addWidget(self.folds_holder)

    def place_views(self):
        """The three views beside the search."""
        self.head_tools = QHBoxLayout()
        self.head_tools.setSpacing(12)
        self.head_tools.addWidget(self.views)
        self.head_tools.addStretch(1)
        self.head.addLayout(self.head_tools)

    def groups(self):
        """The Simple view's cards in order: (title, rows)."""
        return GROUPS

    def more_rows(self, title):
        """Rows a subclass puts first on a card of the Simple view."""
        return ()

    def last_rows(self, title):
        """Rows a subclass puts last on a card of the Simple view."""
        return ()

    def found_first(self, needle):
        """Rows of a subclass that a search finds besides ARK's settings."""
        return []

    # Building ------------------------------------------------------------------------------------
    def build_board(self):
        """Everything anew: another world, map or starting point. Open categories stay open."""
        opened = [name for name, fold in self.folds.items() if fold[0].expanded]
        for row in self.rows.values():
            row.hide()
            row.deleteLater()
        self.rows = {}
        if self.engram_row is not None:
            self.engram_row.hide()
            self.engram_row.deleteLater()
            self.engram_row = None
        clear_layout(self.found_layout)
        clear_layout(self.folds_layout)
        clear_layout(self.simple_layout)
        self.simple_layout.addStretch(1)   # the first card keeps its own height while the others are on their way
        self.folds, self.filling, self.simple_made, self.pace_cards = {}, None, [], []
        self.build_simple()
        settings = self.settings()
        for name in CATEGORIES:
            count = sum(1 for item in settings if item.category == name) + (name == ENGRAM_CATEGORY)
            if not count:
                continue
            fold = FoldCard(CATEGORY_ICONS[name], name, f"{count} settings" if count > 1 else "1 setting", body_margins=(FOLD_INSET + 16, 0, 20, 12))
            fold.header.setAccessibleName(f"{name}, {count} settings")
            fold.toggled.connect(lambda opened, n=name: opened and self.fill_category(n))
            self.folds_layout.addWidget(fold)
            self.folds[name] = [fold, fold.rows_layout, False]
            if name in opened:
                fold.set_expanded(True, animate=False)
        self.show_counts()
        if self.view == CHANGED or self.search.text().strip():
            self.show_search()
        elif self.view == ALL:
            self.prebuild()

    def build_simple(self):
        """The Simple view: one card per group, the paces above theirs. The first card shows at once and the others
        come in turns of about SLICE_S, each card shown when it is whole (all 40 rows in one turn held the first
        picture back by 150 ms, and a card in one turn held everything else for 27, 0.5.6)."""
        usable = {item.key for item in self.settings()}
        groups = [(title, [row for row in rows if all(key in usable for key in row.keys)])
                  for title, rows in self.groups()]
        self.to_make, self.making = [(title, rows) for title, rows in groups if rows], None
        waiting = self.to_make

        def later():
            if self.making or waiting:   # after the last picture: Qt lays the page out and paints in between
                QTimer.singleShot(NEXT_MS, self, lambda: when_idle(("simple cards", id(self)), step))

        def step():
            if self.to_make is waiting and shiboken6.isValid(self):
                until = time.perf_counter() + SLICE_S
                while (self.making or waiting) and time.perf_counter() < until:
                    self.make_more()
                    if self.making is None:   # a card went on the page: laying it out is this turn's other half
                        break
                later()

        from ..frame_clock import when_idle
        if waiting:
            self.make_more()
            while self.making:
                self.make_more()
            later()

    def make_more(self):
        """One more row of the card under way, or of the next one."""
        self.making = self.making or self.card_in_steps(*self.to_make.pop(0))
        if next(self.making, None) is None:
            self.making = None

    def finish_simple(self):
        """Every card of the Simple view there now."""
        while self.making or self.to_make:
            self.make_more()

    @property
    def simple_rows(self):
        """Every row of the Simple view: whoever looks for one doesn't wait for its card's turn."""
        self.finish_simple()
        return self.simple_made

    def card_in_steps(self, title, rows):
        """Build the card of a group: yields after each row, and puts the card on the page when it is whole."""
        known = len(self.simple_made)
        frame, layout = card(spacing=0, margins=(0, 0, 0, 4))
        head = label(title, "row-heading")
        head.setContentsMargins(SIDE, 16, SIDE, 6)
        layout.addWidget(head)
        for row in self.more_rows(title):
            layout.addWidget(row)
            layout.addWidget(divider())
        if title == "Pace" and self.PACE_CARDS:
            paces = QHBoxLayout()
            paces.setContentsMargins(SIDE, 6, SIDE, 8)
            paces.setSpacing(10)
            for index in range(len(PACES)):
                pace = PaceCard(index, lambda i=index: self.can_edit and self.write(pace_values(i)))
                self.pace_cards.append(pace)
                paces.addWidget(pace, 1)
            layout.addLayout(paces)
        switches = [row for row in rows if row.switch]
        for place, row in enumerate(row for row in rows if not row.switch):
            if place:
                layout.addWidget(divider())
            layout.addWidget(self.simple_row(row, frame))
            yield True
            if row.more:
                yield from self.add_parts(layout, row)
        tiles = []
        for row in switches:
            tiles.append(self.simple_row(row, frame))
            yield True
        if len(tiles) == 1 and len(rows) > 1:
            layout.addWidget(divider())
            layout.addWidget(tiles[0].flat())
        elif tiles:
            layout.addWidget(Tiles(tiles))
            yield True
        for row in self.last_rows(title):
            layout.addWidget(row)
        self.simple_layout.insertWidget(self.simple_layout.count() - 1, frame)
        self.show_simple(rows=self.simple_made[known:])

    def simple_row(self, row, parent):
        """``parent``: the card it is made for, so a card that is given up half-made takes its rows with it."""
        made = (SwitchTile if row.switch else SimpleRow)(row, self.catalog, parent)
        made.moved.connect(self.write)
        made.set_editable(self.can_edit)
        self.simple_made.append(made)
        return made

    def add_parts(self, layout, row):
        """"Set each part yourself" under a row that stands for several settings."""
        body = QWidget()
        inside = Column(body)
        inside.setContentsMargins(SIDE, 0, 0, 0)
        inside.setSpacing(0)
        for place, part in enumerate(row.more):
            if place:
                inside.addWidget(divider())
            inside.addWidget(self.simple_row(part, body))
            yield True
        line = QHBoxLayout()
        line.setContentsMargins(SIDE, 0, SIDE, 10)
        opener = button("Set each part yourself", None, "link")
        line.addWidget(opener)
        line.addStretch(1)
        layout.addLayout(line)
        layout.addWidget(body)
        reveal = Reveal.of(body)
        reveal.set_open(False, animate=False)

        def turn():
            reveal.set_open(not reveal.target)
            opener.setText("Hide the parts" if reveal.target else "Set each part yourself")

        opener.clicked.connect(turn)
        self.parts_opener = opener

    def row(self, setting):
        """The full row of ``setting``, built once."""
        row = self.rows.get(setting.key)
        if row is None:
            row = SettingEditRow(setting, start_value(setting, self.base), self.edits.get(setting.key), self,
                                 unset=setting.key not in self.base, removal=self.removal)
            row.hide()
            row.edited.connect(self.take)
            row.set_editable(self.can_edit)
            self.row_made(row)
            self.rows[setting.key] = row
        return row

    def row_made(self, row):
        """A subclass's own wiring for a new row."""

    def engram_editor(self):
        """Engram points per level: a row of its own, built once."""
        if self.engram_row is None:
            row = self.engram_row = EngramRow(*self.engram_points(), self)
            row.hide()
            row.edited.connect(self.take_engram)
            self.engram_made(row)
        return self.engram_row

    def engram_made(self, row):
        """A subclass's own wiring for the engram row."""

    filling = None   # the category whose rows are on their way into their fold (fill_in_steps)

    def prebuild(self):
        """Every category's rows are made and put into their folds ahead, a few milliseconds at a time while nothing
        moves: a click then only opens. (Made ahead but put in on the click, the 60 rows of Server held the first
        picture back for 145 ms on the owner's PC, 0.5.6.)"""
        from ..frame_clock import when_hands_off
        generation = self._generation = getattr(self, "_generation", 0) + 1

        def step():
            if (generation != self._generation or not shiboken6.isValid(self) or self.view != ALL
                    or self.search.text().strip() or self.picked):   # a list has its rows: show_search goes on after it
                return
            until = time.perf_counter() + SLICE_S
            while self.fill_more():
                if time.perf_counter() >= until:
                    return later()

        def later():
            QTimer.singleShot(0, lambda: when_hands_off(("settings prebuild", id(self)), step))

        later()

    def fill_more(self):
        """One more row made, or put in its place. False when every category has its rows."""
        if self.filling is None:
            name = next((name for name, fold in self.folds.items() if not fold[2]), None)
            if name is None:
                return False
            self.filling = self.fill_in_steps(name)
        if next(self.filling, None) is None:
            self.filling = None
        return True

    def fill_in_steps(self, name):
        """A category's rows into its fold: yields after each. Rows that are in their place already stay there."""
        fold = self.folds[name]
        for item in self.settings():
            if item.category == name and item.key not in self.rows:
                self.row(item)
                yield True
        body, layout = fold[0].body, fold[1]
        for place, widget in enumerate(self.category_rows(name), 1):   # under the fold's own first line
            if layout.indexOf(widget) == place:
                continue
            widget.fit_width(self.category_width(fold))   # its heights for this width before the fold measures it
            layout.insertWidget(place, widget)
            widget.setVisible(True)
            for part in widget.findChildren(QWidget):   # its look too, or it comes with the first picture
                part.ensurePolished()
            yield True
        fold[2] = True

    def category_width(self, fold):
        margins, body = fold[1].contentsMargins(), fold[0].body
        return ((body.width() if body.width() > 100 else self.folds_holder.width()) - margins.left() - margins.right())

    # The views -----------------------------------------------------------------------------------
    def show_view(self, key):
        """Simple, All or Changed. A search ends with it."""
        same = key == self.view and not self.search.text().strip() and not self.picked
        self.picked = ()
        order = (SIMPLE, ALL, CHANGED)
        way = order.index(key) - order.index(self.view)
        self.view = key
        self.views.select(key)
        if self.search.text():
            blocked = self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(blocked)
        self.timer.stop()
        if not same:
            self.show_search()
            slide_in(self.body, (way > 0) - (way < 0))

    def fill_category(self, name):
        """What is still missing in a category that opens now."""
        fold = self.folds.get(name)
        if fold is None or fold[2]:
            return
        for _ in self.fill_in_steps(name):
            pass

    def category_rows(self, name):
        """A category's rows in order: the usual ones, then those few people ever touch."""
        mine = [item for item in self.settings() if item.category == name]
        rows = [self.row(item) for item in mine if item.tier != "advanced"]
        if name == ENGRAM_CATEGORY:
            rows.append(self.engram_editor())
        rare = [self.row(item) for item in mine if item.tier == "advanced"]
        for row in rows + rare:
            row.setProperty("rare", row in rare)
        if rare and rows:
            rows.append(self.rarely(name))
        return rows + rare

    def rarely(self, name):
        """The small heading over a category's rarely needed settings, kept with its fold."""
        kept = self.__dict__.setdefault("_rarely", {})
        line = kept.get(name)
        if line is None or not shiboken6.isValid(line):
            line = kept[name] = RareHeading()
        return line

    picked = ()   # the settings Mod Doctor's Open setting named: a list of their own until something else is asked

    def highlight_settings(self, keys):
        """Mod Doctor's Open setting: the settings ``keys`` name as a list of their own, lit for a moment, the page
        scrolled to the first. Nothing changes. One this board doesn't have (not in the catalog, or not on this map)
        leaves the view as it is, with a line saying so. Returns the keys it lit."""
        found = named_settings(self.settings(), keys)
        if self.search.text():
            blocked = self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(blocked)
        self.timer.stop()
        self.picked = tuple(item.key for item in found)
        self.show_search()
        for row in self.rows.values():
            row.set_highlight(row.setting.key in self.picked)
        if not found:
            if keys:
                from ..mods_ai import NOT_IN_EDITOR
                self.found_note.setText(NOT_IN_EDITOR)
                self.found_note.show()
            QTimer.singleShot(0, self, lambda: reveal(self, 24))
            return ()
        lit = [self.rows[key] for key in self.picked]
        QTimer.singleShot(0, self, lambda: reveal(lit[0]))
        QTimer.singleShot(HIGHLIGHT_MS, self, lambda: dim_rows(lit))
        return self.picked

    def show_search(self):
        """What belongs on screen now: a search's matches, else the settings Mod Doctor named, else the view."""
        self.timer.stop()   # asked for now: not once more in a moment
        needle = self.search.text().strip()
        if needle:
            self.picked = ()
        picked = named_settings(self.settings(), self.picked)
        listing = bool(needle) or bool(picked) or self.view == CHANGED
        # The rows of the list before leave first (they stayed on top of the new matches, 23 Dec); then the rows
        # go back to their own categories, those built.
        while self.found_layout.count():
            row = self.found_layout.takeAt(0).widget()
            if row is not None:
                row.hide()
        if not listing and self.view == ALL:
            for name, fold in self.folds.items():
                if fold[2]:
                    for row in self.category_rows(name):
                        if row.parentWidget() is not fold[0].body:
                            for again in self.category_rows(name):   # its place is among the others
                                fold[1].addWidget(again)
                                again.show()
                            break
            self.prebuild()
        self.simple.setVisible(not listing and self.view == SIMPLE)
        self.folds_holder.setVisible(not listing and self.view == ALL)
        self.views.select(None if needle or picked else self.view, animate=False)
        self.all_back.hide()
        if not listing:
            self.found.hide()
            self.found_note.hide()
            return
        first = self.found_first(needle) if needle else []
        if needle:
            found = search_settings(self.settings(), needle)
            engram, most = engram_matches(needle), SEARCH_LIMIT
        elif picked:
            found, engram, most = picked, False, len(picked)
        else:
            found, engram, most = self.changed_settings(), bool(self.engram_now()), len(self.settings())
        count = len(first) + len(found) + engram
        self.found.hide()   # filled while hidden: each row shown in a visible list lays out every row before it
        width = self.width() - 2 * SIDE
        rows = [self.row(setting) for setting in found[:most]] + ([self.engram_editor()] if engram else [])
        for row in first + rows:
            if row not in first:
                row.fit_width(width)
            self.found_layout.addWidget(row)
            row.show()
        self.found.setVisible(bool(first or rows))
        self.found_note.setText((NOTHING_FOUND if needle else NOTHING_CHANGED) if not count else
                                f"{count} {'match' if needle else 'changed setting'}"
                                f"{'' if count == 1 else 'es' if needle else 's'}"
                                + (f", the first {most} shown" if len(found) > most else ""))
        if picked:
            self.found_note.setText("Only this setting" if count == 1 else f"Only these {count} settings")
        self.found_note.setVisible(bool(needle or picked) or not count)
        self.all_back.setVisible(not (needle or picked) and bool(count) and self.can_edit)
        if self.isVisible():
            settle_page(self.found)   # the rows' heights are right in their first frame

    def leave_search(self):
        """True when there was a search, or Mod Doctor's list, to leave (the mouse's back button, Esc); after a
        search, the function that searches the same again (page_trail)."""
        words = self.search.text()
        if not words.strip() and not self.picked:
            return False
        self.picked = ()
        self.search_for("")
        return (lambda: not self.search.text() and self.search_for(words)) if words.strip() else True

    def search_for(self, words):
        self.search.setText(words)
        self.timer.stop()
        self.show_search()
        return True

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        narrow = event.size().width() < STACK_HEAD
        direction = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        if hasattr(self, "head") and self.head.direction() != direction:
            self.head.setDirection(direction)

    # Values --------------------------------------------------------------------------------------
    def values(self):
        """{key: value} as the board shows them: what is saved with the changes over it."""
        found = {**self.base, **self.edits}
        return {key: value for key, value in found.items() if value is not REMOVED and value is not None}

    def changed_settings(self):
        """The settings that aren't the game's own, in the categories' order."""
        values = self.values()
        return [item for item in self.settings()
                if item.key in self.edits or not value_is_default(item, values.get(item.key))]

    def engram_points(self):
        """(where engram points per level start, the change waiting or None)."""
        return (), None

    def engram_now(self):
        start, edit = self.engram_points()
        return start if edit is None else edit

    def write(self, values):
        """A Simple row, a pace or "put everything back" sets {key: stored value, or None for the game's own}."""
        if not self.can_edit:
            return self.resync()
        edits = {}
        for key, value in values.items():
            setting = self.catalog.setting(key)
            start = start_value(setting, self.base)
            if value is None:
                if key not in self.base:
                    edits[key] = None
                elif self.removal == "send":
                    edits[key] = REMOVED
                else:   # nothing can be taken away here: the game's own value goes in its place
                    edits[key] = None if start == default_of(setting) else default_of(setting)
            else:
                edits[key] = None if value == start else value
        self.take_all(edits)

    def take(self, key, value):
        """A full row's change: the value, or None for back where it started."""
        self.take_all({key: value}, told=key)

    def take_all(self, edits, told=None):
        for key, value in edits.items():
            if value is None:
                self.edits.pop(key, None)
            else:
                self.edits[key] = value
            if key != told and key in self.rows:
                self.rows[key].show_current(self.edits.get(key))
        self.show_simple(set(edits))
        self.show_counts()
        self.after_take()

    def after_take(self):
        """A subclass passes the changes on."""

    def take_engram(self, points):
        """A subclass keeps the engram points per level."""

    def show_simple(self, keys=None, rows=None):
        """The Simple rows (``rows``, or those of ``keys``) and the paces as the values are now."""
        values = self.values()
        for row in self.simple_made if rows is None else rows:
            if keys is None or keys.intersection(row.row.keys):
                row.show_values(values, any(key in self.edits for key in row.row.keys) and self.removal is not None)
        if self.pace_cards:
            chosen = pace_of(values)
            for index, pace in enumerate(self.pace_cards):
                pace.choose(index == chosen)

    def resync(self):
        """Every row as ``base`` and ``edits`` are now, in place: saving or discarding never folds a category or
        moves the page."""
        for key, row in self.rows.items():
            row.show_current(self.edits.get(key), start_value(row.setting, self.base), key not in self.base,
                             self.removal)
        if self.engram_row is not None:
            start, edit = self.engram_points()
            self.engram_row.start = list(start)
            self.engram_row.show_points(list(start if edit is None else edit))
        self.show_simple()
        self.show_counts()

    def show_counts(self):
        """How many settings aren't the game's own, on the view that lists them."""
        count = len(self.changed_settings()) + bool(self.engram_now())
        self.views.rename(CHANGED, f"Changed · {count}" if count else "Changed")

    def put_all_back(self):
        """Every changed setting back to the game's own; on a world it waits for Save changes like any change."""
        self.write({item.key: None for item in self.changed_settings()})
        if self.engram_now():
            self.take_engram([])
            if self.engram_row is not None:
                self.engram_row.show_points([])
        self.show_search()


def clear_layout(layout):
    """Everything out of ``layout``; the widgets go once Qt is idle."""
    while layout.count():
        item = layout.takeAt(0)
        widget, inner = item.widget(), item.layout()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        elif inner is not None:
            clear_layout(inner)


class RareHeading(QWidget):
    """"Rarely needed", over a category's last rows."""

    def __init__(self):
        super().__init__()
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 22, 0, 6)
        line.addWidget(label(RARELY, "group"))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def fit_width(self, _width):
        """A row's own name for it: one line at any width."""


def default_of(setting):
    try:
        return typed_value(setting, setting.default) if setting.default is not None else None
    except ValueError:
        return None


class SettingsEditor(SettingsBoard):
    """The board under New world and in a settings profile, for one map, starting from ``base`` (the play style's
    values, or a profile's saved ones). ``removal``: what emptying a field with a start value does
    (SettingEditRow's): "send" where the owner can take a line away, so ``changed`` then carries REMOVED."""

    changed = Signal(dict)   # {key: typed value} where the player moved away from the start
    engram_changed = Signal(object)   # engram points per level ([] for the game's default): raw lines, not a setting

    def __init__(self, map_id=None, base=None, edits=None, engram=(), removal=None, paces=True, levels=False):
        """``levels``: whoever holds the board keeps level_lines' two numbers as Game.ini lines."""
        super().__init__()
        self.PACE_CARDS, self.levels = paces, levels
        self.map_id, self.removal = map_id, removal
        self.base, self.edits = dict(base or {}), dict(edits or {})
        self.engram = list(engram or ())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.make_board(outer)
        self.build_board()

    def settings(self):
        """The settings this map can use, less those with a switch of their own above the board."""
        return [item for item in self.catalog.form(self.map_id) if item.key not in LEFT_OUT] \
            + (list(level_lines.SETTINGS.values()) if self.levels else [])

    def open_category(self, name):
        """Straight to a category, open."""
        self.show_view(ALL)
        self.folds[name][0].set_expanded(True, animate=False)

    def set_map(self, map_id):
        """Another map: the settings only one map has come and go, the changes stay."""
        if map_id != self.map_id:
            self.map_id = map_id
            self.build_board()

    def back_one(self):
        """The mouse's back button or Esc: out of a search. True when there was one."""
        return self.leave_search()

    def keyPressEvent(self, event):   # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.back_one():
            return
        super().keyPressEvent(event)

    def engram_points(self):
        return (), self.engram or None

    def take_engram(self, points):
        self.engram = list(points)
        self.show_counts()
        self.engram_changed.emit(list(points))

    def after_take(self):
        self.changed.emit(dict(self.edits))

    def load(self, base, edits, map_id=None, engram=None):
        """A new start with ``edits`` already made (an imported profile, or Undo of one)."""
        self.restart(base, map_id, engram, edits)
        self.changed.emit(dict(self.edits))

    def restart(self, base, map_id=None, engram=None, edits=None):
        """A new starting point (another preset or map), its edits with it. The engram points per level stay as
        they are unless ``engram`` gives them (they are lines, not the preset's)."""
        other_map = map_id != self.map_id
        self.base, self.edits, self.map_id = dict(base or {}), dict(edits or {}), map_id
        if engram is not None:
            self.engram = list(engram)
        if other_map:
            self.build_board()
        else:
            self.resync()
            if self.view == CHANGED or self.search.text().strip():
                self.show_search()
