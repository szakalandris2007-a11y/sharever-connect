"""One ARK setting as a row: its name with a "?" on the left, its control on the right (build13, the owner: "Custom,
where every setting can be set right here"). settings_board puts the rows on a world's Settings tab, under New
world and in a settings profile.

The right column lines up down the list and is full width from the first paint: a switch, a slider with its number,
or a field, and one button that puts the setting back. Multipliers slide on a logarithmic scale with a mark at the
game's default (setting_ranges). Values are checked with the same rules sharever.app uses (ark_catalog.typed_value);
a value it would refuse shows its reason under the row and is not kept.

0.5.6: what a setting does sits behind the "?" beside its name, with the game's default; a switch ARK stores as a
"don't" has a name that reads straight (simple_settings.POSITIVE).

23 Dec (build26, the owner: "at 0, is there no cap or a cap of 0?"): a number nobody set shows an EMPTY field with
grey words ("Game default: 15", "No cap · game default"), never a 0, and nothing is sent for it. Emptying a field
takes the setting back to not set. Where a typed value means something else in the game (0 is "No limit", "Off")
a line under the field says so. Engram points per level is no longer one number: EngramRow writes one Game.ini
line per level, as raw lines beside the settings.
"""

from PySide6.QtCore import QLocale, QPointF, QRectF, QRegularExpression, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QRegularExpressionValidator
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QSlider,
                               QVBoxLayout, QWidget)

from ..ark_catalog import (ENGRAM_KEY, ENGRAM_LEVELS, ENGRAM_MOST, NEW_WORLD, catalog, engram_points, plain,
                           typed_value)
from ..components import COLORS, Toggle, button, hinted, label
from ..plain_buttons import QRadioButton
from ..settings_search import find_settings
from ..setting_ranges import default_number, empty_note, placeholder, shown_default, spec_for, value_hint
from ..simple_settings import flipped, name_of, why_of
from ..painting import ends_painters

NUMBER_LIMIT = 2_147_483_647   # where the catalog gives no range: the largest a whole-number box holds
# Numbers read the same on every PC: a point for decimals, no trailing zeros (a Hungarian Windows showed
# "3600,0000"), whatever the system's language.
NUMBERS = QLocale(QLocale.Language.English, QLocale.Country.UnitedStates)
SEARCH_LIMIT = 60              # rows a search shows at most
SEARCH_DELAY_MS = 120          # typing settles before the list changes
LEFT_OUT = ("serverPVE", "AllowSharedConnections")   # these have their own switches above the editor
CONTROL_SHARE = 0.5            # the right column's share of a row
CONTROL_MIN, CONTROL_MAX = 310, 560
SWITCH_COLUMN = 98             # a switch and the button that puts it back
RESET_WIDTH = 42               # "Reset" at a row's end, whether it shows or not
BOX_WIDTH = 168                # a number field beside a slider: room for "Game default: 10500"
# Grey words a field shows whole, by their length: "Game default: 10500" (19 characters, 125 px in the theme's
# 14 px face) in the 134 px a slider's field has for text, "No cap · game default" (21, 137 px) in a wide one's
# 156 px. Counted, not measured: a field not yet shown still has the app's own font.
GREY_ROOM = {BOX_WIDTH: 19}
GREY_ROOM_WIDE = 22
WIDE_BOX = 190                 # a number field on its own: room for "No cap · game default"
ENGRAM_CATEGORY = "Engrams & progression"
NOT_SAVED = "● Not saved"
# Mod Doctor's Open setting: the settings a finding names, a list of their own and lit for a moment (as Show in list
# lights a mod's row).
HIGHLIGHT_MS = 2400
LIT_ROW = "QWidget#settingEditRow { background: rgba(255, 255, 255, 0.07); border-radius: 10px; }"


def named_settings(settings, keys):
    """The ones of ``settings`` (catalog Settings) that ``keys`` name, in the keys' order, each once. A key is
    matched as the catalog spells it, whatever its capitals."""
    known = {item.key.casefold(): item for item in settings}
    found = []
    for key in keys or ():
        item = known.get(key.casefold()) if isinstance(key, str) else None
        if item is not None and item not in found:
            found.append(item)
    return found


