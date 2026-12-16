"""Every ARK setting, editable (build13, András: "Custom, where every setting can be set right here"; the
presets are only starting points). Used under New world's How it plays, prefilled with the chosen preset.

One category at a time (a list of the twelve), or every match for a search; a category's rows are built the first
time it is shown and kept, so opening the editor stays cheap. Each row: the setting's name and Help line, its
control (a switch, a number box, a slider where the catalog suggests a range, or one line of text) and, once
changed from where it started, a "Changed" mark and a reset. Values are checked with the same rules
sharever.app uses (ark_catalog.typed_value); a value it would refuse shows its reason under the row and is not
kept.
"""

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QHBoxLayout, QLineEdit, QSlider, QSpinBox,
                               QVBoxLayout, QWidget)

from ..ark_catalog import CATEGORIES, catalog, plain, typed_value
from ..components import Toggle, button, label

NUMBER_LIMIT = 1_000_000_000   # where the catalog gives no range: the box still has to stop somewhere
SEARCH_LIMIT = 60              # rows a search shows at most
SEARCH_DELAY_MS = 120          # typing settles before the list changes
LEFT_OUT = ("serverPVE", "AllowSharedConnections")   # these have their own switches above the editor


def start_value(setting, base):
    """Where a setting starts: the preset's value, else the game's documented default."""
    if setting.key in base:
        return base[setting.key]
    try:
        return typed_value(setting, setting.default) if setting.default is not None else None
    except ValueError:
        return None


