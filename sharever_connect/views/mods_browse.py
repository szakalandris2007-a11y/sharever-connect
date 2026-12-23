"""Browse's own dialogs (22 Dec, board M01): Add to world for one mod, and Import a Steam Collection.

Add to world puts one Workshop mod at the end of a world's mods, the way Use in a world sets a whole list: read
the world (worlds/get), then save its mods with the new one at that revision (worlds/update), once more on a
stale revision. It never removes or reorders anything, and it applies at the world's next start.

Import a Steam Collection reads a public collection's mods through sharever.app (mods/lookup collectionId, at
most 50), keeps only the ones Steam confirms as ARK's (mods/lookup ids), shows them with their count, then adds
them to a list of yours (a new one, or one you choose). Everything goes through threads; nothing blocks."""

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QScrollArea, QVBoxLayout, QWidget

from .. import workshop_search as ws
from ..background import read_later
from ..components import Dialog, OneLine, button, label, set_shown
from .mods_parts import ChoiceRow, NoteLine, plural

WORLD_LIMIT = 200
COLLECTION_LIMIT = 50
WHEN = "When: at the world’s next start. Friends download new mods when they join."
NEEDS_SHOWN = 50   # the most needed mods a server answer may bring along, each shown by name
NO_WORLDS = "You don’t have a world to add it to yet. Make one under Worlds first."
COLLECTION = re.compile(r"\s*(?:(?:https?://)?(?:www\.)?steamcommunity\.com/(?:sharedfiles|workshop)/filedetails/?\?"
                        r"(?:[^\s#]*&)?id=([0-9]{5,12})(?:&[^\s#]*)?|([0-9]{5,12}))\s*")
COLLECTION_HINT = "A public Steam Workshop collection’s link or ID"
NOT_A_COLLECTION = "That doesn’t look like a collection’s link or ID."
NO_COLLECTION = "Steam has no public ARK collection with that ID, or it holds no ARK mods."
COLLECTION_DOWN = "The collection couldn’t be read right now. Try again in a moment."


def collection_id(text):
    found = COLLECTION.fullmatch(str(text or "")[:400])
    return (found.group(1) or found.group(2)) if found else ""