def reveal(widget, margin=96):
    """Glide the page ``widget`` is on until it shows. Nothing happens when it isn't on a scrolling page."""
    import shiboken6
    from ..components import scroll_area_of
    from ..theme import SmoothScroll
    area = scroll_area_of(widget) if widget is not None and shiboken6.isValid(widget) else None
    return area is not None and SmoothScroll.bring(area, widget, margin)


def light(widget, on):
    """The same calm light behind a row that isn't the editor's (a switch's row above it); it needs a name."""
    if bool(widget.property("lit")) != bool(on):
        widget.setProperty("lit", bool(on))
        widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, bool(on))
        widget.setStyleSheet(LIT_ROW.replace("settingEditRow", widget.objectName()) if on else "")


# The two settings that are a switch of their own wherever settings are changed, never a row of the editor.
PVE_TITLE, PVE_TEXT = "Players can’t attack each other", "On: you play together (PvE).\nOff: players can fight and raid each other (PvP)."
FAMILY_TITLE, FAMILY_TEXT = "Steam Family Sharing", "On: friends who play a shared copy of ARK can join.\nOff: only people who own ARK can."
SWITCHES = (("serverPVE", PVE_TITLE, PVE_TEXT), ("AllowSharedConnections", FAMILY_TITLE, FAMILY_TEXT))


def not_in_profile(key):
    """A profile that doesn't name a switch's setting: what comes of it, in the row's own place."""
    return f"Not in this profile. A new world gets it {'on' if new_world_value(key) else 'off'}."


def new_world_value(key):
    """What a new world has a switch at when nothing else says so."""
    return NEW_WORLD.get(key) == "True"


class SwitchRows(QWidget):
    """PvE and Steam Family Sharing as switches above a settings editor (a world's Settings tab, a profile's
    settings card). ``whose`` ends each switch's accessible name ("this world"). ``edited(key, on)`` on a press
    only; show_values never emits. ``can_leave_out`` (a profile): a switch the profile doesn't name says what a
    new world gets, with Set it to put that value in."""

    edited = Signal(str, bool)
    named = Signal(str)          # Set it was pressed

    def __init__(self, whose, can_leave_out=False):
        super().__init__()
        from .setting_rows import Row
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        self.rows, self.toggles, self.set_it = {}, {}, {}
        for key, title, words in SWITCHES:
            toggle = Toggle(f"{title} for {whose}")
            toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            toggle.toggled.connect(lambda on, k=key: self.edited.emit(k, bool(on)))
            row = Row(title, why=words)
            row.setObjectName("switchRow")
            row.key = key
            if can_leave_out:
                put = self.set_it[key] = button("Set it", lambda _checked=False, k=key: self.named.emit(k), "link")
                put.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                put.setAccessibleName(f"Set {title} for {whose}")
                put.hide()
                row.controls.addWidget(put)
            row.controls.addWidget(toggle)
            box.addWidget(row)
            self.rows[key.casefold()] = row
            self.toggles[key] = toggle

    def show_values(self, values, enabled=True):
        """``values``: {key: on}. The switches follow without saying they were pressed."""
        for key, toggle in self.toggles.items():
            blocked = toggle.blockSignals(True)
            toggle.setChecked(bool(values.get(key)))
            toggle.blockSignals(blocked)
            toggle.setEnabled(bool(enabled))

    def show_left_out(self, keys):
        """The switches the profile doesn't name say so; the others say what they do."""
        for key, _title, _words in SWITCHES:
            out = key in keys
            self.set_it[key].setVisible(out)
            self.rows[key.casefold()].set_detail(not_in_profile(key) if out else "")

    def highlight(self, keys):
        """Mod Doctor's Open setting: the rows of the switches ``keys`` name are lit (the others dimmed).
        Returns (the rows lit, the keys that are no switch)."""
        rows, rest = [], []
        for key in keys or ():
            row = self.rows.get(key.casefold()) if isinstance(key, str) else None
            if row is None:
                rest.append(key)
            elif row not in rows:
                rows.append(row)
        for row in self.rows.values():
            light(row, row in rows)
        return rows, tuple(rest)

    def dim(self):
        for row in self.rows.values():
            light(row, False)


