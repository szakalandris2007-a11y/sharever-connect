"""Every page hears at once what happened to one of your lists (0.5.3).

My lists, Community, New world's and a world's list pickers each keep the lists they read. ModsApi says here what a
write did (a save, publish, unpublish, share or delete, wherever it was pressed), and each of them puts it right in its
own lists without reading them again. An answer that was already on its way when the write went out is put right too."""

import threading
from collections import deque
from dataclasses import fields, replace

from PySide6.QtCore import QObject, Signal

from .mods_api import ListSummary, ModsApi

KEPT = 60    # writes remembered for answers still on their way
# What a write's answer says about a list; who follows it, its size and what a follower has seen stay as they were read.
TAKEN = tuple(field.name for field in fields(ListSummary)
              if field.name not in ("id", "mine", "following", "changed", "seen_revision", "size_bytes", "gone", "followers"))


class ListChanges(QObject):
    """``changed(list id, now)``: ``now`` the list as saved, a dict of what changed, or None: it is gone."""

    changed = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.lock = threading.Lock()
        self.last = deque(maxlen=KEPT)   # (serial, list id, now)
        self.serial = 0                  # writes so far: a read remembers it, and knows what was written since

    def tell(self, list_id, now):
        """From the thread the write ran on; the pages hear it on theirs."""
        with self.lock:
            self.serial += 1
            self.last.append((self.serial, list_id, now))
        self.changed.emit(list_id, now)

    def since(self, serial):
        with self.lock:
            return [(list_id, now) for at, list_id, now in self.last if at > serial]


changes = ListChanges()
ModsApi._tell = staticmethod(changes.tell)


def apply(lists, list_id, now, fits=lambda item: True, new=False):
    """``lists`` (a tuple of ListSummary) with one change in it: a list that is gone, or doesn't fit here any more, is
    left out; ``new``: one that wasn't there yet goes first."""
    if now is None:
        return tuple(item for item in lists if item.id != list_id)
    found, there = [], False
    for item in lists:
        if item.id != list_id:
            found.append(item)
            continue
        there = True
        taken = now if isinstance(now, dict) else {name: getattr(now, name) for name in TAKEN}
        item = replace(item, **taken)
        if fits(item):
            found.append(item)
    if new and not there and isinstance(now, ListSummary) and now.mine and fits(now):
        found.insert(0, now)
    return tuple(found)


def catch_up(lists, started, fits=lambda item: True, new=False):
    """Lists read by a call that went out when ``changes.serial`` was ``started``, with what was written since."""
    for list_id, now in changes.since(started):
        lists = apply(lists, list_id, now, fits, new)
    return lists
