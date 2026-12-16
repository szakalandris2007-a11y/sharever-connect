"""New world's Mods step (build13, András: "adding mods wasn't in the flow"): Steam Workshop mods in the order
ARK loads them.

Paste one or more Workshop IDs or links (separated by spaces, commas or new lines) and press Add. Each mod
shows its Workshop name once Steam answers (client_mods.fetch_details, the public endpoint that needs no key,
asked off the UI thread), can be moved up or down, turned off or removed. Up to 200, as sharever.app takes.
Searching the Workshop by name waits for a search endpoint for Connect on the server (no link out to the
website for things the app does). Mods can be changed any time after the world is made.
"""

import re
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..components import Toggle, button, label

MOD_LIMIT = 200
LINK = re.compile(r"(?:[?&]id=)(\d{5,12})")
NUMBER = re.compile(r"(?<![\d])(\d{5,12})(?![\d])")
ADD_HINT = "Workshop IDs or links, one or several"
INTRO = ("Mods load in this order. Paste Steam Workshop IDs or links and press Add. You can change mods any "
         "time later, too.")
NOTHING_FOUND = "That doesn’t look like a Workshop ID or link."
FULL = f"A world takes up to {MOD_LIMIT} mods."
NO_MODS = "No mods. The world plays like the base game."


def workshop_ids(text):
    """The Workshop ids in pasted text, in order, without repeats: links (…?id=123) and bare numbers."""
    found, seen = [], set()
    text = str(text or "")
    for number in LINK.findall(text) + NUMBER.findall(LINK.sub(" ", text)):
        if number not in seen:
            seen.add(number)
            found.append(number)
    return found


class _Lookup(QObject):
    done = Signal(dict)   # {id: title}


class ModRow(QWidget):
    moved = Signal(str, int)     # id, -1 up / +1 down
    removed = Signal(str)
    toggled = Signal(str, bool)

    def __init__(self, mod_id, title, enabled, number):
        super().__init__()
        self.mod_id = mod_id
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 6, 0, 6)
        row.setSpacing(10)
        self.number = label(f"{number}.", "muted")
        self.number.setFixedWidth(34)
        row.addWidget(self.number)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title = label(title or f"Workshop item {mod_id}", "row-title", wrap=True)
        words.addWidget(self.title)
        words.addWidget(label(mod_id, "small"))
        row.addLayout(words, 1)
        self.switch = Toggle(f"Use mod {mod_id}")
        self.switch.setChecked(enabled)
        self.switch.toggled.connect(lambda on: self.toggled.emit(mod_id, bool(on)))
        row.addWidget(self.switch, 0, Qt.AlignmentFlag.AlignVCenter)
        self.up = button("", lambda: self.moved.emit(mod_id, -1), "ghost", "Collapse")
        self.up.setAccessibleName(f"Move mod {mod_id} up")
        self.down = button("", lambda: self.moved.emit(mod_id, 1), "ghost", "Expand")
        self.down.setAccessibleName(f"Move mod {mod_id} down")
        self.remove = button("Remove", lambda: self.removed.emit(mod_id), "ghost")
        self.remove.setAccessibleName(f"Remove mod {mod_id}")
        for control in (self.up, self.down, self.remove):
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)

    def show_mod(self, title, enabled, number, last):
        self.number.setText(f"{number}.")
        self.title.setText(title or f"Workshop item {self.mod_id}")
        if self.switch.isChecked() != enabled:
            self.switch.blockSignals(True)
            self.switch.setChecked(enabled)
            self.switch.blockSignals(False)
        self.up.setEnabled(number > 1)
        self.down.setEnabled(number < last)


