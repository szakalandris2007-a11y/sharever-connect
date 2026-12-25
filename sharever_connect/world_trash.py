"""Worlds deleted from the account that can still come back (0.5.6): sharever.app keeps them for 7 days.

sharever.app only has the world's record, never its save: the save stays on the PCs that had it (Recently deleted).
Until sharever.app answers worlds/deleted, ``live`` is False and deleting asks first, as before."""

import logging
import time
from datetime import datetime, timezone
from math import ceil

from PySide6.QtCore import QObject, Signal

log = logging.getLogger("sharever.trash")

KEPT_DAYS = 7
READ_AGAIN = 60.0   # s between two reads nobody pressed for
TOO_LATE = "Its 7 days are over, so it can’t come back to your account any more."
FULL = "Your account holds as many worlds as it can. Delete one you don’t need, then bring this one back."


def key_of(world_id):
    """sharever.app's id as this PC names the same world."""
    return str(world_id or "").replace("-", "").lower()


def days_left(row, now=None):
    """Whole days a deleted world can still come back, at least 1; None when sharever.app's time can't be read."""
    try:
        until = datetime.fromisoformat(str(row.get("restorableUntil")).replace("Z", "+00:00"))
        left = (until - (now or datetime.now(timezone.utc))).total_seconds()
    except (TypeError, ValueError):
        return None
    return max(1, ceil(left / 86400))


class WorldTrash(QObject):
    changed = Signal()

    def __init__(self, ctx, parent=None, now=time.monotonic):
        super().__init__(parent)
        self.ctx, self.now = ctx, now
        self.worlds, self.account, self.read_at, self.reading = (), None, None, False

    @property
    def social(self):
        return getattr(self.ctx, "social", None)

    def signed_in(self):
        ask = getattr(self.social, "account", None)
        return ask() if callable(ask) else None

    @property
    def live(self):
        """sharever.app keeps deleted worlds for a while. Only a plain yes counts."""
        has = getattr(getattr(self.social, "features", None), "has", None)
        return callable(has) and has("trash") is True

    def rows(self):
        """What the account that is signed in now can bring back."""
        return self.worlds if self.live and self.account is not None and self.account == self.signed_in() else ()

    def read(self, now=False):
        """Read the list again; without ``now`` at most once a minute."""
        account = self.signed_in()
        if not self.live or self.reading or account is None:
            return False
        if not now and account == self.account and self.read_at is not None \
                and self.now() - self.read_at < READ_AGAIN:
            return False

        def done(reply, error, _code):
            self.reading = False
            if error or account != self.signed_in():
                return
            before = self.rows()
            self.worlds, self.account = tuple(reply.get("worlds") or ()), account
            if self.rows() != before:
                self.changed.emit()

        self.reading, self.read_at = True, self.now()
        if self.social.call("worlds/deleted", {}, done, "read your deleted worlds") is False:
            self.reading = False
            return False
        return True

    def _change(self, path, row, then, action):
        def done(_reply, error, code):
            if error and code == "not_found":
                error = TOO_LATE
            elif error and code == "conflict":
                error = FULL
            if not error or error == TOO_LATE:
                self.worlds = tuple(item for item in self.worlds if item.get("worldId") != row.get("worldId"))
                self.changed.emit()
            then(error)

        return self.social.call(path, {"worldId": row["worldId"]}, done, action) is not False

    def restore(self, row, then):
        """Put it back in the account; ``then(error text or None)``. Its save is the caller's (hosting)."""
        def done(error):
            back = getattr(self.ctx, "world_back", None)
            if not error and callable(back):
                back([row["worldId"]])
            then(error)

        return self._change("worlds/restore", row, done, "bring this world back")

    def purge(self, row, then):
        """Take it out of the account for good; ``then(error text or None)``. Over already is as good as done."""
        return self._change("worlds/purge", row, lambda error: then(None if error == TOO_LATE else error),
                            "delete this world")


def trash(ctx):
    """The one WorldTrash of this window's ctx, made on first use."""
    found = getattr(ctx, "world_trash", None)
    if not isinstance(found, WorldTrash):
        found = WorldTrash(ctx)
        ctx.world_trash = found
    return found