class AddToWorld(Dialog):
    """Which of your worlds gets the mod, and what changes, before anything is done."""

    def __init__(self, parent, model, item, toast, needs=None):
        worlds = model.worlds()
        super().__init__(parent, f"Add {item.title[:60]} to a world", confirm="Add to world",
                         cancel="Cancel" if worlds else None, header_icon="Worlds", close_x=not worlds)
        self.model, self.item, self.toast = model, item, toast
        # The mods it needs come along (22 Dec): the sheet's choice, else every one its requires names
        self.needs = tuple(needs) if needs is not None else tuple(
            ws.WorkshopItem(mod_id, "") for mod_id in dict.fromkeys(getattr(item, "requires", ()) or ())
            if mod_id != item.id)
        self.worlds = worlds
        self.rows = {}
        if not worlds:
            self.body.addWidget(label(NO_WORLDS, "muted", wrap=True))
            self.confirm_button.setText("Close")
            return
        self.body.addWidget(label("WORLD", "eyebrow"))
        for world_id, name in worlds[:8]:
            row = ChoiceRow(name)
            row.picked.connect(self.show_what)
            self.rows[world_id] = row
            self.body.addWidget(row)
        self.keep = {}   # needed mod id -> its "Add with it" switch
        if self.needs:
            self.needs_part()
        self.what = NoteLine("Puzzle", "")
        self.when = NoteLine("Clock", WHEN)
        self.status = NoteLine("Alert", "")
        for part in (self.what, self.when, self.status):
            self.body.addWidget(part)
        if len(worlds) == 1:
            next(iter(self.rows.values())).setChecked(True)
        self.show_what()

    def need_name(self, need):
        """A needed mod's name: its own title, else the one Connect read from Steam, else its Workshop id."""
        if need.title:
            return need.title
        details = getattr(getattr(getattr(self.model, "ctx", None), "client_mods", None), "details", None) or {}
        known = getattr(details.get(need.id), "title", None)
        return known if isinstance(known, str) and known else f"Workshop item {need.id}"

    def needs_part(self):
        """0.5.0: every mod the server says it needs, by name, each with its own "Add with it" (like the sheet's):
        nothing comes along that the player can't see or turn off."""
        from PySide6.QtWidgets import QHBoxLayout
        from ..components import Toggle
        self.needs = self.needs[:NEEDS_SHOWN]
        self.body.addWidget(label("MODS IT NEEDS", "eyebrow"))
        for need in self.needs:
            name = self.need_name(need)
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            words = OneLine(name, "body")
            words.setProperty("elides", True)
            line.addWidget(words, 1)
            line.addWidget(label("Add with it", "small"), 0, Qt.AlignmentFlag.AlignVCenter)
            switch = Toggle(f"Add {name} with this mod")
            switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            switch.setChecked(True)
            switch.toggled.connect(lambda _on=False: self.show_what())
            line.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
            self.keep[need.id] = switch
            self.body.addWidget(row)

    def chosen_needs(self):
        return tuple(need for need in self.needs if need.id not in self.keep or self.keep[need.id].isChecked())

    def chosen(self):
        return next(((world_id, dict(self.worlds)[world_id]) for world_id, row in self.rows.items()
                     if row.isChecked()), None)

    def show_what(self):
        chosen = self.chosen()
        needs = self.chosen_needs()
        with_needs = f" with {plural(len(needs), 'mod')} it needs" if needs else ""
        self.what.set("Puzzle", f"{self.item.title} is added{with_needs} after {chosen[1]}’s other mods. Nothing "
                                "else changes." if chosen else "Choose the world it goes into.")
        self.confirm_button.setEnabled(chosen is not None)
        if self.isVisible():
            self.fit()

    def accept(self):
        chosen = self.chosen()
        if not self.worlds or chosen is None:
            return super().accept() if not self.worlds else None
        self.confirm_button.setEnabled(False)
        world_id, name = chosen

        import shiboken6

        def done(words, added=0):
            if not shiboken6.isValid(self):   # closed meanwhile: the answer has nowhere to go
                return
            if words is None:
                what = f"{self.item.title} and {plural(added, 'mod')} it needs" if added else self.item.title
                self.toast("Added to world", f"{what} → {name}. It applies at the world’s next start.")
                Dialog.accept(self)
                return
            self.status.set("Alert", words, "warning")
            self.confirm_button.setEnabled(True)
            if self.isVisible():
                self.fit()

        add_to_world(self.model, world_id, self.item, done, needs=self.chosen_needs())


def add_to_world(model, world_id, item, done, retried=False, needs=()):
    """worlds/get, then worlds/update with ``item`` after the world's mods, each of ``needs`` the world lacks just
    above it; ``done(None, needs added)`` or ``done(words)``."""
    call = model.world_call()
    if call is None:
        done("Connect couldn’t reach sharever.app. Try again in a moment.")
        return False

    def read(reply, error, _code=None):
        revision = reply.get("revision") if isinstance(reply, dict) else None
        if error or not isinstance(revision, int) or isinstance(revision, bool):
            done(error or "Connect couldn’t read the world. Try again.")
            return
        from ..parity import mod_entry   # always with a label: the site refuses a mod without one
        mods = [mod if isinstance(mod.get("label"), str) else {**mod, "label": mod_entry(mod["id"])["label"]}
                for mod in reply.get("mods") or () if isinstance(mod, dict) and isinstance(mod.get("id"), str)]
        if any(mod["id"] == item.id for mod in mods):
            done(f"{item.title} is already in this world.")
            return
        if len(mods) >= WORLD_LIMIT:
            done(f"That world has the most mods a world can have ({WORLD_LIMIT}).")
            return
        held = {mod["id"] for mod in mods}
        fresh = [need for need in dict((need.id, need) for need in needs).values()
                 if need.id not in held and need.id != item.id]
        if len(mods) + len(fresh) + 1 > WORLD_LIMIT:
            done(f"That world has the most mods a world can have ({WORLD_LIMIT}).")
            return
        for need in fresh:   # a mod loads after the mods it needs
            mods.append(mod_entry(need.id, need.title))
        added[0] = len(fresh)
        mods.append(mod_entry(item.id, item.title))
        if not call("worlds/update", {"worldId": world_id, "expectedRevision": revision, "mods": mods}, updated,
                    "add a mod to this world"):
            done("Connect couldn’t reach sharever.app. Try again in a moment.")

    added = [0]

    def updated(_reply, error, code=None):
        if not error:
            done(None, added[0]) if added[0] else done(None)
        elif code == "stale_revision" and not retried:
            add_to_world(model, world_id, item, done, retried=True, needs=needs)
        else:
            done("The world changed meanwhile. Try again." if code == "stale_revision" else error)

    if not call("worlds/get", {"worldId": world_id}, read, "read this world"):
        done("Connect couldn’t reach sharever.app. Try again in a moment.")
        return False
    return True


