"""One mod's own settings as a form (0.6, mod_descriptor's data): the same one from a world's Mods tab, a mod list
and New world.

The easy settings come first; the others are under More settings. A setting nobody set says so, with the mod's own
default where a source states it, and only what the player changes is written: ``changes()`` names those lines and
nothing else. The form never saves by itself: the page that opened it takes the changes, or gives it a ``saver``
that answers with ``saved_now`` or ``refused`` (the form then stays open with everything in it)."""

import math

import shiboken6
from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..components import MEDIUM, Dialog, FoldCard, Toggle, WrapLink, button, divider, label, repolish, set_shown
from ..layouts import widget_at
from ..mod_descriptor import line_infos
from ..mod_lines import ModLines, shown
from ..theme import Select
from .settings_editor import NumberBox, ValueSlider

WRITES = "Only what you change here is written. Everything else keeps the mod’s own default."
UNSET = "Not set (the mod’s own default)"
BACK = "Use the mod’s own default"
MORE = "More settings"
OTHER_LINES = "Other lines of this mod"
OTHER_LINES_NOTE = "Connect doesn’t know what these do. They stay as they are."
IN_THE_GAME = "This mod is set in the game:"
CHECK = "Check the setting marked in the form."
SAVING = "Saving…"
OTHERS_MAX, TEXT_MAX = 40, 160      # other lines listed, and how much of a long one
SLIDER_STEPS = 300                  # stops on a slider at most


# A value in words -------------------------------------------------------------------------------------------------
def value_words(field, value):
    """A control's value in words: "On", "2.5", "0 (no wait)", a choice's label."""
    if field.type == "bool":
        return "On" if value else "Off"
    if field.type == "choice":
        return next((name for choice, name in field.choices if choice == value), str(value))
    if field.type == "list":
        return ", ".join(str(item) for item in value)
    if field.type in ("int", "float"):
        words = f"{value:.6f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)
        return f"{words} ({field.zero_means})" if field.zero_means and not value else words
    return str(value)


def default_value(field):
    """The source's value as the control shows it, or None when no source states one."""
    if field.default is None:
        return None
    if field.type == "bool":
        return (not field.default) if field.invert else bool(field.default)
    if field.type == "list":
        return tuple(field.default) if isinstance(field.default, (list, tuple)) else shown(field, field.default)
    return field.default


def default_words(field):
    """ "Default: 5", or "" when no source states one."""
    value = default_value(field)
    if value is None:
        return ""
    words = value_words(field, value)
    return f"Default: {words}"


def short(text, limit=TEXT_MAX):
    return text if len(text) <= limit else text[:limit - 1] + "…"


# Controls ---------------------------------------------------------------------------------------------------------
class Stops:
    """The values a slider stops at, from ``low`` to ``high``: whole steps, and both ends."""

    def __init__(self, low, high, step=None, integer=False):
        self.low, self.high, self.integer = low, high, integer
        if step is None:
            step = 10.0 ** math.floor(math.log10((high - low) / SLIDER_STEPS))
            step = next(step * times for times in (1, 2, 5, 10) if (high - low) / (step * times) <= SLIDER_STEPS)
            step = max(step, 1 if integer else 0.1)
        self.step = step
        self.first = math.floor(round(low / step, 6))
        self.count = max(1, math.ceil(round(high / step, 6)) - self.first)

    def value(self, position):
        value = min(self.high, max(self.low, round((self.first + position) * self.step, 6)))
        return int(value) if self.integer else value

    def position(self, value):
        if value <= self.low:
            return 0
        return self.count if value >= self.high else min(self.count, max(0, round(value / self.step) - self.first))


class Choice(Select):
    """A choice whose wheel scrolls the form, never the value."""

    def wheelEvent(self, event):   # noqa: N802
        event.ignore()


