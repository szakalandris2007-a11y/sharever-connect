"""Every ARK setting, editable (build13, the owner: "Custom, where every setting can be set right here"; the
presets are only starting points). Used under New world's How it plays, prefilled with the chosen preset.

20 Dec (the owner: "the settings aren't clear, the categories should be icons like Settings, more things should be
sliders"): the editor opens on a grid of the twelve categories, each a card with its icon, name and one line; a
click opens the category (Back, the mouse's back button or Esc return to the grid, the slide mirrored). The search
above always searches every category. A category's rows are built the first time it opens and kept.

Each row: the setting's name, a small "Changed" tag once it moved, and its Help line on the left; on the right, in
one column that lines up down the list, its control at full width from the first paint (a switch, a slider with
its number, or a field), the game's default under it and a reset beside it. Multipliers slide on a logarithmic
scale with a mark at 1× (setting_ranges). Values are checked with the same rules sharever.app uses
(ark_catalog.typed_value); a value it would refuse shows its reason under the row and is not kept.

23 Dec (build26, the owner: "at 0, is there no cap or a cap of 0?"): a number nobody set shows an EMPTY field with
grey words ("Game default: 15", "No cap · game default"), never a 0, and nothing is sent for it. Emptying a field
takes the setting back to not set. Where a typed value means something else in the game (0 is "No limit", "Off")
a line under the field says so. Engram points per level is no longer one number: EngramRow writes one Game.ini
line per level, as raw lines beside the settings.
"""

from PySide6.QtCore import QLocale, QPointF, QRectF, QRegularExpression, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QRegularExpressionValidator
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QRadioButton,
                               QSizePolicy, QSlider, QVBoxLayout, QWidget)

from ..ark_catalog import (CATEGORIES, ENGRAM_KEY, ENGRAM_LEVELS, ENGRAM_MOST, catalog, engram_points, plain,
                           typed_value)
from ..components import COLORS, IconTile, Toggle, button, label, square_icon
from ..setting_ranges import (default_number, empty_note, help_without_default, placeholder, shown_default,
                              spec_for, value_hint)
from ..painting import ends_painters

NUMBER_LIMIT = 2_147_483_647   # where the catalog gives no range: the largest a whole-number box holds
# Numbers read the same on every PC: a point for decimals, no trailing zeros (a Hungarian Windows showed
# "3600,0000"), whatever the system's language.
NUMBERS = QLocale(QLocale.Language.English, QLocale.Country.UnitedStates)
SEARCH_LIMIT = 60              # rows a search shows at most
SEARCH_DELAY_MS = 120          # typing settles before the list changes
PREBUILD_ROWS = 4              # rows built per quiet moment once the grid shows, so a category opens at once
LEFT_OUT = ("serverPVE", "AllowSharedConnections")   # these have their own switches above the editor
CONTROL_SHARE = 0.5            # the right column's share of a row
CONTROL_MIN, CONTROL_MAX = 310, 560
BOX_WIDTH = 168                # a number field beside a slider: room for "Game default: 10500"
# Grey words a field shows whole, by their length: "Game default: 10500" (19 characters, 125 px in the theme's
# 14 px face) in the 134 px a slider's field has for text, "No cap · game default" (21, 137 px) in a wide one's
# 156 px. Counted, not measured: a field not yet shown still has the app's own font.
GREY_ROOM = {BOX_WIDTH: 19}
GREY_ROOM_WIDE = 22
WIDE_BOX = 190                 # a number field on its own: room for "No cap · game default"
ENGRAM_CATEGORY = "Engrams & progression"
CANT_EMPTY = "This value comes with the play style. It can be changed, but not emptied."
NEEDS_UPDATE = "Resetting to game default needs a server update."


class _Removed:
    """An edit that takes a saved setting away (worlds/update sends null for it): the game's default again."""

    def __repr__(self):
        return "REMOVED"


REMOVED = _Removed()
STACK_BELOW = 600              # a row narrower than this puts its control under its words
GRID_TWO, GRID_THREE = 520, 1000   # the category grid's widths for two and three columns

QUICK = "Quick settings"       # the catalog's quick parts, first on the grid
# The categories: (icon, one line). Lines say what is inside, from the catalog's own rows.
CATEGORY_INFO = {
    QUICK: ("Rocket", "What most worlds change first: progress, breeding, stacks"),
    "Breeding": ("Egg", "Mating, eggs, baby growth and imprinting"),
    "Creatures": ("Paw", "Wild and tamed creatures: damage, food, healing, uploads"),
    "Engrams & progression": ("Book", "Experience, level caps and engram points"),
    "Loot & crafting": ("Box", "Harvesting, stack sizes, spoiling and supply drops"),
    "Players": ("Users", "Player food, water, damage, idle kicks and the map"),
    "PvP & rules": ("Shield", "PvE or PvP, offline protection and cryosickness"),
    "Server": ("Cpu", "Autosave, chat, voice and the server's own rules"),
    "Spawns": ("Sparkle", "Wild creature numbers, respawns and supply drops"),
    "Stats": ("Chart", "Points per level for survivors and tames"),
    "Structures": ("Hammer", "Building limits, decay, damage and pickup"),
    "Taming": ("Heart", "Taming speed, tame limits and wake-up"),
    "World": ("Globe", "Day and night, difficulty, volcano and Hexagons"),
}