class SettingEditRow(QWidget):
    """One setting: words on the left, its control on the right, a Changed mark and a reset once changed."""

    edited = Signal(str, object)   # key, typed value (or None: back to where it started)

    def __init__(self, setting, start, current):
        super().__init__()
        self.setting, self.start = setting, start
        self.setObjectName("settingEditRow")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 10, 0, 10)
        outer.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.name = label(setting.label or setting.key, "row-heading", wrap=True)
        head.addWidget(self.name, 1)
        self.mark = label("Changed", "chip")
        self.mark.setObjectName("changedMark")
        head.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignVCenter)
        words.addLayout(head)
        self.help = None
        if setting.help:
            self.help = label(plain(setting.help), "small", wrap=True)
            words.addWidget(self.help)
        row.addLayout(words, 1)
        self.control = self.make_control(setting, current if current is not None else start)
        row.addWidget(self.control, 0, Qt.AlignmentFlag.AlignVCenter)
        self.reset = button("Reset", self.reset_value, "ghost")
        self.reset.setToolTip("Back to where it started")
        self.reset.setAccessibleName(f"Reset {setting.label or setting.key}")
        row.addWidget(self.reset, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(row)
        self.problem = label("", "error", wrap=True)
        self.problem.hide()
        outer.addWidget(self.problem)
        self.show_changed(current is not None and current != start)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        # A wrapped line inside a row with a control beside it isn't given its height by Qt's layouts:
        # ask for it, so a long Help line is never cut at its last line.
        for line in (self.name, self.help):
            if line is not None and line.width() > 0:
                need = line.heightForWidth(line.width())
                if need > 0 and line.minimumHeight() != need:
                    line.setMinimumHeight(need)

    # The control for its type
    def make_control(self, setting, value):
        kind = setting.type
        if kind == "boolean":
            control = Toggle(setting.label or setting.key)
            control.setChecked(bool(value))
            control.toggled.connect(lambda on: self.take(bool(on)))
            return control
        if kind in ("float", "integer"):
            low, high = setting.engine_range or (None, None)
            low = -NUMBER_LIMIT if low is None else low
            high = NUMBER_LIMIT if high is None else high
            box = QSpinBox() if kind == "integer" else QDoubleSpinBox()
            if kind == "float":
                box.setDecimals(4)
            box.setRange(int(low) if kind == "integer" else float(low), int(high) if kind == "integer" else float(high))
            box.setKeyboardTracking(False)   # a value is taken when typing settles, not per key
            box.setAccessibleName(setting.label or setting.key)
            box.setMinimumWidth(130)
            if value is not None:
                box.setValue(int(value) if kind == "integer" else float(value))
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(10)
            self.slider = None
            if setting.suggested:   # the catalog's slider spec: (low, high, step)
                s_low, s_high, step = setting.suggested
                scale = 1 / step if step else 1
                slider = QSlider(Qt.Orientation.Horizontal)
                slider.setRange(round(s_low * scale), round(s_high * scale))
                slider.setFixedWidth(160)
                slider.setAccessibleName(f"{setting.label or setting.key} slider")
                if value is not None:
                    slider.setValue(round(float(value) * scale))
                slider.valueChanged.connect(lambda v: box.setValue(v / scale))
                box.valueChanged.connect(lambda v: slider.blockSignals(True) or slider.setValue(round(v * scale))
                                         or slider.blockSignals(False))
                line.addWidget(slider)
                self.slider = slider
            box.valueChanged.connect(lambda v: self.take(v))
            line.addWidget(box)
            self.box = box
            return holder
        field = QLineEdit("" if value is None else str(value))
        field.setMaxLength(500)
        field.setMinimumWidth(220)
        field.setAccessibleName(setting.label or setting.key)
        field.editingFinished.connect(lambda: self.take(field.text()))
        self.field = field
        return field

    def take(self, value):
        try:
            typed = typed_value(self.setting, value)
        except ValueError as reason:
            self.problem.setText(str(reason))
            self.problem.show()
            return
        self.problem.hide()
        changed = typed != self.start
        self.show_changed(changed)
        self.edited.emit(self.setting.key, typed if changed else None)

    def show_changed(self, changed):
        self.mark.setVisible(changed)
        self.reset.setVisible(changed)

    def reset_value(self):
        start = self.start
        if self.setting.type == "boolean":
            self.control.setChecked(bool(start))
        elif self.setting.type in ("float", "integer") and start is not None:
            self.box.setValue(start)
        elif hasattr(self, "field"):
            self.field.setText("" if start is None else str(start))
            self.take(self.field.text())
        self.show_changed(False)
        self.edited.emit(self.setting.key, None)


class SettingsEditor(QWidget):
    """Every form setting of the catalog, for one map, starting from ``base`` (the preset's values)."""

    changed = Signal(dict)   # {key: typed value} where the player moved away from the start

    def __init__(self, map_id=None, base=None, edits=None):
        super().__init__()
        self.catalog = catalog()
        self.map_id = map_id
        self.base = dict(base or {})
        self.edits = dict(edits or {})
        self.rows = {}       # key -> SettingEditRow, built once
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search all settings")
        self.search.setAccessibleName("Search all settings")
        self.search.setClearButtonEnabled(True)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(SEARCH_DELAY_MS)
        self.timer.timeout.connect(self.show_list)
        self.search.textChanged.connect(lambda _text: self.timer.start())
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(self.search, 1)
        self.categories = QComboBox()   # twelve names: a list that never runs off the edge
        self.categories.setAccessibleName("Settings category")
        for name in CATEGORIES:
            self.categories.addItem(name)
        self.categories.currentTextChanged.connect(self.show_category)
        top.addWidget(self.categories)
        outer.addLayout(top)
        self.note = label("", "small", wrap=True)
        outer.addWidget(self.note)
        self.list = QWidget()
        self.list_layout = QVBoxLayout(self.list)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        outer.addWidget(self.list)
        self.category = None
        self.show_category(CATEGORIES[0])

    # The settings this map can use
    def settings(self):
        return [item for item in self.catalog.form(self.map_id) if item.key not in LEFT_OUT]

    def row(self, setting):
        row = self.rows.get(setting.key)
        if row is None:
            row = SettingEditRow(setting, start_value(setting, self.base), self.edits.get(setting.key))
            row.edited.connect(self.take)
            self.rows[setting.key] = row
        return row

    def show_rows(self, settings):
        for index in reversed(range(self.list_layout.count())):
            widget = self.list_layout.itemAt(index).widget()
            if widget is not None:
                widget.hide()
                self.list_layout.removeWidget(widget)
        for setting in settings:
            row = self.row(setting)
            self.list_layout.addWidget(row)
            row.show()

    def show_category(self, name):
        if self.search.text().strip():
            return self.show_list()
        self.category = name
        rows = [item for item in self.settings() if item.category == name]
        self.note.setText(f"{len(rows)} setting{'' if len(rows) == 1 else 's'} in {name}")
        self.show_rows(rows)

    def show_list(self):
        needle = self.search.text().strip().casefold()
        if not needle:
            return self.show_category(self.category or CATEGORIES[0])
        found = [item for item in self.settings()
                 if needle in (item.label or "").casefold() or needle in item.key.casefold()
                 or needle in (item.help or "").casefold()]
        shown = found[:SEARCH_LIMIT]
        self.note.setText("Nothing matches that." if not found else
                          f"{len(found)} match{'' if len(found) == 1 else 'es'}" +
                          (f", the first {SEARCH_LIMIT} shown" if len(found) > SEARCH_LIMIT else ""))
        self.show_rows(shown)

    def take(self, key, value):
        if value is None:
            self.edits.pop(key, None)
        else:
            self.edits[key] = value
        self.changed.emit(dict(self.edits))

    def restart(self, base, map_id=None):
        """A new starting point (another preset or map): every row is built again, edits dropped."""
        self.base, self.edits, self.map_id = dict(base or {}), {}, map_id
        for row in self.rows.values():
            row.deleteLater()
        self.rows = {}
        self.show_list()
