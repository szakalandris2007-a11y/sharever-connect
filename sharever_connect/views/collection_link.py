"""A mod list's or a world's own Steam collection: one press on "Subscribe to all" gets a player every mod.

Only its owner sets it, and only once sharever.app stores it: a list or a world then comes with a ``collectionId``
key, null or not. Until then the button isn't there. sharever.app checks the collection too; what is looked up here
only says which mods are missing from it."""

import shiboken6
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLineEdit

from .. import workshop_search as ws
from ..background import read_later
from ..components import Dialog, button, label
from ..quick_look import do_soon
from ..steam_get import NO_STEAM
from .mods_browse import COLLECTION_HINT, COLLECTION_LIMIT, NOT_A_COLLECTION, collection_id
from .mods_parts import NoteLine, plural

BUTTON = "Steam collection"
WHY = "With a Steam collection, players get every mod with one press on Subscribe to all."
HOW = "No collection yet? Create one in Steam with these mods, make it public and paste its link."
OPEN = "Open collections in Steam"
COLLECTIONS = "steam://openurl/https://steamcommunity.com/workshop/browse/?appid=346110&section=collections"
PAGE = "https://steamcommunity.com/sharedfiles/filedetails/?id="
NAMES_SHOWN = 3


def missing_words(missing, names):
    """"2 mods aren't in this collection: Structures Plus, Awesome Teleporters. …" for ``missing`` ids."""
    shown = [names.get(mod_id) or f"Workshop mod {mod_id}" for mod_id in missing[:NAMES_SHOWN]]
    more = f" and {len(missing) - NAMES_SHOWN} more" if len(missing) > NAMES_SHOWN else ""
    verb = "isn’t" if len(missing) == 1 else "aren’t"
    return (f"{plural(len(missing), 'mod')} {verb} in this collection: {', '.join(shown)}{more}. Add them in Steam, "
            "or save the link as it is.")


class CollectionLink(Dialog):
    """``mods``: ((id, name), ...) the list or world has. ``send(collection id or None, done)`` stores it and calls
    ``done(error words or "")``."""

    def __init__(self, parent, mods, current, workshop, send, saved=None):
        super().__init__(parent, BUTTON, confirm="Save link", cancel="Cancel", header_icon="Link", why=WHY)
        self.mods, self.current, self.workshop, self.send = dict(mods), current, workshop, send
        self.saved = saved
        self.checked = None      # the collection whose missing mods are shown: Save stores it now
        self.closed = False      # closed (Cancel, Esc): what a look-up still finds is not saved any more
        self.field = QLineEdit(PAGE + current if current else "")
        self.field.setPlaceholderText(COLLECTION_HINT)
        self.field.setAccessibleName(COLLECTION_HINT)
        self.field.setMaxLength(400)
        self.field.textChanged.connect(self.typed)
        self.field.returnPressed.connect(lambda: self.confirm_button.isEnabled() and self.accept())
        self.body.addWidget(self.field)
        self.note = NoteLine("Alert", "")
        self.body.addWidget(self.note)
        self.body.addWidget(label(HOW, "small", wrap=True))
        self.make = button(OPEN, self.open_collections, "secondary", "Link")
        self.make.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.make.setAutoDefault(False)
        self.make.setVisible(not current)
        self.body.addWidget(self.make, 0, Qt.AlignmentFlag.AlignLeft)
        self.remove = button("Remove the link", lambda: self.store(None), "ghost", "trash")
        self.remove.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.remove.setAutoDefault(False)
        self.remove.setVisible(bool(current))
        self.body.addWidget(self.remove, 0, Qt.AlignmentFlag.AlignLeft)
        self.typed()

    def open_collections(self):
        """Steam's own page of ARK collections: Create Collection is there. Steam lets no other program make one."""
        def late(opened):
            if not opened and shiboken6.isValid(self):
                self.say(NO_STEAM)

        if do_soon(lambda: bool(QDesktopServices.openUrl(QUrl(COLLECTIONS))), late) is False:
            self.say(NO_STEAM)

    def number(self):
        return collection_id(self.field.text())

    def typed(self, *_):
        self.checked = None
        self.say("")
        self.confirm_button.setText("Save link")
        self.confirm_button.setEnabled(bool(self.field.text().strip()) and self.number() != self.current)

    def say(self, words):
        self.note.set("Alert", words, "warning")
        if self.isVisible():
            self.fit()

    def busy(self, words=""):
        self.field.setEnabled(not words)
        self.remove.setEnabled(not words)
        self.confirm_button.setEnabled(not words)
        self.confirm_button.setText(words or "Save link")

    def accept(self):
        number = self.number()
        if not number:
            return self.say(NOT_A_COLLECTION)
        if self.checked == number:
            return self.store(number)
        self.say("")
        self.busy("Checking…")
        reader = getattr(self.workshop, "collection", None)

        def work():
            try:
                return number, reader(number) if callable(reader) else None
            except ws.SearchUnavailable:
                return number, None

        read_later(self, "collection link", work, self.looked)

    def done(self, result):
        self.closed = True
        super().done(result)

    def looked(self, answer):
        if self.closed:
            return
        number, found = answer
        self.busy()
        # Not read, or cut off at the most a look-up gives: nothing is known to be missing, sharever.app decides.
        missing = [] if not found or len(found) >= COLLECTION_LIMIT else [i for i in self.mods if i not in found]
        if not missing:
            return self.store(number)
        self.checked = number
        self.say(missing_words(missing, self.mods))
        self.confirm_button.setText("Save anyway")

    def store(self, number):
        self.busy("Saving…")

        def done(error=""):
            if not error and callable(self.saved):
                self.saved(number)   # also when it was closed meanwhile: it was sent, and it is saved
            if self.closed or not shiboken6.isValid(self):
                return
            self.busy()
            if error:
                return self.say(error)
            Dialog.accept(self)

        self.send(number, done)
