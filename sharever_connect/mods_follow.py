"""Following a shared list (Mods 0.5.0): what a followed list's newer revision means for a world linked to it, the
copy of each followed list this PC keeps, and the step before a world starts on its host.

* A world linked to a list (worlds/modlist, ``follow`` or ``pinned``) uses one revision of it. When the list has a
  newer one, the world's Mods tab says so with what changed (views/mods_follow.py). Nothing changes then.
* The newer revision goes into a ``follow`` world only on its host PC, right before the world starts there: the
  world's mods are written with worlds/update at the world's revision (the same path as Use in a world), then the
  link moves to the new revision (worlds/modlist). Never while the world runs. A ``pinned`` link never moves.
* A followed list its owner deleted (sharever.app answers not_found, or forbidden once it isn't shared with you)
  is "No longer shared": the world keeps its own mods, and the follower can save a copy of the last revision this
  PC got, or remove it. That copy is kept in Connect's own folder (``followed-lists.json``), names and mods only.

Blocking calls (``look``, ``FollowCache.read`` and ``write``) run on worker threads; nothing here logs a list's
name, code or mods.
"""

import json
import logging
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from .mods_api import GAME, ModList, ModsError, WorldLink

log = logging.getLogger("sharever_connect.mods_follow")

GONE_CODES = ("not_found", "forbidden")   # what sharever.app answers for a list that is deleted or not shared
CACHE_FILE = "followed-lists.json"
CACHE_MOST = 100                          # followed lists kept on this PC
CHECK_MOST = 20                           # lists missing from Following that one load checks
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@dataclass(frozen=True)
class WorldFollow:
    """A world's link to a list, and the list as sharever.app has it now (``newest`` None when it is gone)."""

    world_id: str
    link: WorldLink
    newest: ModList | None
    gone: bool = False

    @property
    def used(self):
        """The revision the world uses."""
        return self.link.revision or 1

    @property
    def newer(self):
        """The list has a revision newer than the one the world uses."""
        return not self.gone and self.newest is not None and self.newest.revision > self.used

    @property
    def moves(self):
        """The world takes the newer revision at its next start (a followed link; a pinned one never moves)."""
        return self.newer and self.link.sync == "follow"


def look(api, world_id):
    """Blocking (a worker thread). The world's WorldFollow, or None when it isn't linked to a list. Raises ModsError
    when sharever.app can't be asked."""
    try:
        link = api.host_mods(world_id).link
    except ModsError as error:
        if error.code == "not_found":
            return None
        raise
    if not link.modlist_id:
        return None
    try:
        newest = api.get(link.modlist_id)
    except ModsError as error:
        if error.code in GONE_CODES:
            return WorldFollow(world_id, link, None, True)
        raise
    return WorldFollow(world_id, link, newest)


def world_mods(full):
    """A list's mods as worlds/update takes them."""
    from .parity import mod_entry   # always with a label: the site refuses a mod without one
    return [mod_entry(entry.id, entry.label, entry.enabled) for entry in full.mods]


# The copy of each followed list this PC keeps -----------------------------------------------------------------
def _doc(item, full):
    doc = {"id": item.id, "kind": item.kind, "name": item.name, "owner": item.owner, "revision": item.revision,
           "gameId": item.game_id, "modCount": item.mod_count, "updatedAt": item.updated_at, "full": bool(full)}
    if full:
        doc.update(description=item.description, mods=[
            {**entry.to_json(), "unavailable": True} if entry.unavailable else entry.to_json() for entry in item.mods],
                   settings=item.settings.to_json() if item.settings is not None else None)
    return doc


def _item(doc):
    """The kept list as a gone ModList (read with the same lenient rules as a server reply), or None."""
    found = ModList.read({**doc, "visibility": "private", "mine": False, "following": True, "changed": False,
                          "gameId": doc.get("gameId") or GAME})
    if found is None:
        return None
    return replace(found, gone=True, mod_count=len(found.mods) if doc.get("full") is True else found.mod_count)


class FollowCache:
    """The lists this account follows, as this PC last saw them: a summary from Following, and the whole list
    (mods, settings) once Connect read one. Lives on the UI thread; ``read`` and ``write`` are blocking and take
    or give a plain dict, for a worker thread."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else None
        self.docs = {}          # list id -> doc
        self.loaded = self.path is None

    @classmethod
    def for_ctx(cls, ctx):
        """The cache in Connect's own folder (its state folder, else its mods folder); in memory only without one."""
        folder = getattr(getattr(ctx, "paths", None), "state", None)
        if folder is None:
            tools = getattr(getattr(ctx, "client_mods", None), "tools", None)
            folder = tools if isinstance(tools, (str, os.PathLike)) else None
        return cls(Path(folder) / CACHE_FILE if folder is not None else None)

    # Blocking ---------------------------------------------------------------------------------------------
    def read(self):
        """{list id: doc} from disk; {} when there is none or it can't be read."""
        if self.path is None:
            return {}
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        lists = doc.get("lists") if isinstance(doc, dict) else None
        if not isinstance(lists, dict):
            return {}
        return {key: value for key, value in lists.items() if _ID.fullmatch(str(key)) and isinstance(value, dict)}

    def write(self, docs):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False,
                                    suffix=".tmp") as handle:
                json.dump({"version": 1, "lists": docs}, handle, ensure_ascii=False)
                staged = Path(handle.name)
            os.replace(staged, self.path)
        except OSError:
            log.warning("The followed lists couldn't be kept on this PC (code M70)")

    # On the UI thread -------------------------------------------------------------------------------------
    def merge(self, docs):
        """Docs read from disk join what this session already knows (the session's are newer)."""
        self.docs = {**docs, **self.docs}
        self.loaded = True

    def remember(self, item):
        """A followed list seen now: a whole list (ModList with mods) replaces what is kept; a summary only adds
        one that isn't kept yet or updates a kept summary. True when something changed."""
        if item is None or item.mine or not item.following or item.gone:
            return False
        full = isinstance(item, ModList)
        kept = self.docs.get(item.id)
        if kept is not None and isinstance(kept.get("revision"), int) and kept["revision"] > item.revision:
            return False   # an older revision read for What changed never replaces a newer one
        if not full and kept is not None and kept.get("full"):
            return False   # the last whole revision stays: it is what "Save a copy" uses once the list is gone
        doc = _doc(item, full)
        if kept == doc:
            return False
        self.docs[item.id] = doc
        while len(self.docs) > CACHE_MOST:
            self.docs.pop(next(iter(self.docs)))
        return True

    def forget(self, list_id):
        return self.docs.pop(list_id, None) is not None

    def kept(self, list_id):
        """The kept list (gone, read only), or None."""
        doc = self.docs.get(list_id)
        return _item(doc) if doc is not None else None

    def whole(self, list_id):
        """The kept list when its mods and settings are kept too (Save a copy can use it), else None."""
        doc = self.docs.get(list_id)
        return _item(doc) if doc is not None and doc.get("full") is True else None

    def ids(self):
        return tuple(self.docs)