def switch_settings():
    """{key: its catalog Setting} for the switches."""
    known = catalog().settings
    return {key: known[key] for key, _title, _words in SWITCHES if key in known}


def dim_rows(rows):
    import shiboken6
    for row in rows:
        if shiboken6.isValid(row):
            row.set_highlight(False)
CANT_EMPTY = "This value comes with the play style. It can be changed, but not emptied."
NEEDS_UPDATE = "Resetting to game default needs a server update."


class _Removed:
    """An edit that takes a saved setting away (worlds/update sends null for it): the game's default again."""

    def __repr__(self):
        return "REMOVED"


REMOVED = _Removed()
STACK_BELOW = 600              # a row narrower than this puts its control under its words

# The categories: (icon, one line). Lines say what is inside, from the catalog's own rows.
CATEGORY_ICONS = {
    "Breeding": "Egg",
    "Creatures": "Paw",
    "Engrams & progression": "Book",
    "Loot & crafting": "Box",
    "Players": "Users",
    "PvP & rules": "Shield",
    "Server": "Cpu",
    "Spawns": "Sparkle",
    "Stats": "Chart",
    "Structures": "Hammer",
    "Taming": "Heart",
    "World": "Globe",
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

    def set_unit(self, unit):
        """"×" before the number (after it, it looked like a cross that empties the field), any other unit after it."""
        self.unit = label(unit, "small")
        self.unit.setParent(self)
        self.unit.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.unit.setVisible(bool(unit))
        room = self.unit.sizeHint().width() + 4 if unit else 0
        self.setTextMargins(room if unit == "×" else 0, 0, 0 if unit == "×" else room, 0)

    unit = None

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if self.unit is not None:
            self.unit.adjustSize()
            left = 13 if self.unit.text() == "×" else self.width() - self.unit.width() - 11
            self.unit.move(left, (self.height() - self.unit.height()) // 2)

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

    quiet = False   # True: it only shows a default nobody set (views/mod_form)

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
        lit = self.isEnabled() and not self.quiet
        painter.setBrush(QColor(COLORS["accent"] if lit else COLORS["muted"]))
        painter.drawRoundedRect(QRectF(left, middle - 2, max(0.0, x - left), 4), 2, 2)
        if self.mark is not None and self.minimum() <= self.mark <= self.maximum():
            mark_x = self._x(self.mark, left, width)
            painter.setPen(QPen(QColor(COLORS["secondary"]), 2))
            painter.drawLine(QPointF(mark_x, middle - 7), QPointF(mark_x, middle + 7))
        painter.setPen(QPen(QColor(COLORS["accent"] if lit else COLORS["muted"]), 2))
        painter.setBrush(QColor(COLORS["text"] if self.underMouse() or self.isSliderDown() else COLORS["surface"]))
        painter.drawEllipse(QPointF(x, middle), radius - 1, radius - 1)
        painter.end()


def set_toggle(toggle, on):
    """Show ``on`` without saying it changed; the knob still glides there."""
    blocked = toggle.blockSignals(True)
    toggle.setChecked(bool(on))
    toggle.blockSignals(blocked)
    toggle.knob.to(1.0 if on else 0.0, animate=toggle.isVisible())


class EditRow(QWidget):
    """The shape every setting's row has: the name with its "?" and what belongs to it on the left, the control in
    a column that lines up down the list, and one button that puts the setting back."""

    BACK, DEFAULT = "Undo this change", "Back to the game’s default"

    def __init__(self, name, why, parent=None):
        super().__init__(parent)
        self.setObjectName("settingEditRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)   # the thin line under each row
        self.toggle = None
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 12, 0, 12)
        self.outer.setSpacing(6)
        self.line = QBoxLayout(QBoxLayout.Direction.LeftToRight)   # under the words when the row is narrow
        self.line.setSpacing(24)
        self.words = QVBoxLayout()
        self.words.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.name = hinted(name, why, "row-heading") if why else label(name, "row-heading", wrap=True)
        self.why = self.name.mark if why else None   # the "?"
        head.addWidget(self.name, 1)   # as wide as its words (fit_width), so the tag follows the name
        self.mark = label("● Changed", "small")
        self.mark.setObjectName("changedMark")
        self.mark.setToolTip("Changed from where it started")
        head.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(0)   # only what the name leaves over: with a share of its own it took the name's room, and
        #                      "Time between matings" wrapped and was cut beside an empty half of the line
        self.words.addStretch(1)   # the words sit in the middle beside a taller control
        self.words.addLayout(head)
        self.words.addStretch(1)
        self.lines = []   # the wrapped lines under the name, each given the height it needs (fit_width)
        self.line.addLayout(self.words, 1)
        self.column = QWidget(self)
        self.column.setObjectName("settingControls")
        self.controls = QHBoxLayout(self.column)
        self.controls.setContentsMargins(0, 0, 0, 0)
        self.controls.setSpacing(8)
        self.stack = QVBoxLayout()
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.stack.setSpacing(2)
        self.controls.addLayout(self.stack, 1)   # in its widget before anything is shown or hidden: never a window
        self.reset = button("Reset", self.put_back, "link")   # a word: a round arrow is Refresh at the top (25 Dec)
        self.reset.setObjectName("resetSetting")
        self.reset.setToolTip(self.BACK)
        self.reset.setAccessibleName(f"Reset {name}")
        self.reset.setFixedWidth(RESET_WIDTH)
        keep = self.reset.sizePolicy()
        keep.setRetainSizeWhenHidden(True)   # the column keeps its place whether or not it was changed
        self.reset.setSizePolicy(keep)
        # Before the control: the room it keeps doesn't show there, and every control ends at the card's edge.
        self.controls.insertWidget(0, self.reset, 0, Qt.AlignmentFlag.AlignVCenter)
        self.line.addWidget(self.column, 0, Qt.AlignmentFlag.AlignVCenter)
        self.outer.addLayout(self.line)
        self.problem = label("", "error", wrap=True)
        self.problem.hide()
        self.outer.addWidget(self.problem)

    def under(self, text, name=""):
        """A line of small words under the name."""
        line = label(text, "small", wrap=True)
        if name:
            line.setObjectName(name)
        self.words.insertWidget(self.words.count() - 1, line)
        self.lines.append(line)
        return line

    def set_editable(self, on):
        """Off for a world somebody else owns: the values stay readable and the "?" still opens."""
        self.column.setEnabled(on)

    def set_highlight(self, on):
        """A calm light behind the row for a moment (Mod Doctor's Open setting): the row only, no motion."""
        if bool(self.property("lit")) != bool(on):
            self.setProperty("lit", bool(on))
            self.setStyleSheet(LIT_ROW if on else "")

    def fit_column(self, width):
        """The control column's width; under STACK_BELOW the controls go under the words, at full width. A switch
        always fits beside its words."""
        if self.toggle is not None:
            self.column.setFixedWidth(SWITCH_COLUMN)
            return
        stacked = width < STACK_BELOW
        direction = QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight
        if self.line.direction() != direction:
            self.line.setDirection(direction)
            self.line.setSpacing(10 if stacked else 24)
            self.controls.removeWidget(self.reset)
            self.controls.insertWidget(1 if stacked else 0, self.reset, 0, Qt.AlignmentFlag.AlignVCenter)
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
        margins = self.outer.contentsMargins()
        width -= margins.left() + margins.right()
        if width <= 0:
            return
        if width != getattr(self, "_fitted", None):
            self._fitted = width
            self.fit_column(width)
        # A wrapped line inside a row with a control beside it isn't given its height by Qt's layouts:
        # ask for it, so a long line is never cut at its last line.
        # The words' width is the row's less the control column: the labels' own width is still the old one here.
        stacked = width < STACK_BELOW and self.toggle is None
        words = width - (0 if stacked else self.column.minimumWidth() + 24)
        if words <= 40:
            return
        head = words - (self.mark.sizeHint().width() + 8 if not self.mark.isHidden() else 0)
        whole = (self.name.sizeHint().width() if self.why is not None
                 else self.name.fontMetrics().horizontalAdvance(QLabel.text(self.name)) + 4)
        widest = max(40, min(whole, head))
        if self.name.maximumWidth() != widest:
            self.name.setMaximumWidth(widest)
        need = self.name.heightForWidth(widest) if self.why is not None else wrapped_height(self.name, widest)
        if need > 0 and self.name.minimumHeight() != need:
            self.name.setMinimumHeight(need)
        for line in self.lines:
            need = wrapped_height(line, words)
            if need > 0 and line.minimumHeight() != need:
                line.setMinimumHeight(need)

    def refit(self):
        margins = self.outer.contentsMargins()
        self.fit_width((getattr(self, "_fitted", None) or self.width() - margins.left() - margins.right())
                       + margins.left() + margins.right())


class SettingEditRow(EditRow):
    """One setting: words on the left, its control in the right column, a Changed tag and a reset once changed."""

    edited = Signal(str, object)   # key, typed value (or None: back to where it started)

    def __init__(self, setting, start, current, parent=None, unset=None, removal=None):
        """``unset``: nobody set this setting (``start`` is then only the game's default, or None): its number
        field shows empty. Left out, a setting counts as set whenever ``start`` is a value.
        ``removal``: what emptying a field with a saved value does. "send": the edit is REMOVED (a world on
        sharever.app: the key is taken away). "refused": the site can't do that yet, the value stays and the row
        says so. None (New world, where the value is the play style's): the game's default is sent in its place.
        ``current`` may be REMOVED: an emptied field waiting for Save."""
        self.title = name_of(setting)
        empty = empty_note(setting) if setting.type in ("float", "integer") else ""   # where the game has no value
        super().__init__(self.title, "\n".join(part for part in (why_of(setting, plain), empty) if part), parent)
        self.setting, self.start, self.removal = setting, start, removal
        self.flipped = flipped(setting.key)
        self.unset = start is None if unset is None else bool(unset)
        self.slider = self.box = self.field = self.spec = self.toggle = None
        if removal is not None:
            self.mark.setText(NOT_SAVED)
            self.mark.setToolTip("Waits for Save changes")
        # What the typed value does in the game ("No limit", "Off"): visible words under the field.
        self.hint = label("", "small", wrap=True)
        self.hint.setObjectName("valueHint")
        self.hint.hide()
        self.stack.addWidget(self.make_control(setting, self.value_now(current)))
        self.stack.addWidget(self.hint)
        if self.box is not None and not self.box.is_empty():
            self.show_hint(value_hint(setting, self.box.value()))
        self.fit_width(parent.width() if parent is not None and parent.width() > 0 else 900)
        self.show_changed(self.is_changed(current))

    def value_now(self, current):
        """What the control shows for ``current`` (the edit waiting, REMOVED or None)."""
        removed, current = current is REMOVED, None if current is REMOVED else current
        if current is None and (self.unset or removed) and self.setting.type in ("float", "integer"):
            return None   # not set: an empty field with the game's default in grey, never a 0
        if removed:
            return self.default_value()
        return current if current is not None else self.start

    def is_changed(self, current):
        return current is REMOVED or (current is not None and current != self.start)

    def show_current(self, current, start=None, unset=None, removal=None):
        """The value another row or a save gave this setting, shown without saying it changed. ``start`` and
        ``unset`` when what is saved changed too."""
        if unset is not None:
            self.start, self.unset, self.removal = start, bool(unset), removal
        value = self.value_now(current)
        self.problem.hide()
        if self.toggle is not None:
            set_toggle(self.toggle, bool(value) != self.flipped)
        elif self.box is not None:
            self.widen(value)
            self.box.set_silently(value)
            self.sync_slider()
            self.show_hint("" if value is None else value_hint(self.setting, self.box.value()))
        elif self.field is not None:
            self.field.setText("" if value is None else str(value))
        self.show_changed(self.is_changed(current))

    def widen(self, value):
        """The slider reaches ``value`` when it lies past its usual range."""
        spec = spec_for(self.setting, value, self.start) if self.slider is not None else None
        if spec is not None and spec != self.spec:
            self.spec = spec
            blocked = self.slider.blockSignals(True)
            self.slider.setRange(*spec.positions())
            self.slider.mark = spec.to_position(spec.mark) if spec.mark is not None else None
            self.slider.blockSignals(blocked)

    def fit_width(self, width):
        super().fit_width(width)
        if not self.hint.isHidden():
            self.fit_hint()

    # The control for its type
    def make_control(self, setting, value):
        kind = setting.type
        if kind == "boolean":
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(0, 0, 0, 0)
            line.addStretch(1)
            control = Toggle(self.title)
            control.setChecked(bool(value) != self.flipped)
            control.toggled.connect(lambda on: self.take(bool(on) != self.flipped))
            line.addWidget(control)
            self.toggle = control
            return holder
        if kind in ("float", "integer"):
            return self.number_control(setting, value)
        field = QLineEdit("" if value is None else str(value))
        field.setMaxLength(500)
        field.setAccessibleName(self.title)
        field.setPlaceholderText("Not set")
        field.editingFinished.connect(lambda: self.take(field.text()))
        self.field = field
        return field

    def number_control(self, setting, value):
        integer = setting.type == "integer"
        fallback = default_number(setting)   # what an empty field stands for: the slider rests there
        box = NumberBox(integer, int(fallback) if integer and fallback is not None else fallback)
        box.setAccessibleName(self.title)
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
            slider.setAccessibleName(f"{self.title} slider")
            slider.setPageStep(max(1, (high_position - low_position) // 10))

            def slid(position):
                moved = self.spec.to_value(position, integer)
                # The box's exact value stays while it fits; an empty box takes the slider's.
                if box.is_empty() or self.spec.to_position(float(box.value())) != position:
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
        room = (self.column.width() if self.column.width() > 100 else CONTROL_MIN) - RESET_WIDTH - 8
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

    def is_default(self):
        """Whether the row shows the game's own value (or none it knows)."""
        if self.box is not None and self.box.is_empty():
            return True
        default = self.default_value()
        if default is None:
            return True
        if self.toggle is not None:
            return (self.toggle.isChecked() != self.flipped) == default
        return self.box is None or self.box.value() == default

    def show_changed(self, changed):
        if self.mark.isHidden() == changed:
            self.mark.setVisible(changed)
            self.refit()   # the name's room changed with the tag
        # New world's play style is where its settings start: there the button only undoes a change.
        self.reset.setVisible(changed or (self.removal is not None and not self.is_default()))
        self.reset.setToolTip(self.BACK if changed else self.DEFAULT)

    def put_back(self):
        """The row's one button: undoes a change that isn't saved; else back to the game's own value."""
        if not self.mark.isHidden():
            self.reset_value()
        elif self.toggle is not None:
            self.toggle.setChecked(self.default_value() != self.flipped)
        elif self.box is not None:
            self.box.setValue(None)

    def reset_value(self):
        start = self.start
        if self.toggle is not None:
            self.toggle.setChecked(bool(start) != self.flipped)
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
    HELP = "How many engram points a player gets at each level."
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
        self.name = hinted(self.setting.label or ENGRAM_KEY, self.HELP, "row-heading")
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
            self.summary.setText(f"{count} line{'' if count == 1 else 's'} in Game.ini, for level{' 1' if count == 1 else f's 1 to {count}'}. "
                                 "ARK needs one for every player level.")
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


def search_settings(settings, typed):
    """The ``settings`` a search finds, best match first."""
    return find_settings(settings, typed)


def engram_matches(typed):
    """A search finds Engram points per level by its name, its key, its Help line or another word for it."""
    return bool(find_settings([catalog().setting(ENGRAM_KEY)], typed))


def start_value(setting, base):
    """Where a setting starts: the preset's value, else the game's documented default."""
    if setting.key in base:
        return base[setting.key]
    try:
        return typed_value(setting, setting.default) if setting.default is not None else None
    except ValueError:
        return None