class NumberBox(QLineEdit):
    """A number field that can be empty (a spin box always shows a number: a setting nobody set read 0). Typing
    is taken when it settles (Enter, or leaving the field); ``valueChanged`` then carries the number, or None once
    the field was emptied. Only a truly empty field is empty: an unfinished number ("-", ".") puts the value
    before it back (as nothing it would take a saved setting away). ``fallback`` is what an empty field stands for (the game's default), for the slider
    beside it. Numbers read the same on every PC: a point for decimals, no trailing zeros."""

    valueChanged = Signal(object)   # noqa: N815 - a spin box's name, so the row's wiring reads the same

    def __init__(self, integer, fallback=None):
        super().__init__()
        self.integer, self.fallback = integer, fallback
        self._value = None
        self.setMaxLength(24)
        self.setValidator(QRegularExpressionValidator(
            QRegularExpression(r"-?[0-9]*" if integer else r"-?[0-9]*[.,]?[0-9]*"), self))
        self.editingFinished.connect(self.commit)

    def is_empty(self):
        return self._value is None

    def value(self):
        """The number in the field; for an empty field what it stands for (the game's default), or None."""
        return self.fallback if self._value is None else self._value

    def _clean(self, value):
        if value is None:
            return None
        if self.integer:
            return int(min(NUMBER_LIMIT, max(-NUMBER_LIMIT, round(float(value)))))
        return round(float(value), 6)

    def _words(self, value):
        if value is None:
            return ""
        if self.integer:
            return str(value)
        return f"{value:.6f}".rstrip("0").rstrip(".") or "0"

    def set_silently(self, value):
        """Show ``value`` (None: empty) without saying it changed."""
        self._value = self._clean(value)
        self.setText(self._words(self._value))

    def setValue(self, value):   # noqa: N802 - a spin box's name
        new = self._clean(value)
        changed = new != self._value
        self._value = new
        if self.text() != self._words(new):
            self.setText(self._words(new))
        if changed:
            self.valueChanged.emit(new)

    def commit(self):
        text = self.text().strip().replace(",", ".")
        if not text:
            return self.setValue(None)
        try:
            new = int(text) if self.integer else float(text)
        except ValueError:   # "-", ".", "-.": not a number yet, so what was there stays
            return self.setText(self._words(self._value))
        self.setValue(new)

    def wheelEvent(self, event):   # noqa: N802 - the wheel scrolls the page, never a value
        event.ignore()


class ValueSlider(QSlider):
    """A slider drawn in Connect's look: a thin track, filled up to the handle, a short mark at the game's default
    (``mark``, a slider position), a round handle. The wheel scrolls the page, never the value."""

    def __init__(self, mark=None):
        super().__init__(Qt.Orientation.Horizontal)
        self.mark = mark
        self.setMinimumWidth(80)
        self.setFixedHeight(28)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def wheelEvent(self, event):   # noqa: N802
        event.ignore()

    def _x(self, position, left, width):
        span = max(1, self.maximum() - self.minimum())
        return left + width * (position - self.minimum()) / span

    # The mouse, in the same geometry as the picture: the style placed its own (unseen) handle elsewhere, so a
    # press on the drawn handle was a page step and only a second press could drag (the owner, 21 Dec). A press
    # anywhere on the slider puts the handle there and it follows the mouse until the button is let go.
    def _track(self):
        radius = 8
        return radius + 1, self.width() - 2 * (radius + 1)

    def _value_at(self, x):
        left, width = self._track()
        share = min(1.0, max(0.0, (x - left) / max(1, width)))
        return self.minimum() + round(share * (self.maximum() - self.minimum()))

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or not self.isEnabled():
            event.ignore()
            return
        event.accept()
        self.setSliderDown(True)
        self.setSliderPosition(self._value_at(event.position().x()))
        self.update()

    def mouseMoveEvent(self, event):   # noqa: N802
        if not self.isSliderDown():
            event.ignore()
            return
        event.accept()
        self.setSliderPosition(self._value_at(event.position().x()))

    def mouseReleaseEvent(self, event):   # noqa: N802
        if not self.isSliderDown():
            event.ignore()
            return
        event.accept()
        self.setSliderPosition(self._value_at(event.position().x()))
        self.setSliderDown(False)
        self.update()

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        radius = 8
        left, width = self._track()
        middle = self.height() / 2
        track = QRectF(left, middle - 2, width, 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["border"]))
        painter.drawRoundedRect(track, 2, 2)
        x = self._x(self.value(), left, width)
        painter.setBrush(QColor(COLORS["accent"] if self.isEnabled() else COLORS["muted"]))
        painter.drawRoundedRect(QRectF(left, middle - 2, max(0.0, x - left), 4), 2, 2)
        if self.mark is not None and self.minimum() <= self.mark <= self.maximum():
            mark_x = self._x(self.mark, left, width)
            painter.setPen(QPen(QColor(COLORS["secondary"]), 2))
            painter.drawLine(QPointF(mark_x, middle - 7), QPointF(mark_x, middle + 7))
        painter.setPen(QPen(QColor(COLORS["accent"] if self.isEnabled() else COLORS["muted"]), 2))
        painter.setBrush(QColor(COLORS["text"] if self.underMouse() or self.isSliderDown() else COLORS["surface"]))
        painter.drawEllipse(QPointF(x, middle), radius - 1, radius - 1)
        painter.end()


