"""Copy from a world (0.5.6): the mods of one world, with their settings, into another in one step.

The world being changed keeps everything it has: its own mods, their order and their settings. Only what it lacks
comes along, at the end of its list in the other world's order. The copy lands in the Mods tab as unsaved changes,
so nothing is sent before Save changes, which saves the mods and their settings together."""

import re

import shiboken6
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from ..components import Dialog, label, set_shown
from ..parity import mod_title
from .mod_picker import MOD_LIMIT
from .mods_parts import ChoiceRow, NoteLine, plural

HEADER = re.compile(r"^\s*\[([^\]]+)\]\s*$")
# ARK's own sections: a world's settings, never a mod's
OWN_SECTIONS = frozenset({"serversettings", "sessionsettings", "messageoftheday", "multihome", "scalabilitygroups",
                          "startupsettings", "systemsettings"})
NO_WORLDS = "There’s no other world to copy from yet."
READING = "Reading that world’s mods…"
CANT_READ = "Connect couldn’t read that world’s mods. Try again."
NO_MODS = "That world has no mods."
ALL_HERE = "This world already has all of them."


def mod_sections(text):
    """[(section name, its lines)] of the mods' own sections in a GameUserSettings text, every line as it is."""
    found, lines = [], None
    for line in str(text or "").splitlines():
        header = HEADER.match(line)
        if header:
            name = header.group(1).strip()
            own = name.casefold() in OWN_SECTIONS or name.casefold().startswith("/script/")
            lines = None if own else []
            if lines is not None:
                found.append((name, lines))
        elif lines is not None and line.strip():
            lines.append(line)
    return [(name, tuple(lines)) for name, lines in found if lines]


def add_sections(text, sections):
    """``text`` with the sections it lacks at its end; one it has stays exactly as it is."""
    have = {match.group(1).strip().casefold() for match in map(HEADER.match, str(text or "").splitlines()) if match}
    parts = [str(text or "").rstrip("\r\n")] if str(text or "").strip() else []
    names = []
    for name, lines in sections:
        if name.casefold() in have and name not in names:
            continue
        names.append(name)
        parts.append("\n".join((f"[{name}]", *lines)))
    return "\n\n".join(parts) + "\n" if names else text


def lacking(text, sections):
    """The names of the ``sections`` that ``text`` doesn't have."""
    have = {match.group(1).strip().casefold() for match in map(HEADER.match, str(text or "").splitlines()) if match}
    return tuple(dict.fromkeys(name for name, _lines in sections if name.casefold() not in have))


class CopyFromWorld(Dialog):
    """Pick a world, see what comes along, press Copy. ``mods`` and ``ini`` are this world's own."""

    def __init__(self, parent, worlds, call, mods, ini, lines=True):
        super().__init__(parent, "Copy mods from a world", confirm="Copy", cancel="Cancel", header_icon="Puzzle")
        self.call, self.mods, self.ini, self.lines = call, tuple(mods), ini, lines
        self.picked, self.fresh, self.sections = "", (), ()
        self.rows = {}
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        for world_id, name in worlds:
            row = ChoiceRow(name, "")
            row.picked.connect(lambda world_id=world_id: self.pick(world_id))
            self.rows[world_id] = row
            column.addWidget(row)
        column.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setMaximumHeight(260)
        self.scroll.setWidget(holder)
        self.body.addWidget(self.scroll)
        self.what = label("", "body", wrap=True)
        self.body.addWidget(self.what)
        self.note = NoteLine("Alert", "")
        self.body.addWidget(self.note)
        self.confirm_button.setEnabled(False)
        self.show_what("" if worlds else NO_WORLDS)

    def show_what(self, words, problem=""):
        self.what.setText(words)
        set_shown(self.what, bool(words))
        self.note.set("Alert", problem, "warning")
        self.confirm_button.setEnabled(bool(self.fresh or self.sections))
        if self.isVisible():
            self.fit()

    def pick(self, world_id):
        for key, row in self.rows.items():
            row.setChecked(key == world_id)
        self.picked, self.fresh, self.sections = world_id, (), ()
        self.show_what(READING)

        def got(reply, error, _code=None):
            if shiboken6.isValid(self) and self.picked == world_id:   # another one was picked meanwhile
                self.read(None if error else reply)

        if not self.call("worlds/get", {"worldId": world_id}, got, "read that world’s mods"):
            self.read(None)

    def read(self, reply):
        found = reply.get("mods") if isinstance(reply, dict) else None
        if not isinstance(found, list):
            return self.show_what("", CANT_READ)
        theirs = [(str(mod.get("id")), mod_title(mod.get("id"), mod.get("label")), bool(mod.get("enabled", True)))
                  for mod in found if isinstance(mod, dict) and str(mod.get("id") or "").isdigit()]
        if not theirs:
            return self.show_what(NO_MODS)
        have = {mod[0] for mod in self.mods}
        fresh = tuple(mod for mod in theirs if mod[0] not in have)
        if len(self.mods) + len(fresh) > MOD_LIMIT:
            return self.show_what("", f"Together they are more than a world can have ({MOD_LIMIT} mods).")
        sections = mod_sections(reply.get("iniOverrides")) if self.lines else ()
        missing = lacking(self.ini, sections)
        self.fresh = fresh
        self.sections = tuple(item for item in sections if item[0] in missing)
        if not self.fresh and not self.sections:
            return self.show_what(ALL_HERE)
        parts = [plural(len(fresh), "mod")] if fresh else []
        if self.sections:
            parts.append("their settings" if fresh else "the mod settings this world doesn’t have")
        kept = len(theirs) - len(fresh)
        already = f" {plural(kept, 'mod')} already here stay{'s' if kept == 1 else ''} as set." if kept else ""
        self.show_what(f"Copies {' and '.join(parts)}.{already} Nothing is saved until you press Save changes.")
