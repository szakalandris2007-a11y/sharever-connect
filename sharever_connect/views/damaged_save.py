"""A start refused because ARK's save looks damaged (world_saves.SuspectSave): one question, start from the newest
good copy or not. Held copies (a new automatic copy that looks damaged) are shown and cleared from Backups."""

import logging
import uuid
from datetime import datetime

from PySide6.QtCore import QObject

log = logging.getLogger(__name__)

TITLE = "This save looks damaged"
HELD_LINE = "The newest save looks damaged and isn’t shared. Check Backups."


def copy_clock(created_at, now=None):
    """(text, today) for a copy's UTC "created_at" in this PC's local time: ("14:05", True) today, else
    ("Dec 21, 14:05", False); ("", False) when unreadable."""
    try:
        when = datetime.fromisoformat(str(created_at).replace("Z", "+00:00")).astimezone()
    except (TypeError, ValueError, OverflowError, OSError):
        return "", False
    today = (now or datetime.now().astimezone()).date() == when.date()
    clock = when.strftime("%H:%M")
    return (clock, True) if today else (f"{when.strftime('%b')} {when.day}, {clock}", False)


def question(suspect, now=None):
    """(title, body, confirm button) for ``suspect``."""
    clock, today = copy_clock(suspect.created_at, now)
    if not clock:
        return TITLE, "The last good copy is ready to use.", "Start from the last good copy"
    return TITLE, f"The last good copy is from {'today ' if today else ''}{clock}.", f"Start from the {clock} copy"


def after_step(hosting, done):
    """``done(error)`` once, when the hosting step just submitted ends (an asked-for step, not a poll)."""
    def finished(_worlds, error, action):
        if not action:
            return
        try:
            hosting.completed.disconnect(finished)
        except (RuntimeError, TypeError):
            pass
        done(error)
    hosting.completed.connect(finished)


def web_summary(view, key):
    """The sharever.app summary of the web world whose key is ``key``, or None."""
    for summary in getattr(getattr(view, "web", None), "worlds", None) or ():
        try:
            if uuid.UUID(str(summary.get("worldId"))).hex == key:
                return summary
        except (ValueError, AttributeError, TypeError):
            continue
    return None


class DamagedSavePrompt(QObject):
    """Listens for hosting's ``suspect_found`` and asks. Confirm puts the good copy back (the damaged save is
    kept first, held) and starts again; Cancel changes nothing."""

    def __init__(self, view, ctx):
        super().__init__(view)
        self.view, self.ctx = view, ctx
        self.dialog = None
        signal = getattr(getattr(ctx, "hosting", None), "suspect_found", None)
        if signal is not None and hasattr(signal, "connect"):
            signal.connect(self.ask)

    def ask(self, suspect):
        from ..components import Dialog
        if self.dialog is not None:
            return
        title, body, action = question(suspect)
        self.dialog = Dialog(self.view.window(), title, body, confirm=action, cancel="Cancel")
        self.dialog.finished.connect(lambda answer, s=suspect: self.answered(s, answer))
        self.dialog.open()

    def answered(self, suspect, answer):
        from PySide6.QtWidgets import QDialog
        dialog, self.dialog = self.dialog, None
        if dialog is not None:
            dialog.deleteLater()
        if answer != QDialog.DialogCode.Accepted.value:
            return
        self.start_from_copy(suspect)

    def start_from_copy(self, suspect):
        hosting = self.ctx.hosting
        if not suspect.studio:
            from .start_guard import allow_start
            if not allow_start(self.ctx, self.view.window(), None, suspect.world.title):
                return
            if hosting.restore_damaged(suspect.world, suspect.seq, start=True):
                self.ctx.toast("Starting from the last good copy", "The damaged save is kept as a backup first.",
                               "info")
            return
        summary = web_summary(self.view, suspect.world)
        if summary is None or not hosting.restore_damaged(suspect.world, suspect.seq):
            return

        def restored(error):
            if error:
                return
            current = web_summary(self.view, suspect.world) or summary
            web = getattr(self.view, "web", None)
            if web is not None:
                web.start(current)
        after_step(hosting, restored)
        self.ctx.toast("Starting from the last good copy", "The damaged save is kept as a backup first.", "info")
