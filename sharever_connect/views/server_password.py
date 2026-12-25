"""A world's server password on its Settings tab (0.5.6): one row that says whether ARK asks for one, and the field to
change it right there. The password lives encrypted on the PCs that host the world (world_access), never on sharever.app;
for a world of sharever.app only its owner sets it, someone else only fills in one that didn't come along."""

import time
from dataclasses import replace

from PySide6.QtCore import Qt

from ..components import IconTile, button, label, line_edit, set_shown
from ..world_access import PASSWORD_RULE, Access, valid_password
from .parts import PictureRow

TITLE, KNOWN = "Server password", ("join password", "lock", "who can join")   # its name, and what a search also takes for it
WHY = ("ARK asks for it when someone joins, on top of who may play here.\nIt stays encrypted on the PCs that host the "
       "world and never goes to Sharever.")
OWNER = "Only the world’s owner can change it."
MISSING = ("Missing on this PC. Ask the owner for it.", "Missing on this PC")
FIELD = 180   # px


class PasswordRow(PictureRow):
    """``read()``: this PC's Access of the world, or None when it can't be read; ``keep(access)``: saves it and says so
    (True when it was); ``protected()``: whether ARK asks for one as far as anybody knows (None: not known);
    ``owner()``: whether the player may change it."""

    def __init__(self, read, keep, protected, owner, picture=36, margins=(0, 12, 0, 12)):
        self.read, self.keep, self.protected, self.owner = read, keep, protected, owner
        self.field = line_edit("No password")
        self.field.setAccessibleName("Server password")
        self.field.setMaxLength(32)
        self.field.setMaximumWidth(FIELD)
        self.field.setMinimumWidth(110)
        self.change = button("Change", self.press, "secondary")
        self.state = label("", "small")
        super().__init__(IconTile("Lock", picture), TITLE, "", self.state, self.field, self.change, why=WHY,
                         margins=margins)
        self.field.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.field.returnPressed.connect(self.save)
        self.problem = label("", "warning-small", wrap=True)
        self.problem.hide()
        self.words.insertWidget(self.words.indexOf(self.line) + 1, self.problem)
        self.typing = False
        self.renew()

    def access(self):
        try:
            return self.read() or Access()
        except ValueError:
            return Access()   # unreadable: whatever is saved now replaces it

    def renew(self):
        """What it says now; a password being typed stays."""
        if self.typing:
            return
        access = self.access()
        missing = access.needs_password and not access.password
        said = self.protected()
        on = bool(access.password) if said is None else said
        may = self.owner() or missing
        self.say(*(MISSING if missing else ("",)))
        self.state.setText("" if missing else "On" if on or access.password else "Off")
        set_shown(self.state, not missing)
        self.title.set_tip(WHY if may else f"{WHY}\n{OWNER}")
        set_shown(self.field, False)
        self.change.setText("Enter it" if missing else "Change" if access.password else "Set")
        self.change.setAccessibleName(f"{self.change.text()}: server password")
        set_shown(self.change, bool(may))

    def press(self):
        if self.typing:
            return self.save()
        self.typing = True
        self.field.setText(self.access().password)
        self.problem.hide()
        self.change.setText("Save")
        set_shown(self.state, False)
        set_shown(self.field, True)
        self.field.setFocus()
        self.field.selectAll()
        return None

    def save(self):
        typed, access = self.field.text().strip(), self.access()
        if typed and not valid_password(typed):
            self.problem.setText(PASSWORD_RULE)
            self.problem.show()
            return
        if typed != access.password and not self.keep(replace(access, password=typed, password_set_at=time.time())):
            return   # said why; what was typed stays
        self.leave()

    def leave(self):
        """Back to one line, whatever stands in the field."""
        self.typing = False
        self.problem.hide()
        self.renew()

    def keyPressEvent(self, event):   # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.typing:
            return self.leave()
        return super().keyPressEvent(event)