class FieldRow(QWidget):
    """One setting: its name, its sentence, whether it is set, and its control. ``state``: "kept" (as the line has
    it), "set" (the player chose ``value``) or "cleared" (back to the mod's default)."""

    edited = Signal()

    def __init__(self, field, lines, read_only=False, shared=""):
        super().__init__()
        self.field, self.lines, self.read_only = field, lines, read_only
        self.state, self.value = "kept", None
        self.grey, self.aside, self.filling = "", None, False
        self.slider = self.stops = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 10, 0, 10)
        column.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label(field.label, "row-title", wrap=True)
        words.addWidget(self.title)
        if field.hint:
            words.addWidget(label(field.hint, "small", wrap=True))
        if shared:
            words.addWidget(label(shared, "small", wrap=True))
        top.addLayout(words, 1)
        column.addLayout(top)
        self.control = getattr(self, f"_{field.type}")(top, column)
        self.control.setAccessibleName(field.label)
        self.control.setAccessibleDescription(field.hint)
        foot = QHBoxLayout()
        foot.setSpacing(12)
        self.note = label("", "small", wrap=True)
        foot.addWidget(self.note, 1)
        self.back = button(BACK, self.clear, "link")
        self.back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.back.setAccessibleName(f"{BACK}: {field.label}")
        policy = self.back.sizePolicy()
        policy.setRetainSizeWhenHidden(True)   # the row keeps its height when this comes and goes
        self.back.setSizePolicy(policy)
        foot.addWidget(self.back, 0, Qt.AlignmentFlag.AlignVCenter)
        column.addLayout(foot)
        self.problem = label("", "warning-small", wrap=True)
        self.problem.hide()
        column.addWidget(self.problem)
        self.show_value()

    # The controls, one per type
    def _bool(self, top, _column):
        control = Toggle(self.field.label)
        control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        control.toggled.connect(self.take)
        top.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        return control

    def _int(self, top, column):
        field = self.field
        control = NumberBox(field.type == "int")
        control.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        control.setFixedWidth(112)
        control.valueChanged.connect(self.take)
        end = field.high if field.soft_high is None else field.soft_high
        line = top
        if field.low is not None and end is not None:
            self.slider = ValueSlider()
            self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.slider.setAccessibleName(field.label)
            self.slider.valueChanged.connect(self.slid)
            line = QHBoxLayout()
            line.setSpacing(12)
            line.addWidget(self.slider, 1)
            column.addLayout(line)
        line.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        if field.unit:
            line.addWidget(label(field.unit, "small"), 0, Qt.AlignmentFlag.AlignVCenter)
        return control

    _float = _int

    def _choice(self, top, _column):
        control = Choice()
        control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        control.setFixedWidth(220)
        control.addItem("Not set", None)
        for value, name in self.field.choices:
            control.addItem(name, value)
        control.currentIndexChanged.connect(lambda _index: self.take(control.currentData()))
        top.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        return control

    def _text(self, _top, column):
        control = QLineEdit()
        control.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        control.setMaxLength(500)
        if self.field.type == "list":
            control.setPlaceholderText("Commas between them")
        control.textEdited.connect(lambda text: self.take(text if text.strip() else None))
        column.addWidget(control)
        return control

    _list = _text

    # What it has
    @property
    def text(self):
        """The line's text as it was read, or None."""
        return self.lines.get(self.field)

    def now(self):
        """The value it has, or None while it isn't set or the control can't show it."""
        if self.state != "kept":
            return self.value if self.state == "set" else None
        return None if self.text is None else shown(self.field, self.text)

    def is_set(self):
        return self.state == "set" or self.state == "kept" and self.text is not None

    def take(self, value):
        """The player changed the control (None: emptied)."""
        if self.filling or self.read_only:
            return
        self.state, self.value = ("cleared", None) if value is None else ("set", value)
        self.show_value(typed=self.field.type in ("text", "list"))
        self.edited.emit()

    def slid(self, position):
        if not self.filling:
            self.take(self.stops.value(position))

    def clear(self):
        self.take(None)
        self.show_value()   # a text field's words go too

    def settle(self):
        """A number still being typed counts."""
        if isinstance(self.control, NumberBox) and self.control.isEnabled():
            self.control.commit()

    def changes(self):
        """{(file, section, key): text or None}: what the player changed here. Raises ValueError with why not."""
        if self.state == "kept" or self.grey:
            return {}
        if self.state == "cleared":
            return self.lines.changes(self.field, None)
        return self.lines.changes(self.field, self.value)

    def rebase(self, lines):
        """The lines were read again: what the player changed stays, the rest shows what is there now."""
        self.lines = lines
        self.show_value()

    # Showing it
    def show_value(self, typed=False):
        field, value = self.field, self.now()
        usual = default_value(field)
        self.filling = True
        try:
            if field.type == "bool":
                self.control.setChecked(bool(usual if value is None else value))
            elif field.type in ("int", "float"):
                self.control.set_silently(value)
                self.control.setPlaceholderText("" if usual is None else value_words(field, usual).split(" ")[0])
                self._show_slider(value, usual)
            elif field.type == "choice":
                self.control.setCurrentIndex(max(0, self.control.findData(value)))
            elif not typed:
                self.control.setText("" if value is None else value_words(field, value))
                self.control.setCursorPosition(0)
        finally:
            self.filling = False
        self.show_words()

    def _show_slider(self, value, usual):
        if self.slider is None:
            return
        field = self.field
        end = field.high if field.soft_high is None else field.soft_high
        there = [number for number in (value, usual) if number is not None and number > end
                 and (field.high is None or number <= field.high)]
        end = max([end, *there])
        if self.stops is None or not self.slider.isSliderDown() and self.stops.high != end:
            self.stops = Stops(field.low, end, field.step, field.type == "int")
            self.slider.setRange(0, self.stops.count)
        self.slider.mark = None if usual is None else self.stops.position(usual)
        at = value if value is not None else usual
        if not self.slider.isSliderDown():
            self.slider.setValue(0 if at is None else self.stops.position(at))
        self.slider.update()

    def show_words(self):
        usual = default_words(self.field)
        if self.grey:
            words = self.grey
        elif not self.is_set():
            words = f"Not set · {usual}" if usual else UNSET
        elif self.now() is None:
            words = f"Set to “{short(self.text, 60)}”"
        elif self.field.type in ("int", "float") and self.field.zero_means and not self.now():
            words = f"Set · 0 means {self.field.zero_means}"
        else:
            words = f"Set · {usual}" if usual else "Set"
        self.note.setText(words)
        self.back.setVisible(self.is_set() and not self.read_only and not self.grey)
        problem = ""
        try:
            self.changes()
        except ValueError as error:
            problem = str(error)
        self.problem.setText(problem)
        set_shown(self.problem, bool(problem))
        on = not self.read_only and not self.grey
        for control in (self.control, self.slider):
            if control is not None:
                control.setEnabled(on)
                control.quiet = not self.is_set()   # a switch or slider that only shows the default is paler
                control.update()

    def set_grey(self, reason):
        """It doesn't count now, and says why. Its line stays as it is: what the player changed here before waits
        until it counts again."""
        if reason == self.grey:
            return
        if reason and not self.grey:
            self.aside = (self.state, self.value)
            self.state, self.value = "kept", None
        elif not reason and self.aside is not None:
            (self.state, self.value), self.aside = self.aside, None
        self.grey = reason
        self.title.setProperty("role", "row-title" if not reason else "muted")
        repolish(self.title)
        self.show_value()