class ModPicker(QWidget):
    """The list of mods for a new world. ``changed`` carries ((id, title, enabled), ...) in load order."""

    changed = Signal(tuple)

    def __init__(self, lookup=None):
        super().__init__()
        self.lookup = lookup   # ids -> {id: title}; None: Steam's public endpoint, off the UI thread
        self.mods = []         # [[id, title, enabled]]
        self.row_of = {}       # id -> ModRow, kept across changes (a move only reorders)
        self.answers = _Lookup(self)
        self.answers.done.connect(self.named)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        box.addWidget(label(INTRO, "small", wrap=True))
        line = QHBoxLayout()
        line.setSpacing(10)
        self.field = QLineEdit()
        self.field.setPlaceholderText(ADD_HINT)
        self.field.setAccessibleName("Workshop IDs or links")
        self.field.returnPressed.connect(self.add_pasted)
        line.addWidget(self.field, 1)
        self.add_button = button("Add", self.add_pasted, "secondary", "Plus")
        line.addWidget(self.add_button)
        box.addLayout(line)
        self.problem = label("", "field-error", wrap=True)
        self.problem.hide()
        box.addWidget(self.problem)
        self.empty = label(NO_MODS, "muted", wrap=True)
        box.addWidget(self.empty)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        box.addLayout(self.rows)

    # Adding
    def add_pasted(self):
        ids = workshop_ids(self.field.text())
        if not ids:
            return self.say(NOTHING_FOUND)
        have = {mod[0] for mod in self.mods}
        fresh = [number for number in ids if number not in have]
        room = MOD_LIMIT - len(self.mods)
        if room <= 0 or len(fresh) > room:
            self.say(FULL)
            fresh = fresh[:max(0, room)]
        else:
            self.say("")
        self.mods.extend([number, "", True] for number in fresh)
        self.field.clear()
        self.refresh()
        if fresh:
            self.ask_names(fresh)

    def ask_names(self, ids):
        if self.lookup is not None:
            self.named(self.lookup(ids))
            return

        def work():
            from ..client_mods import fetch_details
            found = fetch_details(ids)
            self.answers.done.emit({key: info.title for key, info in found.items()})
        threading.Thread(target=work, name="mod-names", daemon=True).start()

    def named(self, titles):
        changed = False
        for mod in self.mods:
            title = titles.get(mod[0])
            if title and title != mod[1]:
                mod[1] = title
                changed = True
        if changed:
            self.refresh()

    # Changing
    def move(self, mod_id, step):
        index = next(i for i, mod in enumerate(self.mods) if mod[0] == mod_id)
        other = index + step
        if 0 <= other < len(self.mods):
            self.mods[index], self.mods[other] = self.mods[other], self.mods[index]
            self.refresh()

    def remove(self, mod_id):
        self.mods = [mod for mod in self.mods if mod[0] != mod_id]
        self.refresh()

    def toggle(self, mod_id, on):
        for mod in self.mods:
            if mod[0] == mod_id:
                mod[2] = on
        self.changed.emit(self.value())

    def set_mods(self, mods):
        self.mods = [[str(m[0]), str(m[1] or ""), bool(m[2])] for m in mods]
        self.refresh()

    def value(self):
        return tuple((mod[0], mod[1], mod[2]) for mod in self.mods)

    def say(self, text):
        self.problem.setText(text)
        self.problem.setVisible(bool(text))

    def refresh(self):
        """Rows follow self.mods: gone ones go at once (a row left to deleteLater painted over the next,
        seen in the first shot), new ones are made, and every row takes its place and number."""
        wanted = {mod[0] for mod in self.mods}
        for mod_id in [key for key in self.row_of if key not in wanted]:
            row = self.row_of.pop(mod_id)
            self.rows.removeWidget(row)
            row.hide()
            row.deleteLater()
        for number, (mod_id, title, enabled) in enumerate(self.mods, 1):
            row = self.row_of.get(mod_id)
            if row is None:
                row = self.row_of[mod_id] = ModRow(mod_id, title, enabled, number)
                row.moved.connect(self.move)
                row.removed.connect(self.remove)
                row.toggled.connect(self.toggle)
            if self.rows.indexOf(row) != number - 1:
                self.rows.removeWidget(row)
                self.rows.insertWidget(number - 1, row)
            row.show_mod(title, enabled, number, len(self.mods))
        self.empty.setVisible(not self.mods)
        self.changed.emit(self.value())