class ImportCollection(Dialog):
    """Paste a Steam collection's link or ID, see its ARK mods and their count, then add them to a list."""

    def __init__(self, parent, workshop, add_mods):
        super().__init__(parent, "Import a Steam Collection", confirm="Add to list", cancel="Cancel",
                         header_icon="Download")
        self.workshop, self.add_mods = workshop, add_mods
        self.found = []
        self.asked = ""
        self.field = QLineEdit()
        self.field.setPlaceholderText(COLLECTION_HINT)
        self.field.setAccessibleName(COLLECTION_HINT)
        self.field.setMaxLength(400)
        self.field.returnPressed.connect(self.look_up)
        self.body.addWidget(self.field)
        self.look = button("Look up", self.look_up, "secondary", "Search")
        self.look.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.body.addWidget(self.look, 0, Qt.AlignmentFlag.AlignLeft)
        self.note = NoteLine("Alert", "")
        self.body.addWidget(self.note)
        self.count = label("", "row-title")
        self.count.hide()
        self.body.addWidget(self.count)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setMaximumHeight(240)
        holder = QWidget()
        self.rows = QVBoxLayout(holder)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(4)
        self.scroll.setWidget(holder)
        self.scroll.hide()
        self.body.addWidget(self.scroll)
        self.body.addWidget(label(f"At most {COLLECTION_LIMIT} mods. Anything Steam doesn’t confirm as an ARK mod "
                                  "is left out.", "small", wrap=True))
        self.confirm_button.setEnabled(False)

    def look_up(self):
        number = collection_id(self.field.text())
        if not number:
            return self.say(NOT_A_COLLECTION)
        self.asked = number
        self.found = []
        self.show_found()
        self.say("")
        self.look.setEnabled(False)
        self.look.setText("Looking up…")
        workshop = self.workshop

        def work():
            reader = getattr(workshop, "collection", None)
            try:
                ids = reader(number) if callable(reader) else None
                if ids is None:
                    return number, None
                items = workshop.items(ids[:COLLECTION_LIMIT]) if ids else {}
            except ws.SearchUnavailable:
                return number, None
            return number, [items[i] for i in ids[:COLLECTION_LIMIT] if i in items]

        read_later(self, "collection", work, self.arrived)

    def arrived(self, answer):
        number, items = answer
        self.look.setEnabled(True)
        self.look.setText("Look up")
        if number != self.asked:
            return
        if items is None:
            return self.say(COLLECTION_DOWN)
        if not items:
            return self.say(NO_COLLECTION)
        self.found = items
        self.show_found()

    def say(self, words):
        self.note.set("Alert", words, "warning")
        if self.isVisible():
            self.fit()

    def show_found(self):
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for item in self.found:
            self.rows.addWidget(OneLine(item.title, "body"))
        self.count.setText(f"{plural(len(self.found), 'mod')} to add")
        set_shown(self.count, bool(self.found))
        set_shown(self.scroll, bool(self.found))
        self.confirm_button.setEnabled(bool(self.found))
        self.confirm_button.setText(f"Add {plural(len(self.found), 'mod')} to list" if self.found else "Add to list")
        if self.isVisible():
            self.fit()

    def accept(self):
        if not self.found:
            return
        found = list(self.found)
        Dialog.accept(self)
        self.add_mods(found)