class More(FoldCard):
    """More settings: opens at once, as the dialog takes its new size with it."""

    def __init__(self, rows):
        count = f"{len(rows)} more setting" + ("" if len(rows) == 1 else "s")
        super().__init__("gear", MORE, count, rows, body_margins=(20, 0, 20, 8), head_margins=(16, 12, 16, 12))

    def set_expanded(self, expanded, animate=False):
        super().set_expanded(expanded, animate=False)


# The form ---------------------------------------------------------------------------------------------------------
class ModFieldsDialog(Dialog):
    """One mod's settings. ``lines``: the ModLines they are read from, or {key: text} of the mod's own section.
    ``detail``: words of the page under the title. ``mods``: the Workshop numbers of the list the mod is in, to
    name another mod that uses the same line. ``saver(changes, form)`` saves them while the form waits."""

    WIDTH = MEDIUM
    MAX_WIDTH = MEDIUM

    def __init__(self, parent, info, lines, features_available=False, *, detail=WRITES, read_only=False, mods=(),
                 saver=None):
        super().__init__(parent, info.name, detail, confirm="Close" if read_only else "Save",
                         cancel=None if read_only else "Discard", header_icon="puzzle")
        if not isinstance(lines, ModLines):
            lines = ModLines((info.file, info.section, key, text) for key, text in dict(lines).items())
        self.info, self.lines, self.read_only, self.saver = info, lines, read_only, saver
        self.waiting = self.sent = False
        if not features_available:
            from ..ark_profiles import GATED
            self.body.addWidget(label(GATED, "small", wrap=True))
        if info.steps:
            self.body.addWidget(label("In the game: " + info.in_game_note, "small", wrap=True))
        self.rows = [FieldRow(field, lines, read_only, self._shared(field, mods)) for field in info.fields]
        self.controls = {row.field.key: row.control for row in self.rows}
        easy = [row for row in self.rows if row.field.tier == "easy"] or self.rows
        more = [row for row in self.rows if row not in easy]
        box = QVBoxLayout()
        box.setSpacing(0)
        for index, row in enumerate(easy):
            if index:
                box.addWidget(divider())
            box.addWidget(row)
        self.body.addLayout(box)
        self.more = None
        if more:
            self.more = More(more)
            self.more.toggled.connect(lambda _open: self.refit())
            self.body.addWidget(self.more)
        self.others = QWidget()
        self.others_box = QVBoxLayout(self.others)
        self.others_box.setContentsMargins(0, 6, 0, 0)
        self.others_box.setSpacing(3)
        self.body.addWidget(self.others)
        self.show_others()
        # Beside the buttons, so it is in view wherever the form is scrolled to
        self.said = label("", "warning-small", wrap=True)
        self.actions.insertWidget(0, self.said, 1)
        for row in self.rows:
            row.edited.connect(self.follow)
        for control in (self.confirm_button, self.cancel_button):
            if control is not None:
                control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.show_grey()
        self.follow_save()

    @property
    def values(self):
        """{key: text} of the mod's own section, as the form was opened (or read again)."""
        place = (self.info.file, self.info.section.casefold())
        return {key: value for file, section, key, value in self.lines.rows if (file, section.casefold()) == place}

    def _shared(self, field, mods):
        names = [other.name for other in line_infos(field.file, field.section, field.key)
                 if other.workshop_id != self.info.workshop_id and other.workshop_id in {str(mod) for mod in mods}]
        return f"Also used by {' and '.join(names)}: one value for all of them." if names else ""

    def show_others(self):
        """The lines in the mod's sections that no form knows, as plain text."""
        from ..ini_safety import is_secret
        while self.others_box.count():
            widget = widget_at(self.others_box, 0)
            self.others_box.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        found = self.lines.unknown(self.info)
        if found:
            self.others_box.addWidget(label(OTHER_LINES, "row-title"))
            self.others_box.addWidget(label(OTHER_LINES_NOTE, "small", wrap=True))
        for _file, _section, key, value in found[:OTHERS_MAX]:
            self.others_box.addWidget(label(short(f"{key}={'…' if is_secret(key, value) else value}"), "small", wrap=True))
        if len(found) > OTHERS_MAX:
            self.others_box.addWidget(label(f"and {len(found) - OTHERS_MAX} more", "small"))
        for index in range(self.others_box.count()):   # at once: the dialog measures itself right after this
            widget_at(self.others_box, index).show()
        set_shown(self.others, bool(found))

    # A setting that counts only with another one
    def show_grey(self):
        by_key = {row.field.key.casefold(): row for row in self.rows}
        for row in self.rows:
            reason = ""
            for key, wanted in row.field.depends_on:
                other = by_key.get(key.casefold())
                if other is None:
                    continue
                need = (not wanted) if other.field.type == "bool" and other.field.invert else wanted
                now = other.now()
                if now is None and not other.is_set():
                    now = default_value(other.field)
                if now is not None and now != need:
                    words = value_words(other.field, need)
                    words = words.lower() if other.field.type == "bool" else words
                    reason = f"Only counts while “{other.field.label}” is {words}."
                    break
            row.set_grey(reason)

    def follow(self):
        self.show_grey()
        self.follow_save()
        if self.said.text() and not self.waiting:
            self.said.setText("")

    # Saving
    def follow_save(self):
        """Save is there once something is changed (also something that can't be saved: Save then says why)."""
        if not self.read_only and not self.waiting:
            self.confirm_button.setEnabled(bool(self.problems() or self.changes()))

    def problems(self):
        """[(row, why not)] of what can't be saved as it is."""
        found = []
        for row in self.rows:
            try:
                row.changes()
            except ValueError as error:
                found.append((row, str(error)))
        return found

    def changes(self):
        """{(file, section, key): text, or None to take the line out}: only what the player changed."""
        found = {}
        for row in self.rows:
            found.update(row.changes())
        return found

    def accept(self):
        if self.waiting:
            return
        if self.read_only:
            super().accept()
            return
        for row in self.rows:
            row.settle()
        wrong = self.problems()
        if wrong:
            row = wrong[0][0]
            if self.more is not None and row in self.more.rows:
                self.more.set_expanded(True)
            self.say(CHECK)
            if self.scroller is not None:
                self.scroller.ensureWidgetVisible(row, 0, 24)
            return
        changes = self.changes()
        if not changes or self.saver is None:
            super().accept()
            return
        self.wait(True)
        self.sent = True
        self.saver(changes, self)

    def wait(self, on):
        self.waiting = on
        if on:
            self.confirm_button.setEnabled(False)
        else:
            self.follow_save()
        for row in self.rows:
            row.setEnabled(not on)
        self.say(SAVING if on else "", "small")

    def say(self, words, role="warning-small"):
        self.said.setProperty("role", role)
        repolish(self.said)
        self.said.setText(words)
        self.refit()

    def saved_now(self):
        """The save went through: the form closes (when it is still open)."""
        if shiboken6.isValid(self) and self.waiting:
            self.wait(False)
            super().accept()

    def refused(self, words, lines=None):
        """The save didn't go through: the form stays with everything in it. ``lines``: what is there now, when it
        was read again. False when the form isn't open any more: the page then says it itself."""
        if not shiboken6.isValid(self) or not self.waiting:
            return False
        self.sent = False
        self.wait(False)
        if lines is not None:
            self.lines = lines
            for row in self.rows:
                row.rebase(lines)
            self.show_others()
            self.show_grey()
        self.say(words)
        return True

    def reject(self):
        self.waiting = False   # an answer that comes later is said by the page
        super().reject()

    # Its size and place: inside Connect's window, and on the screen
    def room(self, screen):
        host = self.host()
        room = super().room(screen)
        return room if host is None else min(room, max(440, host.height() - 24))

    def refit(self):
        if self.isVisible():
            self.fit()
            self.place()

    def place(self):
        host = self.host()
        if host is not None:
            centre = host.mapToGlobal(host.rect().center())
            self.target = QPoint(centre.x() - self.width() // 2, centre.y() - self.height() // 2)
        if self.target is None:
            return
        area = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        room = QSize(area.width() - self.width(), area.height() - self.height())
        self.target = QPoint(min(area.left() + max(0, room.width()), max(area.left(), self.target.x())),
                             min(area.top() + max(0, room.height()), max(area.top(), self.target.y())))
        self.move(self.target)

    def showEvent(self, event):   # noqa: N802
        super().showEvent(event)
        self.place()


def mod_note(parent, info, there=None, go=None):
    """A mod without settings here: why, or the steps that set it in the game. ``there``: the ModInfo whose page
    holds its settings, opened by ``go`` with one link."""
    dialog = Dialog(parent, info.name, info.no_settings or IN_THE_GAME, confirm="Close", cancel=None,
                    header_icon="puzzle")
    dialog.info, dialog.link = info, None
    if info.no_settings and info.steps:
        dialog.body.addWidget(label(IN_THE_GAME, "body", wrap=True))
    for number, step in enumerate(info.steps, 1):
        dialog.body.addWidget(label(step if len(info.steps) == 1 else f"{number}. {step}", "body", wrap=True))
    went = []
    if there is not None and go is not None:
        dialog.link = WrapLink(f"Open the settings of {there.name}", lambda: (went.append(True), dialog.accept()),
                               "Settings")
        dialog.link.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dialog.body.addWidget(dialog.link, 0, Qt.AlignmentFlag.AlignLeft)
    dialog.confirm_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    dialog.exec()
    return go() if went else False


__all__ = ["FieldRow", "ModFieldsDialog", "Stops", "default_words", "mod_note", "value_words"]
