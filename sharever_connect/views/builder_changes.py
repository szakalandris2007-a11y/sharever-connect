"""What the Builder shows about its pack's changes (the rules are in pack_keeper): ChangeLine, "Added 3 · Removed 0" with
Undo over the picks; ReadDialog, which mods go with a message when the pack has more than the Builder reads; and
ask_removal, the question before a save or a world would lose mods."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..components import Dialog, OneLine, Toggle, breakable, label, set_shown
from ..pack_keeper import SEND_MOST, name_of, suggested_aside
from .mods_dialogs import choice_rows
from .mods_doctor import tool
from .mods_parts import plural

READS = ("The Builder reads up to {most} mods, and this pack has {count}. Choose which ones. The others stay in the "
        "pack.")
CAN_LOSE = "Structures and items from a removed mod can disappear from the save."


class ChangeLine(QWidget):
    """The last change of the pack in one line, with Undo; under it, which mods went."""

    def __init__(self, undo):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.words = label("", "small")
        row.addWidget(self.words)
        self.undo_button = tool("Undo", undo, "link", "Back")
        self.undo_button.setAccessibleName("Undo the pack’s last change")
        row.addWidget(self.undo_button)
        row.addStretch(1)
        column.addLayout(row)
        self.names = label("", "small", wrap=True)
        column.addWidget(self.names)
        self.hide()

    def show_change(self, change):
        """``change``: a pack_keeper.Change, or None for nothing to undo."""
        if change is not None:
            self.words.setText(change.words)
            self.names.setText(breakable(change.names))
            set_shown(self.names, bool(change.names))
        set_shown(self, change is not None)


class ReadDialog(Dialog):
    """Which mods of a pack over SEND_MOST the Builder reads. ``aside``: the ids of the others."""

    def __init__(self, parent, entries, aside=()):
        super().__init__(parent, f"More than {SEND_MOST} mods", READS.format(most=SEND_MOST, count=len(entries)),
                         confirm="Send", header_icon="Puzzle")
        out = set(suggested_aside(entries, aside))
        self.switches = {}
        rows = []
        for entry in entries:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 10, 0)
            line.setSpacing(10)
            line.addWidget(OneLine(name_of(entry), "body"), 1)
            if not entry.enabled:
                line.addWidget(label("Off", "small"))
            switch = self.switches[entry.id] = Toggle(f"The Builder reads {name_of(entry)}")
            switch.setChecked(entry.id not in out)
            switch.toggled.connect(self.check)
            line.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
            rows.append(row)
        self.count = label("", "small")
        self.body.addWidget(self.count)
        self.body.addWidget(choice_rows(rows))
        self.check()

    @property
    def aside(self):
        return frozenset(mod_id for mod_id, switch in self.switches.items() if not switch.isChecked())

    def check(self, _on=None):
        read = len(self.switches) - len(self.aside)
        over = read - SEND_MOST
        self.count.setText(f"{read} of {SEND_MOST} chosen" + (f". Turn off {over} more." if over > 0 else ""))
        self.confirm_button.setEnabled(0 < read <= SEND_MOST)


def ask_removal(parent, title, confirm, parts, note=""):
    """Which mods go, by name, before anything is done: True to go on. ``parts``: (why, names)."""
    words = " ".join(f"{why}: {', '.join(names)}." for why, names in parts if names)
    dialog = Dialog(parent, title, breakable(words), confirm=confirm, destructive=True, header_icon="Puzzle")
    if note:
        dialog.body.addWidget(label(note, "small", wrap=True))
    return dialog.exec() == Dialog.DialogCode.Accepted


CAN_GO = "What was built with them can disappear."
BACKUP = "Connect keeps a backup at every Save and stop. It’s on the world’s Saves tab, on the PC that hosted it."
KEEP_MODS = "Keep my mods"
SHOWN_GOES = 8


def goes_words(goes):
    """"Structures Plus, Dino Storage v2 and 19 more" of a world's {id: name} (pack_keeper.world_loses)."""
    names = list(goes.values())
    if len(names) <= SHOWN_GOES:
        return ", ".join(names)
    return f"{', '.join(names[:SHOWN_GOES])} and {len(names) - SHOWN_GOES} more"


class RemoveFromWorld(Dialog):
    """Before a list or profile takes mods out of a world: how many and which. "Keep my mods" is the button that
    stands out (and Enter); "Remove 21 mods" is the quiet one. ``choice``: "keep", "remove", or "" for closed."""

    def __init__(self, parent, name, goes, note=""):
        remove = f"Remove {plural(len(goes), 'mod')}"
        super().__init__(parent, f"{remove} from {name}?", breakable(f"{goes_words(goes)}. {CAN_GO}"),
                         confirm=KEEP_MODS, cancel=remove, header_icon="Puzzle", close_x=True)
        self.choice = ""
        for words in (note, BACKUP):
            if words:
                self.body.addWidget(label(words, "small", wrap=True))
        self.cancel_button.clicked.disconnect()   # it is no Cancel: Esc and × close without a choice
        self.cancel_button.clicked.connect(self.remove)
        self.cancel_button.setAutoDefault(False)

    def remove(self, _checked=False):
        self.choice = "remove"
        Dialog.accept(self)

    def accept(self):
        self.choice = "keep"
        Dialog.accept(self)


def ask_world_removal(parent, name, goes, note=""):
    """"keep", "remove" or "" (closed: nothing changes) for the mods ``goes`` ({id: name}) of the world ``name``."""
    dialog = RemoveFromWorld(parent, name, goes, note)
    dialog.exec()
    return dialog.choice


def without_words(count):
    return f"without {plural(count, 'mod')}"
