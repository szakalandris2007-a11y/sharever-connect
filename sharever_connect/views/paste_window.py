"""Paste lines on a world's Mods tab (0.5.4): settings lines from a mod's page or another server go into this world.

What they change shows per section while the player pastes, read off the UI thread (paste_lines). Save sends one
worlds/update at the world's revision; the page keeps Undo until something else is saved."""

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget

from .. import paste_lines
from ..background import read_later
from ..components import MEDIUM, Dialog, label, repolish

TITLE = "Paste lines"
DETAIL = "Settings lines, with their [Section] above them. The world’s mod list stays as it is."
HINT = "[PrimalFear]\nPreventKamikazeDodoSpawn=true"
NO_CHANGE = "This world has all of that already."
SAVING = "Saving…"
NOT_ITS_MOD = "This world doesn’t have this mod, so its lines do nothing yet."
SHOWN = 6   # lines a section shows of what changes


class PasteWindow(Dialog):
    """``texts()``: the world's two INI texts now. ``mods``: its mods' Workshop numbers. ``saver(paste, window)`` saves
    while the window waits; it answers with ``saved_now()`` or ``refused(words)``."""

    WIDTH = MEDIUM

    def __init__(self, parent, texts, mods, saver, detail=""):
        super().__init__(parent, TITLE, detail, confirm="Save", cancel="Cancel", header_icon="puzzle", why=DETAIL)
        self.texts, self.mods, self.saver = texts, frozenset(map(str, mods)), saver
        self.waiting, self.found, self.refusal = False, None, ""
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText(HINT)
        self.text.setFixedHeight(120)
        self.text.setAccessibleName("Settings lines to paste")
        self.text.textChanged.connect(self.typed)
        self.body.addWidget(self.text)
        self.preview = None
        self.said = label("", "small", wrap=True)
        self.body.addWidget(self.said)
        self.confirm_button.setEnabled(False)
        self.say("")

    def typed(self):
        self.refusal = ""
        self.look()

    def look(self):
        """Read it again; while one reading runs only the newest text waits."""
        self.found = None
        self.confirm_button.setEnabled(False)
        text, (ini, game_ini) = self.text.toPlainText(), self.texts()
        if not text.strip():
            self.show_found(None)
            return

        def work():
            try:
                return text, paste_lines.read(text, ini, game_ini)
            except paste_lines.ImportProblem as error:
                return text, str(error)

        read_later(self, "paste", work, self.read)

    def read(self, answer):
        text, found = answer
        if text == self.text.toPlainText():
            self.show_found(found)

    def show_found(self, found):
        """``found``: a Paste, why there is none, or None for an empty field."""
        if self.preview is not None:
            self.body.removeWidget(self.preview)
            self.preview.hide()
            self.preview.deleteLater()
            self.preview = None
        if found is None or isinstance(found, str):
            self.say(found or "", "warning-small")
            return
        self.found = found
        self.preview = QWidget()
        column = QVBoxLayout(self.preview)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        for part in found.parts:
            title = label(part.title, "row-title", wrap=True)
            title.setTextFormat(Qt.TextFormat.PlainText)
            column.addWidget(title)
            column.addWidget(label(paste_lines.words(part), "small"))
            if part.mods and not self.mods & set(part.mods):
                column.addWidget(label(NOT_ITS_MOD, "warning-small", wrap=True))
            shown = paste_lines.lines_shown(part, SHOWN)
            if shown:
                lines = label("\n".join(shown), "small", wrap=True)
                lines.setTextFormat(Qt.TextFormat.PlainText)
                column.addWidget(lines)
            column.addSpacing(8)
        for words in paste_lines.left_words(found.left_out):
            line = label(words, "small", wrap=True)
            line.setTextFormat(Qt.TextFormat.PlainText)
            column.addWidget(line)
        self.body.insertWidget(1, self.preview)
        self.preview.show()
        self.confirm_button.setEnabled(found.changes and found.problem is None and not self.waiting)
        if found.problem is not None:
            from .mods_parts import world_refusal
            self.say(world_refusal(found.problem), "warning-small")
        elif self.refusal and found.changes:   # why it wasn't saved, while its lines are read against the world's new ones
            self.say(self.refusal, "warning-small")
        else:
            self.say("" if found.changes or not found.parts else NO_CHANGE)

    def say(self, words, role="small"):
        self.said.setProperty("role", role)
        repolish(self.said)
        self.said.setText(words)
        self.said.setVisible(bool(words))
        if self.isVisible():
            self.fit()

    def accept(self):
        if self.waiting or self.found is None or not self.confirm_button.isEnabled():
            return
        self.wait(True)
        self.saver(self.found, self)

    def wait(self, on):
        self.waiting = on
        self.text.setReadOnly(on)
        self.confirm_button.setEnabled(not on and self.found is not None and self.found.changes)
        self.say(SAVING if on else "")

    def saved_now(self):
        if shiboken6.isValid(self) and self.waiting:
            self.wait(False)
            super().accept()

    def refused(self, words, lines=None):
        """It wasn't saved: everything pasted is still here. ``lines``: the world's lines were read again, so what the
        paste changes is worked out against them. False when the window is closed: the page says it then."""
        if not shiboken6.isValid(self) or not self.waiting:
            return False
        self.wait(False)
        if lines is not None:
            self.refusal = words
            self.look()
        self.say(words, "warning-small")
        return True

    def reject(self):
        self.waiting = False   # an answer that comes later is said by the page
        super().reject()
