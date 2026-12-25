"""One press, then Undo (0.5.6, the owner: everything in one step): removing a friend, leaving or deleting a crew,
leaving or deleting a world.

What is taken away goes from the screen at once and a message offers Undo. The change itself is only sent once Undo is
over, so Undo is always whole: nothing has happened yet. ``later(ctx)`` is the one place that knows what waits.

- Another account signed in meanwhile: nothing is sent.
- Connect closes meanwhile: what is about people and crews (``at_quit``) is still sent, a delete of a world isn't. In
  doubt nothing is deleted.
- What may lose a world's only newest save never comes here: that is still asked first (save_first, crew_delete)."""

import logging
import time
from concurrent.futures import wait as wait_for

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

log = logging.getLogger("sharever.undo")

WAIT_MS = 8000        # how long Undo can be pressed
HOVERED_MS = 1500     # the pointer is on the message: it stays that much longer, again and again
GONE_FOR = 60.0       # s something already sent stays off the screen while a list still names it
QUIT_WAIT = 3.0       # s Connect waits at close for what is sent then


def world_ref(world_id):
    """What a world is called here: sharever.app's id and this PC's key are the same one."""
    return ("world", str(world_id or "").replace("-", "").lower())


class Entry:
    """One thing on its way out. ``finish(ok)`` ends it: with False it is back on the screen."""

    def __init__(self, owner, refs, send, undone, at_quit, account):
        self.owner, self.refs, self.send, self.undone = owner, tuple(refs), send, undone
        self.at_quit, self.account = at_quit, account
        self.sent, self.over, self.toast = False, False, None

    def finish(self, ok=True):
        self.owner.ended(self, ok)


class Later(QObject):
    changed = Signal()

    def __init__(self, ctx, parent=None, now=time.monotonic):
        super().__init__(parent)
        self.ctx, self.now = ctx, now
        self.entries = []
        self.gone = {}   # ref -> until when a list that still names it is out of date
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.flush)

    def account(self):
        ask = getattr(getattr(self.ctx, "social", None), "account", None)
        return ask() if callable(ask) else None

    def add(self, refs, title, body, send, *, at_quit=False, undone=None):
        """Take ``refs`` off the screen, say ``title``, and ``send(entry)`` once Undo is over; it calls
        ``entry.finish(ok)`` when sharever.app answered. None when one of them is on its way already."""
        if any(ref in entry.refs for ref in refs for entry in self.entries):
            return None
        entry = Entry(self, refs, send, undone, at_quit, self.account())
        for ref in refs:
            self.gone.pop(ref, None)
        self.entries.append(entry)
        entry.timer = QTimer(self)
        entry.timer.setSingleShot(True)
        entry.timer.timeout.connect(lambda: self.due(entry))
        entry.timer.start(WAIT_MS)
        self.changed.emit()
        toast = getattr(self.ctx, "toast", None)
        if callable(toast):   # a list, not a pair: the bell keeps the words, never an Undo that is over
            entry.toast = toast(title, body, "info", [("Undo", lambda: self.undo(entry))], WAIT_MS + 2000)
        return entry

    def hides(self, *refs):
        """True while one of these isn't shown: it waits for its Undo, or is gone and a list still names it."""
        now = self.now()
        return any(ref in entry.refs for ref in refs for entry in self.entries) \
            or any(self.gone.get(ref, 0.0) > now for ref in refs)

    def refs(self):
        """Everything that isn't shown now, for a page's own "did anything change"."""
        now = self.now()
        return frozenset(ref for entry in self.entries for ref in entry.refs) \
            | frozenset(ref for ref, until in self.gone.items() if until > now)

    def listed(self, kind, names):
        """A list of ``kind`` was just read: what it doesn't name any more needs no hiding, so the same friend or
        crew shows again at once when they come back."""
        names = set(names)
        for ref in [ref for ref in self.gone if ref[0] == kind and ref[1:] not in names]:
            del self.gone[ref]

    def undo(self, entry):
        """Nothing was sent yet, so there is nothing to put right."""
        if entry.sent or entry.over:
            return False
        entry.timer.stop()
        self.ended(entry, False)
        if callable(entry.undone):
            entry.undone()
        return True

    def due(self, entry):
        toast = entry.toast
        try:
            if toast is not None and not getattr(toast, "closing", True) and toast.underMouse():
                entry.timer.start(HOVERED_MS)   # about to press Undo
                return
            if toast is not None and callable(getattr(toast, "dismiss", None)):
                toast.dismiss()
        except RuntimeError:   # the message is gone already
            pass
        self.go(entry)

    def go(self, entry):
        if entry.sent or entry.over:
            return
        entry.timer.stop()
        entry.sent = True
        if entry.account != self.account():
            log.info("Not sent: another account is signed in now")
            self.ended(entry, False)
            return
        try:
            entry.send(entry)
        except Exception:   # noqa: BLE001 - it is back on the screen then, never half gone
            log.exception("Something on its way out couldn't be sent")
            self.ended(entry, False)

    def ended(self, entry, ok):
        if entry.over:
            return
        entry.over = True
        if entry in self.entries:
            self.entries.remove(entry)
        if ok:
            until = self.now() + GONE_FOR
            self.gone.update({ref: until for ref in entry.refs})
        self.changed.emit()

    def flush(self):
        """Connect closes: what waits for its Undo is sent now, or not at all."""
        sent = False
        for entry in list(self.entries):
            if entry.sent:
                continue
            if entry.at_quit:
                self.go(entry)
                sent = True
            else:
                entry.timer.stop()
        change = getattr(getattr(self.ctx, "social", None), "last_change", None)
        if sent and change is not None:
            wait_for([change], QUIT_WAIT)


def later(ctx):
    """The one Later of this window's ctx, made on first use."""
    found = getattr(ctx, "undo_later", None)
    if not isinstance(found, Later):
        found = Later(ctx)
        ctx.undo_later = found
    return found


def hidden(ctx, *refs):
    """Whether a page leaves these out now. Makes nothing."""
    found = getattr(ctx, "undo_later", None)
    return isinstance(found, Later) and found.hides(*refs)


def hidden_refs(ctx):
    found = getattr(ctx, "undo_later", None)
    return found.refs() if isinstance(found, Later) else frozenset()