class SettingEditRow(QWidget):
    """One setting: words on the left, its control in the right column, a Changed tag and a reset once changed."""

    edited = Signal(str, object)   # key, typed value (or None: back to where it started)

    def __init__(self, setting, start, current, parent=None, unset=None, removal=None):
        """``unset``: nobody set this setting (``start`` is then only the game's default, or None): its number
        field shows empty. Left out, a setting counts as set whenever ``start`` is a value.
        ``removal``: what emptying a field with a saved value does. "send": the edit is REMOVED (a world on
        sharever.app: the key is taken away). "refused": the site can't do that yet, the value stays and the row
        says so. None (New world, where the value is the play style's): the game's default is sent in its place.
        ``current`` may be REMOVED: an emptied field waiting for Save."""
        super().__init__(parent)
        self.setting, self.start, self.removal = setting, start, removal
        removed, current = current is REMOVED, None if current is REMOVED else current
        self.unset = start is None if unset is None else bool(unset)
        self.setObjectName("settingEditRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)   # the thin line under each row
        self.slider = self.box = self.field = self.spec = self.shown_start = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 14, 0, 14)
        outer.setSpacing(6)
        self.line = row = QBoxLayout(QBoxLayout.Direction.LeftToRight)   # under the words when the row is narrow
        row.setSpacing(24)
        words = QVBoxLayout()
        words.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.name = label(setting.label or setting.key, "row-heading", wrap=True)
        head.addWidget(self.name, 1)   # as wide as its words (resizeEvent), so the tag follows the name
        self.mark = label("● Changed", "small")
        self.mark.setObjectName("changedMark")
        self.mark.setToolTip("Changed from where it started")
        head.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(0)   # only what the name leaves over: with a share of its own it took the name's room, and
        #                      "Time between matings" wrapped and was cut beside an empty half of the line
        words.addLayout(head)
        self.help = None
        text = help_without_default(plain(setting.help)) if setting.help else ""
        if text:
            self.help = label(text, "small", wrap=True)
            words.addWidget(self.help)
        self.note = None   # what an empty field means, where the game has no value of its own
        if setting.type in ("float", "integer") and empty_note(setting):
            self.note = label(empty_note(setting), "small", wrap=True)
            self.note.setObjectName("emptyNote")
            words.addWidget(self.note)
        words.addStretch(1)   # the words stay at the top of a row the control makes taller
        row.addLayout(words, 1)
        # The right column: the control on top, the game's default under it; the reset beside both.
        self.column = QWidget(self)
        self.column.setObjectName("settingControls")
        column = QHBoxLayout(self.column)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        stack = QVBoxLayout()
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(2)
        column.addLayout(stack, 1)   # in its widget before anything is shown or hidden: never a window of its own
        value = current if current is not None else start
        if current is None and (self.unset or removed) and setting.type in ("float", "integer"):
            value = None   # not set: an empty field with the game's default in grey, never a 0
        # What the typed value does in the game ("No limit", "Off"): visible words under the field.
        self.hint = label("", "small", wrap=True)
        self.hint.setObjectName("valueHint")
        self.hint.hide()
        self.control = self.make_control(setting, value)
        stack.addWidget(self.control)
        stack.addWidget(self.hint)
        if self.box is not None and not self.box.is_empty():
            self.show_hint(value_hint(setting, self.box.value()))
        default = shown_default(setting)
        self.default_line = label(f"Game default: {default}" if default else "", "small", wrap=True)
        stack.addWidget(self.default_line)
        self.default_line.setVisible(bool(default) and setting.type != "boolean")
        self.reset = button("", self.reset_value, "ghost", "Refresh")
        self.reset.setObjectName("resetSetting")
        self.reset.setToolTip("Back to where it started")
        self.reset.setAccessibleName(f"Reset {setting.label or setting.key}")
        square_icon(self.reset, 34)
        keep = self.reset.sizePolicy()
        keep.setRetainSizeWhenHidden(True)   # the column keeps its place whether or not it was changed
        self.reset.setSizePolicy(keep)
        column.addWidget(self.reset, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.column, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(row)
        self.problem = label("", "error", wrap=True)
        self.problem.hide()
        outer.addWidget(self.problem)
        self.fit_width(parent.width() if parent is not None and parent.width() > 0 else 900)
        self.show_changed(removed or (current is not None and current != start))

    def fit_column(self, width):
        """The control column's width; under STACK_BELOW the controls go under the words, at full width."""
        stacked = width < STACK_BELOW
        direction = QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        if self.line.direction() != direction:
            self.line.setDirection(direction)
            self.line.setSpacing(10 if stacked else 24)
        if stacked:
            if self.column.maximumWidth() != 16777215 or self.column.minimumWidth() != 0:
                self.column.setMinimumWidth(0)
                self.column.setMaximumWidth(16777215)
            return
        wanted = int(min(CONTROL_MAX, max(CONTROL_MIN, width * CONTROL_SHARE)))
        if self.column.width() != wanted or self.column.minimumWidth() != wanted:
            self.column.setFixedWidth(wanted)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.fit_width(event.size().width())

    def fit_width(self, width):
        """Everything that depends on the row's width, set before it is shown at that width (a fold measures
        its rows once, as it starts to open: heights that changed a frame later left a stale frame)."""
        if width <= 0:
            return
        if width != getattr(self, "_fitted", None):
            self._fitted = width
            self.fit_column(width)
        # A wrapped line inside a row with a control beside it isn't given its height by Qt's layouts:
        # ask for it, so a long Help line is never cut at its last line.
        # The words' width is the row's less the control column: the labels' own width is still the old one here.
        stacked = width < STACK_BELOW
        words = width - (0 if stacked else self.column.minimumWidth() + 24)
        if words <= 40:
            return
        head = words - (self.mark.sizeHint().width() + 8 if not self.mark.isHidden() else 0)
        whole = self.name.fontMetrics().horizontalAdvance(QLabel.text(self.name)) + 4
        widest = max(40, min(whole, head))
        if self.name.maximumWidth() != widest:
            self.name.setMaximumWidth(widest)
        head = widest
        if not self.hint.isHidden():
            self.fit_hint()
        for line, width in ((self.name, head), (self.help, words), (self.note, words)):
            if line is not None:
                need = wrapped_height(line, width)
                if need > 0 and line.minimumHeight() != need:
                    line.setMinimumHeight(need)

    # The control for its type
    def make_control(self, setting, value):
        kind = setting.type
        if kind == "boolean":
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(0, 0, 0, 0)
            line.addStretch(1)
            control = Toggle(setting.label or setting.key)
            control.setChecked(bool(value))
            control.toggled.connect(lambda on: self.take(bool(on)))
            line.addWidget(control)
            self.toggle = control
            return holder
        if kind in ("float", "integer"):
            return self.number_control(setting, value)
        field = QLineEdit("" if value is None else str(value))
        field.setMaxLength(500)
        field.setAccessibleName(setting.label or setting.key)
        field.setPlaceholderText("Not set")
        field.editingFinished.connect(lambda: self.take(field.text()))
        self.field = field
        return field

    def number_control(self, setting, value):
        integer = setting.type == "integer"
        fallback = default_number(setting)   # what an empty field stands for: the slider rests there
        box = NumberBox(integer, int(fallback) if integer and fallback is not None else fallback)
        box.setAccessibleName(setting.label or setting.key)
        self.spec = spec = spec_for(setting, value, self.start)
        box.setFixedWidth(BOX_WIDTH if spec is not None else WIDE_BOX)
        words = placeholder(setting)
        box.setPlaceholderText(words if grey_words_fit(words, box.width()) else "Game default")
        if value is not None:
            box.set_silently(value)
        # Before the slider is made: it rests where the box's value is (build26: made first, every slider sat at
        # its left end until its field was touched, whatever the box showed).
        self.box = box
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(12)
        if spec is not None:
            low_position, high_position = spec.positions()
            slider = ValueSlider(spec.to_position(spec.mark) if spec.mark is not None else None)
            slider.setRange(low_position, high_position)
            slider.setAccessibleName(f"{setting.label or setting.key} slider")
            slider.setPageStep(max(1, (high_position - low_position) // 10))

            def slid(position):
                moved = spec.to_value(position, integer)
                # The box's exact value stays while it fits; an empty box takes the slider's.
                if box.is_empty() or spec.to_position(float(box.value())) != position:
                    box.setValue(moved)

            self.slider = slider
            self.sync_slider()   # before its signal is wired: placing it is never an edit
            slider.valueChanged.connect(slid)
            box.valueChanged.connect(lambda _number: self.sync_slider())
            line.addWidget(slider, 1)
        else:
            line.addStretch(1)
        box.valueChanged.connect(lambda v: self.take(v))
        line.addWidget(box)
        return holder

    def slider_position(self):
        """Where the slider rests for the box's value; an empty box stands for the game's default."""
        value = self.box.value() if self.box is not None else None
        return self.spec.to_position(None if value is None else float(value))

    def show_hint(self, words):
        if self.hint.text() != words:
            self.hint.setText(words)
        if self.hint.isHidden() == bool(words):
            self.hint.setVisible(bool(words))
        if words:
            self.fit_hint()

    def fit_hint(self):
        room = (self.column.width() if self.column.width() > 100 else CONTROL_MIN) - 42   # less the reset
        need = wrapped_height(self.hint, room)
        if need > 0 and self.hint.minimumHeight() != need:
            self.hint.setMinimumHeight(need)

    def default_value(self):
        """The game's documented default, typed, or None where the catalog gives none."""
        try:
            return typed_value(self.setting, self.setting.default) if self.setting.default is not None else None
        except ValueError:
            return None

    def emptied(self):
        """The number field was emptied: back to not set. A setting nobody set sends nothing. A value a world
        on sharever.app holds is taken away (REMOVED: worlds/update sends null for it); while the site can't do
        that the value stays, with a line saying so. In New world a play style's value can't be left out: the
        game's default is sent in its place where the catalog knows it."""
        self.problem.hide()
        default = self.default_value()
        if self.unset or self.start is None:
            self.show_hint("")
            self.show_changed(False)
            self.edited.emit(self.setting.key, None)
            return
        if self.removal == "send":
            self.show_hint("")
            self.show_changed(True)
            self.edited.emit(self.setting.key, REMOVED)
            return
        if self.removal == "refused" or default is None:
            self.keep_saved(NEEDS_UPDATE if self.removal == "refused" else CANT_EMPTY)
            self.edited.emit(self.setting.key, None)
            return
        if default == self.start:
            self.show_hint("")
            self.show_changed(False)
            self.edited.emit(self.setting.key, None)
            return
        self.show_hint(f"Empty: the game default, {shown_default(self.setting)}, is saved.")
        self.show_changed(True)
        self.edited.emit(self.setting.key, default)

    def keep_saved(self, words):
        """The saved value back in the field, with ``words`` under it saying why it stayed."""
        if self.box is not None:
            self.box.set_silently(self.start)
            self.sync_slider()
        self.show_hint(words)
        self.show_changed(False)

    def sync_slider(self):
        """The slider where the box's value is (an empty box: the game's default), on the slider's own scale.
        Called whenever the value is set in code; it never counts as an edit."""
        if self.slider is not None:
            blocked = self.slider.blockSignals(True)
            self.slider.setValue(self.slider_position())
            self.slider.blockSignals(blocked)
            self.slider.update()

    def take(self, value):
        if value is None and self.box is not None:
            return self.emptied()
        try:
            typed = typed_value(self.setting, value)
        except ValueError as reason:
            self.show_hint("")
            self.problem.setText(str(reason))
            self.problem.show()
            return
        self.problem.hide()
        if self.box is not None:
            self.show_hint(value_hint(self.setting, typed))
        changed = typed != self.start
        self.show_changed(changed)
        self.edited.emit(self.setting.key, typed if changed else None)

    def show_changed(self, changed):
        if self.mark.isHidden() == changed:
            self.mark.setVisible(changed)
            self.fit_width(getattr(self, "_fitted", None) or self.width())   # the name's room changed with the tag
        self.reset.setVisible(changed)

    def reset_value(self):
        start = self.start
        if self.setting.type == "boolean":
            self.toggle.setChecked(bool(start))
        elif self.box is not None:
            # Back where it started: nothing to send. A setting nobody set goes back to an empty field.
            self.box.set_silently(None if self.unset else start)
            self.sync_slider()
            self.problem.hide()
            self.show_hint("" if self.box.is_empty() else value_hint(self.setting, self.box.value()))
        elif self.field is not None:
            self.field.setText("" if start is None else str(start))
            self.take(self.field.text())
        self.show_changed(False)
        self.edited.emit(self.setting.key, None)


class EngramRow(QWidget):
    """Engram points per level (build26). In ARK this is one Game.ini line per player level, in level order, so
    it is never one number: the row offers the game's default (no lines), the same points for every level up to
    a level, or a short table of level ranges. ``edited`` carries the points per level ([] for the default); the
    owner of the row stores them as raw Game.ini lines (ark_catalog.engram_lines), never as a setting."""

    edited = Signal(object)

    DEFAULT, SAME, RANGES = 0, 1, 2
    HELP = ("How many engram points a player gets at each level. Written to Game.ini as one line per level, in "
            "level order.")
    INCOMPLETE = "Enter the points and the last level."

    def __init__(self, start=(), current=None, parent=None):
        super().__init__(parent)
        self.setting = catalog().setting(ENGRAM_KEY)
        self.start = list(start or ())
        self.setObjectName("settingEditRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.lines = []   # the table: (row widget, its words, last-level box, points box)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 14, 0, 14)
        outer.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.name = label(self.setting.label or ENGRAM_KEY, "row-heading")
        head.addWidget(self.name)
        self.mark = label("● Changed", "small")
        self.mark.setObjectName("changedMark")
        head.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        self.reset = button("Reset", self.reset_value, "ghost", "Refresh")
        self.reset.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reset.setAccessibleName(f"Reset {self.setting.label or ENGRAM_KEY}")
        keep = self.reset.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.reset.setSizePolicy(keep)
        head.addWidget(self.reset)
        outer.addLayout(head)
        self.help = label(self.HELP, "small", wrap=True)
        outer.addWidget(self.help)
        self.group = QButtonGroup(self)
        self.choices = {}
        for mode, words in ((self.DEFAULT, "Use game default"), (self.SAME, "Same for every level"),
                            (self.RANGES, "Different by level")):
            choice = QRadioButton(words)
            choice.setAccessibleName(words)
            choice.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            choice.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(choice, mode)
            self.choices[mode] = choice
        outer.addWidget(self.choices[self.DEFAULT])
        outer.addWidget(self.choices[self.SAME])
        # Same for every level: N points, up to level L.
        self.same = QWidget(self)
        same = QHBoxLayout(self.same)
        same.setContentsMargins(26, 0, 0, 0)
        same.setSpacing(10)
        self.points_box = self.number("Points each level", "Points")
        self.levels_box = self.number("Last level", "Level")
        same.addWidget(self.points_box)
        same.addWidget(label("points, up to level", "small"))
        same.addWidget(self.levels_box)
        same.addStretch(1)
        outer.addWidget(self.same)
        outer.addWidget(self.choices[self.RANGES])
        # Different by level: the table, each line a run of levels with the same points.
        self.table = QWidget(self)
        self.table_box = QVBoxLayout(self.table)
        self.table_box.setContentsMargins(26, 0, 0, 0)
        self.table_box.setSpacing(6)
        self.add = button("Add levels", self.add_line, "secondary", "Plus")
        self.add.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table_box.addWidget(self.add, 0, Qt.AlignmentFlag.AlignLeft)
        outer.addWidget(self.table)
        self.summary = label("", "small", wrap=True)
        self.summary.setObjectName("engramSummary")
        outer.addWidget(self.summary)
        self.problem = label("", "error", wrap=True)
        self.problem.hide()
        outer.addWidget(self.problem)
        self.show_points(self.start if current is None else list(current))
        self.group.idClicked.connect(self.pick)

    def number(self, name, grey):
        box = NumberBox(True)
        box.setAccessibleName(name)
        box.setPlaceholderText(grey)
        box.setFixedWidth(96)
        box.valueChanged.connect(lambda _value: self.changed_now())
        return box

    def fit_width(self, _width):
        """A row's own name for it: this row's lines wrap by themselves."""

    # Showing --------------------------------------------------------------------------------------
    @staticmethod
    def runs(points):
        """[(last level, points)]: the levels in a row with the same points, as the table shows them."""
        found = []
        for level, number in enumerate(points, 1):
            if found and found[-1][1] == number:
                found[-1] = (level, number)
            else:
                found.append((level, number))
        return found

    def show_points(self, points):
        runs = self.runs(points)
        mode = self.DEFAULT if not runs else self.SAME if len(runs) == 1 else self.RANGES
        self.points_box.set_silently(runs[0][1] if mode == self.SAME else None)
        self.levels_box.set_silently(runs[0][0] if mode == self.SAME else None)
        self.fill_table(runs if mode == self.RANGES else [])
        self.show_mode(mode)
        self.say(points)

    def show_mode(self, mode):
        blocked = self.group.blockSignals(True)
        self.choices[mode].setChecked(True)
        self.group.blockSignals(blocked)
        self.same.setVisible(mode == self.SAME)
        self.table.setVisible(mode == self.RANGES)

    def mode(self):
        return self.group.checkedId()

    def fill_table(self, runs):
        for row, _words, _last, _points in self.lines:
            self.table_box.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.lines = []
        for last, number in runs:
            self.add_line(last, number, tell=False)
        self.name_lines()

    def add_line(self, last=None, number=None, tell=True):
        if isinstance(last, bool):   # a click passes "checked"
            last = None
        row = QWidget(self.table)
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(10)
        words = label("", "small")
        words.setMinimumWidth(110)
        line.addWidget(words)
        last_box = self.number("Last level of this line", "Level")
        last_box.set_silently(last)
        line.addWidget(last_box)
        line.addWidget(label("get", "small"))
        points_box = self.number("Points each level in this line", "Points")
        points_box.set_silently(number)
        line.addWidget(points_box)
        line.addWidget(label("points each", "small"))
        remove = button("Remove", lambda _checked=False, row=row: self.remove_line(row), "ghost", "Close")
        remove.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        line.addWidget(remove)
        line.addStretch(1)
        self.table_box.insertWidget(len(self.lines), row)
        self.lines.append((row, words, last_box, points_box))
        if tell:
            self.name_lines()
            self.changed_now()

    def remove_line(self, row):
        for entry in list(self.lines):
            if entry[0] is row:
                self.lines.remove(entry)
                self.table_box.removeWidget(row)
                row.hide()
                row.deleteLater()
        self.name_lines()
        self.changed_now()

    def name_lines(self):
        """Each line says where it starts: one past the line before it."""
        first = 1
        for _row, words, last_box, _points in self.lines:
            words.setText(f"Levels {first} to")
            if not last_box.is_empty():
                first = last_box.value() + 1
        self.add.setEnabled(len(self.lines) < ENGRAM_LEVELS)

    # Reading --------------------------------------------------------------------------------------
    def points(self):
        """The points per level as shown ([] for the game's default), or raises ValueError with what is
        missing."""
        mode = self.mode()
        if mode == self.DEFAULT:
            return []
        if mode == self.SAME:
            runs = [(None if self.levels_box.is_empty() else self.levels_box.value(),
                     None if self.points_box.is_empty() else self.points_box.value())]
        else:
            runs = [(None if last.is_empty() else last.value(), None if number.is_empty() else number.value())
                    for _row, _words, last, number in self.lines]
            if not runs:
                raise ValueError("Add levels, or use the game default.")
        found = []
        for last, number in runs:
            if last is None or number is None:
                raise ValueError(self.INCOMPLETE)
            if not 0 <= number <= ENGRAM_MOST:
                raise ValueError(f"Keep the points between 0 and {ENGRAM_MOST}.")
            if last > ENGRAM_LEVELS:
                raise ValueError(f"Engram points can be set for up to {ENGRAM_LEVELS} levels.")
            if last <= len(found):
                raise ValueError("Each line ends at a higher level than the line before it." if found
                                 else "The last level is 1 or more.")
            found.extend([number] * (last - len(found)))
        return engram_points(found)

    def say(self, points):
        self.problem.hide()
        if points:
            count = len(points)
            self.summary.setText(f"{count} line{'' if count == 1 else 's'} in Game.ini, for level"
                                 f"{' 1' if count == 1 else f's 1 to {count}'}. "
                                 "ARK expects one line for every player level the world has.")
        else:
            self.summary.setText("No lines are written: the game decides the points.")
        self.summary.show()
        changed = list(points) != self.start
        self.mark.setVisible(changed)
        self.reset.setVisible(changed)

    def pick(self, mode):
        """Another way to set it. Going to the table keeps what Same for every level held."""
        if mode == self.RANGES and not self.lines:
            keep = (None, None)
            if not self.levels_box.is_empty() and not self.points_box.is_empty():
                keep = (self.levels_box.value(), self.points_box.value())
            self.add_line(*keep, tell=False)
            self.name_lines()
        self.show_mode(mode)
        self.changed_now()

    def changed_now(self):
        self.name_lines()
        try:
            points = self.points()
        except ValueError as reason:
            self.summary.hide()
            self.problem.setText(str(reason))
            self.problem.show()
            return
        self.say(points)
        self.edited.emit(points)

    def reset_value(self):
        self.show_points(self.start)
        self.edited.emit(list(self.start))


def grey_words_fit(words, width):
    """Whether a number field ``width`` wide shows ``words`` whole."""
    return len(words) <= GREY_ROOM.get(width, GREY_ROOM_WIDE if width >= WIDE_BOX else 0)


def wrapped_height(line, width):
    """The height a wrapped label needs at ``width`` (QLabel.heightForWidth never answers below the label's own
    minimum height, so it can't tell a row that got wider)."""
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QLabel
    margins = line.contentsMargins()
    box = line.fontMetrics().boundingRect(QRect(0, 0, max(1, width - margins.left() - margins.right()), 1 << 20),
                                          int(Qt.TextFlag.TextWordWrap), QLabel.text(line))
    return box.height() + margins.top() + margins.bottom() + 2 * line.margin()


class CategoryCard(QWidget):
    """A category on the editor's grid: its icon tile, its name with how many settings it holds, one line. A
    click opens it."""

    def __init__(self, name, count, action):
        super().__init__()
        glyph, line = CATEGORY_INFO.get(name, ("Settings", ""))
        self.setObjectName("categoryCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(name)
        self.setAccessibleDescription(line)
        self.action = action
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 14, 16, 14)
        row.setSpacing(12)
        row.addWidget(IconTile(glyph, 40), 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label(name, "row-heading", wrap=True)
        words.addWidget(self.title)
        self.line = label(line, "small", wrap=True)
        words.addWidget(self.line)
        self.count = label(f"{count} setting{'' if count == 1 else 's'}", "small")
        self.count.setObjectName("categoryCount")
        words.addWidget(self.count)
        words.addStretch(1)
        row.addLayout(words, 1)

    def mousePressEvent(self, event):   # noqa: N802
        self._pressed = event.button() == Qt.MouseButton.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):   # noqa: N802
        pressed, self._pressed = getattr(self, "_pressed", False), False
        if pressed and self.rect().contains(event.position().toPoint()):
            self.action()
        event.accept()


class SettingsEditor(QWidget):
    """Every form setting of the catalog, for one map, starting from ``base`` (the preset's values, or a
    profile's saved ones). ``removal``: what emptying a field with a start value does (SettingEditRow's): "send"
    where the owner can take a line away, so ``changed`` then carries REMOVED for that key."""

    changed = Signal(dict)   # {key: typed value} where the player moved away from the start
    engram_changed = Signal(object)   # engram points per level ([] for the game's default): raw lines, not a setting

    def __init__(self, map_id=None, base=None, edits=None, engram=(), removal=None):
        super().__init__()
        self.catalog = catalog()
        self.map_id = map_id
        self.removal = removal
        self.base = dict(base or {})
        self.edits = dict(edits or {})
        self.engram = list(engram or ())
        self.engram_row = None
        self.rows = {}       # key -> SettingEditRow, built once
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search all settings")
        self.search.setAccessibleName("Search all settings")
        self.search.setClearButtonEnabled(True)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(SEARCH_DELAY_MS)
        self.timer.timeout.connect(self.show_list)
        self.search.textChanged.connect(lambda _text: self.timer.start())
        outer.addWidget(self.search)
        # The top line of a category or a search: Back to the grid, where it is, how many.
        top = QHBoxLayout()
        top.setSpacing(12)
        self.back = button("All categories", self.show_home, "ghost", "Back")
        self.back.setAccessibleName("Back to all categories")
        top.addWidget(self.back, 0, Qt.AlignmentFlag.AlignVCenter)
        self.note = label("", "small", wrap=True)
        top.addWidget(self.note, 1, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(top)
        # The grid of categories
        self.home = QWidget()
        self.grid = QGridLayout(self.home)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)
        self.cards = {}
        outer.addWidget(self.home)
        self.list = QWidget()
        self.list_layout = QVBoxLayout(self.list)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        outer.addWidget(self.list)
        self.category = None
        self.build_cards()
        self.show_home(animate=False)

    # The settings this map can use
    def settings(self):
        return [item for item in self.catalog.form(self.map_id) if item.key not in LEFT_OUT]

    def in_category(self, name):
        """A category's settings; Quick settings are the catalog's quick parts, in their order."""
        if name == QUICK:
            usable = {item.key for item in self.settings()}
            return [item for _part, items in self.catalog.quick_parts() for item in items if item.key in usable]
        return [item for item in self.settings() if item.category == name]

    def build_cards(self):
        for card in self.cards.values():
            self.grid.removeWidget(card)
            card.deleteLater()
        counts = {}
        for item in self.settings():
            counts[item.category] = counts.get(item.category, 0) + 1
        counts[QUICK] = len(self.in_category(QUICK))
        counts[ENGRAM_CATEGORY] = counts.get(ENGRAM_CATEGORY, 0) + 1   # engram points per level, its own editor
        self.cards = {name: CategoryCard(name, counts.get(name, 0), lambda n=name: self.open_category(n))
                      for name in (QUICK, *CATEGORIES) if counts.get(name)}
        self._columns = None
        self.lay_out_cards()

    def lay_out_cards(self):
        width = self.width() or 900
        columns = 1 if width < GRID_TWO else 2 if width < GRID_THREE else 3
        if getattr(self, "_columns", None) == columns:
            return
        self._columns = columns
        for card in self.cards.values():
            self.grid.removeWidget(card)
        for index, card in enumerate(self.cards.values()):
            self.grid.addWidget(card, index // columns, index % columns)
        for column in range(3):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.lay_out_cards()

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        self.prebuild()

    def prebuild(self):
        """Build the rows a few at a time while nothing moves, so opening a category (72 rows for Stats) doesn't
        wait for them. Stops when every row is built or the editor is hidden."""
        if getattr(self, "_prebuilding", False):
            return
        self._prebuilding = True
        from ..frame_clock import when_idle

        def step():
            import shiboken6
            if not shiboken6.isValid(self):   # the editor went while the work waited
                return
            self._prebuilding = False
            if not self.isVisible():
                return
            missing = [item for item in self.settings() if item.key not in self.rows][:PREBUILD_ROWS]
            if not missing:
                return
            for item in missing:
                self.row(item)
            self._prebuilding = True
            QTimer.singleShot(0, lambda: when_idle(("settings prebuild", id(self)), step))

        QTimer.singleShot(0, lambda: when_idle(("settings prebuild", id(self)), step))

    def row(self, setting):
        row = self.rows.get(setting.key)
        if row is None:
            row = SettingEditRow(setting, start_value(setting, self.base), self.edits.get(setting.key), self.list,
                                 unset=setting.key not in self.base, removal=self.removal)
            row.hide()
            row.edited.connect(self.take)
            self.rows[setting.key] = row
        return row

    def engram_editor(self):
        """Engram points per level: a row of its own, built once. It starts from the game's default (no lines)."""
        if self.engram_row is None:
            self.engram_row = EngramRow((), self.engram, self.list)
            self.engram_row.hide()
            self.engram_row.edited.connect(self.take_engram)
        return self.engram_row

    def take_engram(self, points):
        self.engram = list(points)
        self.engram_changed.emit(list(points))

    def show_rows(self, settings, engram=False):
        """The rows for ``settings``, in order. The list is hidden while it fills: each row shown inside a visible
        list would lay out every row before it again (72 Stats rows took 1.7 s that way)."""
        shown = self.list.isVisibleTo(self)
        self.list.hide()
        for index in reversed(range(self.list_layout.count())):
            widget = self.list_layout.itemAt(index).widget()
            if widget is not None:
                widget.hide()
                self.list_layout.removeWidget(widget)
        width = self.width()
        for setting in settings:
            row = self.row(setting)
            row.fit_width(width)
            self.list_layout.addWidget(row)
            row.setVisible(True)
        if engram:
            row = self.engram_editor()
            self.list_layout.addWidget(row)
            row.setVisible(True)
        if shown:
            self.list.show()

    def slide(self, direction):
        from ..components import slide_in
        slide_in(self, direction)

    def show_home(self, animate=True):
        """The grid of categories (Back, the mouse's back button, Esc, or a search cleared)."""
        was_open = self.category is not None or bool(self.search.text().strip())
        self.category = None
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self.show_rows([])
        self.list.hide()
        self.back.hide()
        self.note.setText("Pick a category, or search every setting.")
        self.home.show()
        if animate and was_open:
            self.slide(-1)

    def open_category(self, name):
        self.category = name
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.show_category(name)
        self.slide(1)

    def show_category(self, name):
        if self.search.text().strip():
            return self.show_list()
        self.category = name
        rows = self.in_category(name)
        engram = name == ENGRAM_CATEGORY
        count = len(rows) + engram
        self.note.setText(f"{name} · {count} setting{'' if count == 1 else 's'}")
        self.home.hide()
        self.back.show()
        self.list.show()
        self.show_rows(rows, engram)

    def show_list(self):
        needle = self.search.text().strip().casefold()
        if not needle:
            if self.category is not None:
                return self.show_category(self.category)
            return self.show_home(animate=False)
        found = search_settings(self.settings(), needle)
        shown = found[:SEARCH_LIMIT]
        engram = engram_matches(needle)
        count = len(found) + engram
        self.note.setText("Nothing matches that. Try another word." if not count else
                          f"{count} match{'' if count == 1 else 'es'} in every category" +
                          (f", the first {SEARCH_LIMIT} shown" if len(found) > SEARCH_LIMIT else ""))
        self.home.hide()
        self.back.show()
        self.list.show()
        self.show_rows(shown, engram)

    def back_one(self):
        """The mouse's back button or Esc: from a category or a search back to the grid. True when it went."""
        if self.category is None and not self.search.text().strip():
            return False
        self.show_home()
        return True

    def keyPressEvent(self, event):   # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.back_one():
            return
        super().keyPressEvent(event)

    def take(self, key, value):
        if value is None:
            self.edits.pop(key, None)
        else:
            self.edits[key] = value
        self.changed.emit(dict(self.edits))

    def load(self, base, edits, map_id=None, engram=None):
        """A new start with ``edits`` already made (an imported profile, or Undo of one)."""
        self.restart(base, map_id, engram, edits)
        self.changed.emit(dict(self.edits))

    def restart(self, base, map_id=None, engram=None, edits=None):
        """A new starting point (another preset or map): every row is built again, edits dropped. The engram
        points per level stay as they are unless ``engram`` gives them (they are lines, not the preset's).
        ``edits``: the ones already made (load), there before the rows on screen are built again, so an open
        category shows them (build26: it showed the start's values until it was opened again)."""
        self.base, self.edits, self.map_id = dict(base or {}), dict(edits or {}), map_id
        if engram is not None:
            self.engram = list(engram)
        if self.engram_row is not None:
            self.engram_row.hide()
            self.engram_row.deleteLater()
            self.engram_row = None
        for row in self.rows.values():
            row.deleteLater()
        self.rows = {}
        self.build_cards()
        if self.category is not None or self.search.text().strip():
            self.show_list()


def match_rank(words, label_text, key, help_text):
    """How well a setting answers a search (0 best), or None: its name with the words as typed, its name with all
    of them, ARK's own name with or without spaces ("dino count" finds DinoCountMultiplier), then the help line.
    ``words``: the search in small letters, split at its spaces; they may stand apart and in any order."""
    if not words:
        return None
    name, own, text = label_text.casefold(), key.casefold(), help_text.casefold()
    if " ".join(words) in name:
        return 0
    if all(word in name for word in words):
        return 1
    if "".join(words) in own:
        return 2
    if all(word in own for word in words):
        return 3
    return 4 if all(word in name or word in own or word in text for word in words) else None


def search_settings(settings, typed):
    """The ``settings`` a search finds, best match first."""
    words = typed.casefold().split()
    ranked = [(match_rank(words, item.label or "", item.key, item.help or ""), item) for item in settings]
    return [item for rank, item in sorted((pair for pair in ranked if pair[0] is not None), key=lambda pair: pair[0])]


def engram_matches(typed):
    """A search finds Engram points per level by its name, its key or its Help line."""
    item = catalog().setting(ENGRAM_KEY)
    return match_rank(typed.casefold().split(), item.label or "", item.key, EngramRow.HELP) is not None


def start_value(setting, base):
    """Where a setting starts: the preset's value, else the game's documented default."""
    if setting.key in base:
        return base[setting.key]
    try:
        return typed_value(setting, setting.default) if setting.default is not None else None
    except ValueError:
        return None
