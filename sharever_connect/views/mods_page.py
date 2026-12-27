"""The Mods page (0.5.0): find Workshop mods, keep them in lists, share a list with a code, follow friends' lists
and use a list in a world.

Built from the M01–M10, M22 and M23 boards in the app's own design system (21 Dec, the owner: the same surfaces,
shadows, radii and motion as the rest of Connect, not the boards' pixels). The head is the title, Enter a code
and four tabs (Browse, My lists · N, Following · N with a dot when a followed list changed, Community). A list
opens on its own screen inside the page (mods_list); the mouse's back button comes back from it.

Every call goes to sharever.app through ModsModel, off the UI thread; a failure says so calmly on the page and
never stops it. Shared lists need the server's 0.5.0 routes: until the modlists probe says yes, Browse works and
the other tabs say they aren't on sharever.app yet. Following a list never changes a world; Use in a world says
what changes and when before it changes anything. Nothing logs a list's name, code or id.

Hooks for the other Mods parts are the small functions under "Hooks" (Community's content, Mod Doctor and the
Builder's buttons): each part replaces one in its own marked block."""

import logging
import time
import traceback
from collections import deque
from dataclasses import replace

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from .. import list_changes, list_pictures, matching, mod_pictures
from ..background import read_later
from ..components import OneLine, Pill, Skeleton, button, confirm, hint, icon, label, set_shown
from ..mods_api import MAX_MODS, WORLD_INI_MAX, ListPage, ModEntry, ModList, ModsApi, ModsError
from ..mods_follow import CHECK_MOST, GONE_CODES, FollowCache, world_mods
from ..pack_keeper import world_loses
from ..pages import header, page
from ..popover import PopMenu, refuse
from ..theme import TabStrip
from .mods_dialogs import AddToList, CodeDialog, NameDialog, NewListDialog, ShareDialog, UseInWorld
from .mods_art import PressCard, RedTile
from .mods_grid import ModsGrid
from .mods_parts import (KIND_ICONS, KIND_WORDS, EmptyState, FactsLine, no_longer_shared, plural,
                         set_tab_words, shelf_badge, shelf_line)

log = logging.getLogger("sharever.mods_page")

WHAT = "Extras made by players. Add one to a world, and friends get it when they join."
TABS = (("browse", "Browse"), ("mine", "My lists"), ("community", "Community"))   # the followed ones: under My lists
NOT_YET = ("Shared mod lists aren’t on Sharever yet. Browse works now; lists, codes and following turn on by "
           "themselves when Sharever has them.")
FOLLOW_HINT = "Following never changes a world. A new version waits until the world’s creator applies it."
SEARCH_FIRST = ("Find a mod",)   # the field above says how
EMPTY = {"mine": ("Puzzle", "No lists yet", "Start one here, or add mods from Browse."),
         "following": ("Users", "Not following anything yet", "Type a code from a friend to follow their list.")}
OFFLINE = ("You are offline", "Connect couldn’t reach Sharever. The mods on this PC still work.")
ERRORS = {"network": "Connect couldn’t reach Sharever. It tries again when you open this tab.",
          "unauthorized": "Sign in to your Sharever account to see your lists.",
          "rate_limited": "Sharever asked Connect to slow down. Try again in a minute.",
          "not_found": "That code doesn’t match a list. Check it and try again.",
          "limit_reached": "You have as many lists as an account can keep. Delete one to make room.",
          "conflict": "This list changed meanwhile. Open it again to see the newest version.",
          "payload_too_large": "That list is too big to save. Take some mods off and try again."}
WORLD_CHANGED = "The world changed meanwhile. Try again."
OWNER_ONLY = "Only the world’s owner can change its mods and settings."
TOO_LONG_FOR_WORLD = ("These settings are longer than a world can hold (200,000 characters in each file). Shorten "
                      "them first.")
NO_MODS_TO_USE = "This list has no mods, so the world keeps its own."
KEPT_AND_NOTHING = "Nothing changed: the world keeps its mods, and this profile has no settings."
NOTHING_TO_USE = "There’s nothing in this profile to use: no mods and no settings."
# What Import takes: (mods_import's source, its words in the menu, their icon)
IMPORTS = (("collection", "A Steam collection", "Puzzle"), ("files", "A file", "Document"),
           ("folder", "A folder", "Folder"), ("paste", "Pasted text", "Copy"))
MORE_ICONS = {"Open": "Puzzle", "Check": "Sparkle", "Rename": "edit", "Duplicate": "Copy", "Save a copy": "Copy",
              "Share": "share", "Use in a world": "Worlds", "See what changed": "swap", "Remove": "trash",
              "Delete": "trash", "Unfollow": "Close"}
LAST = ("Delete", "Unfollow", "Remove")   # under a line of their own
PARTS = {"mods": "Mod lists", "world": "World profiles", "settings": "Settings profiles"}   # My lists' parts, in order
HANDFUL = 5    # more lists than this and My lists gets a search field
FIND_LIST = "Find a list"
NARROW = 720   # a page narrower than this keeps only More on a list's row: its other buttons are in that menu


def world_after(world, full):
    """``world`` (a worlds/get reply) with the map it has once ``full`` is in: some settings belong to one map."""
    map_id = full.settings.map_id if full.kind == "world" and full.settings is not None else None
    return {**(world or {}), **({"mapId": map_id} if map_id else {})}


def delete_words(item):
    """What deleting one of your lists does, for its question (My lists, and the list's own page)."""
    words = "It’s gone for good. Worlds that use it keep their mods."
    if item.visibility == "public" or item.hidden is not None:
        words += " It also goes from Community."
    if item.followers:
        words += f" Its {plural(item.followers, 'follower')} see “No longer shared”."
    return words


def unique(entries, held):
    """``entries`` not already in ``held``, each once, in order."""
    seen = {entry.id for entry in held}
    kept = []
    for entry in entries:
        if entry.id not in seen:
            seen.add(entry.id)
            kept.append(entry)
    return tuple(kept)


def needs_first(entries, needs, requires):
    """``entries`` with each of ``needs`` (ModEntry) just above the first entry whose ``requires`` names it (a mod
    loads after the mods it needs); a need nothing names goes first. Each id once."""
    placed, done = [], set()
    pending = {entry.id: entry for entry in needs}
    for entry in entries:
        for mod_id in requires.get(entry.id, ()):
            need = pending.pop(mod_id, None)
            if need is not None and need.id not in done:
                placed.append(need)
                done.add(need.id)
        if entry.id not in done:
            placed.append(entry)
            done.add(entry.id)
    return tuple(need for need in pending.values() if need.id not in done) + tuple(placed)


def list_names(item, whole=None):
    """What a list of yours is found by (matching.search): its name, then its mods' names and ids (``whole``: the
    list with its mods, once read), then its kind and tags."""
    mods = getattr(whole, "mods", ()) or ()
    others = tuple(mod.label for mod in mods if mod.label) + tuple(mod.id for mod in mods)
    words = (KIND_WORDS.get(item.kind, ""), *item.tags, getattr(whole, "description", "") or "")
    return item.name, others, " ".join(word for word in words if word)


def error_text(error):
    code = getattr(error, "code", "")
    return ERRORS.get(code, "Something went wrong on Sharever. Try again in a moment.")


def same_world(one, other):
    from .worlds import uuid_key
    return one == other or bool(uuid_key(one)) and uuid_key(one) == uuid_key(other)


def tab_text(words, count):
    return f"{words} · {count}" if count else words


class ModsModel(QObject):
    """The lists sharever.app holds for this account, by scope, read off the UI thread, and every change to
    them. ``worlds()`` the worlds you own, for Use in a world."""

    changed = Signal()
    failed = Signal(str)   # words for a toast

    def __init__(self, ctx, api=None, worlds=None, world_call=None, cache=None):
        super().__init__()
        self.ctx = ctx
        self._api = api
        self._worlds = worlds            # () -> [(world id, name)]; the Worlds page's by default
        self._world_call = world_call    # social.call(path, body, callback, words); the app's by default
        self.cache = cache if cache is not None else FollowCache.for_ctx(ctx)   # followed lists kept on this PC
        self.gone = set()                # followed list ids sharever.app no longer has (deleted, or not shared)
        self._gone_checked = {}          # list id -> time.monotonic() it was last found gone
        self.lists = {scope: None for scope in ("mine", "following", "community")}
        list_changes.changes.changed.connect(self.list_changed)   # what a write did, on whichever page it was pressed
        self.errors = {}
        self.error_codes = {}
        self.loading = set()
        self.known = {}                  # list id -> your ModList, as last read here (which lists hold a mod)
        self.reading_members = False     # your lists are being read for Browse's "In <list>" (read_members)
        self._members_asked = set()      # (list id, revision) really read for that: never asked again
        self._members_set = None         # your lists' (id, revision)s the reads below were counted for
        self._members_spent = 0          # reads in flight or done for that set: at most MEMBERS_MOST
        self.members_held = False        # a read was refused: none again until Browse is opened again
        self.history_missing = False     # modlists/history isn't on this server (History reads each revision)
        self._actions = deque()          # (key, work, done) waiting their turn: see _queue
        self._acting = False
        self._action_serial = 0
        self._made_list = None           # the "My mods" list an Add made, so the next Add without a list joins it
        self.world_links = {}            # world id -> (list id or None, revision, sync): links made from this page

    @property
    def api(self):
        if self._api is None:
            client = getattr(getattr(self.ctx, "social", None), "client", None)
            post = getattr(client, "mods_post", None)
            if callable(post):
                self._api = ModsApi(post)
        return self._api

    @property
    def live(self):
        """sharever.app answers modlists/* (the modlists probe said yes)."""
        features = getattr(getattr(self.ctx, "social", None), "features", None)
        has = getattr(features, "has", None)
        return bool(callable(has) and has("modlists"))

    @staticmethod
    def words(error):
        return error_text(error)

    def count(self, scope):
        return len(self.lists[scope].lists) if self.lists.get(scope) is not None else 0

    def list_count(self):
        """How many lists My lists shows as yours: all of them, whatever is in them."""
        return self.count("mine")

    def changed_count(self):
        page = self.lists.get("following")
        return sum(1 for item in page.lists if item.changed) if page is not None else 0

    # What this PC already knows about worlds and mods (no server call) ----------------------------------
    @property
    def client_mods(self):
        return getattr(self.ctx, "client_mods", None)

    def world_names(self):
        """{world id: name} of the worlds this PC knows the names of (yours first)."""
        names = dict(getattr(self.client_mods, "names", None) or {})
        try:
            names.update(dict(self.worlds()))
        except Exception:   # noqa: BLE001 - the Worlds page not built yet: the names known so far
            pass
        return names

    def worlds_using(self, list_id):
        """[(world id, name or None, revision, sync)] of the worlds known to use list ``list_id``: the links made
        from this page, and the links the hosts' reports carry (Smart Mod Sync's last worlds/host-mods answers).
        Nothing is asked for it."""
        found = {}
        sync = getattr(self.client_mods, "sync", None)
        for world_id, host in dict(getattr(sync, "hosts", None) or {}).items():
            link = getattr(host, "link", None)
            if link is not None and link.modlist_id == list_id:
                found[world_id] = (link.revision, link.sync)
        for world_id, (linked, revision, mode) in self.world_links.items():
            if linked == list_id:
                found[world_id] = (revision, mode)
            else:
                found.pop(world_id, None)   # linked to another list (or none) since
        names = self.world_names() if found else {}
        from ..social_qt import is_gone
        social = getattr(self.ctx, "social", None)
        return [(world_id, names.get(world_id), revision, mode) for world_id, (revision, mode) in found.items()
                if not is_gone(social, world_id)]   # deleted, or left

    def remember_link(self, world_id, list_id, link=None, revision=None, sync=None):
        """A world was linked to a list from here (worlds/modlist answered ``link``)."""
        if link is not None:
            list_id, revision, sync = link.modlist_id or list_id, link.revision or revision, link.sync or sync
        self.world_links[world_id] = (list_id, revision, sync)

    def owns(self, world_id):
        try:
            return any(world == world_id for world, _name in self.worlds())
        except Exception:   # noqa: BLE001
            return False

    def mod_size(self, mod_id):
        """A mod's download size in bytes, as Steam last said (ClientModsModel's details), or None."""
        info = (getattr(self.client_mods, "details", None) or {}).get(mod_id)
        size = getattr(info, "size", None)
        return size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else None

    MEMBERS_MOST = 12   # your lists read for Browse's "In <list>" pills, at most

    def read_members(self):
        """Your lists' mods, read once per revision for Browse's "In <list>" pills, so a card has its pill when
        it first shows and never grows a line later (22 Dec, shots 01 and 14: the pill came only once a list
        had been opened). Off the UI thread, one modlists/get a list, at most MEMBERS_MOST for the same set of
        your lists' revisions in all (each read's changed calls this again: 30 lists made 24 reads before). A
        refusal stops the rest, and nothing more is read until Browse opens again (browse_opened). A list counts
        as read only once it was; the ones a refusal left are read on a later try. True when a read started."""
        page, api = self.lists.get("mine"), self.api
        if self.reading_members or self.members_held or page is None or api is None or not self.live:
            return False
        mine = [(item.id, item.revision) for item in page.lists if item.mine]
        revisions = frozenset(mine)
        if revisions != self._members_set:
            self._members_set, self._members_spent = revisions, 0
        room = self.MEMBERS_MOST - self._members_spent
        if room <= 0:
            return False
        wanted = [(list_id, revision) for list_id, revision in mine
                  if getattr(self.known.get(list_id), "revision", None) != revision
                  and (list_id, revision) not in self._members_asked][:room]
        if not wanted:
            return False
        self._members_spent += len(wanted)
        self.reading_members = True
        counted_for = revisions

        def work():
            found, refused = [], False
            for list_id, _revision in wanted:
                try:
                    found.append(api.get(list_id))
                except Exception:   # noqa: BLE001 - a refusal or no network: the pills wait for a later read
                    refused = True
                    break
            return found, refused

        def done(answer):
            self.reading_members = False
            found, refused = answer if isinstance(answer, tuple) else ((), True)
            fresh = {}
            for full in found:
                if not (getattr(full, "mine", False) and hasattr(full, "mods")):
                    continue
                kept = self.known.get(full.id)
                newer = getattr(kept, "revision", None)
                if isinstance(newer, int) and isinstance(full.revision, int) and newer > full.revision:
                    continue   # edited here while it was read: the copy kept is the newer one
                fresh[full.id] = full
            read = {getattr(full, "id", None) for full in found}
            self._members_asked.update(pair for pair in wanted if pair[0] in read)
            if self._members_set == counted_for:   # what wasn't read doesn't count against the cap
                self._members_spent = max(0, self._members_spent - sum(1 for pair in wanted if pair[0] not in read))
            if refused:
                self.members_held = True
            if fresh:
                self.known = {**self.known, **fresh}
            self.changed.emit()

        read_later(self, "modlists members", work, done)
        return True

    def browse_opened(self):
        """Browse is opened again: lists a refused read left may be read now (once, never in a loop)."""
        self.members_held = False

    def lists_with(self, mod_id):
        """Your lists known to hold ``mod_id`` (from lists read on this screen)."""
        return [item for item in self.known.values() if item.mine and any(e.id == mod_id for e in item.mods)]

    def list_changed(self, list_id, now):
        """One of your lists was saved, published, unpublished, shared or deleted (list_changes)."""
        page = self.lists.get("mine")
        if now is None:
            self.known.pop(list_id, None)   # Browse's "In 2 of your lists" stops counting it at once
        if page is None:
            return
        lists = list_changes.apply(page.lists, list_id, now, new=True)
        if lists != page.lists:
            self.lists["mine"] = replace(page, lists=lists)
            self.changed.emit()

    def load(self, scope):
        api = self.api
        if api is None or not self.live or scope in self.loading:
            return False
        self.loading.add(scope)
        self.changed.emit()
        cache = self.cache
        known, read_disk, started = cache.ids(), not cache.loaded, list_changes.changes.serial

        def work():
            try:
                page = api.lists(scope)
                if scope == "mine":
                    page = self.whole_page(api, page)
                # Following: the followed lists this PC kept, for the gone check after page 1 is shown
                stored = cache.read() if scope == "following" and read_disk else None
            except ModsError as error:
                return scope, None, error, None
            except Exception as error:   # noqa: BLE001 - the tab's spinner must stop whatever went wrong
                log.info("modlists/list (%s) failed: %s", scope, type(error).__name__)
                return scope, None, ModsError("server_error"), None
            return scope, page, None, stored

        def done(answer):
            scope, page, error, stored = answer
            self.loading.discard(scope)
            if error is None:
                if scope == "mine":
                    page = replace(page, lists=list_changes.catch_up(page.lists, started, new=True))
                self.lists[scope] = page
                self.errors.pop(scope, None)
                self.error_codes.pop(scope, None)
                if scope == "mine" and page.next_page is None:
                    # every list of yours was read: one deleted here or on the site holds no mod any more
                    held = {getattr(item, "id", None) for item in page.lists}
                    self.known = {key: kept for key, kept in self.known.items() if key in held or not kept.mine}
                if scope == "mine":   # a list of yours hidden after reports: its notice, once per hide
                    from .mods_community import notice_hidden
                    notice_hidden(self.ctx, page.lists)
                if scope == "following":
                    self.followed(page, stored)
            else:
                log.info("modlists/list (%s) failed: %s", scope, error.code)
                self.errors[scope] = error_text(error)
                self.error_codes[scope] = error.code
            self.changed.emit()
            if error is None and scope == "following":
                self.check_gone(page, known + tuple(stored or ()))

        read_later(self, f"modlists {scope}", work, done)
        return True

    MINE_PAGES_MOST = 5     # an account keeps at most 50 lists, 24 to a page

    @classmethod
    def whole_page(cls, api, page):
        """Your lists with their later pages (worker): a list the page never read can't be opened or found. A
        later page that fails leaves the ones before it."""
        lists, number = list(page.lists), page.next_page
        for _ in range(cls.MINE_PAGES_MOST - 1):
            if number is None:
                break
            try:
                more = api.lists("mine", page=number)
            except ModsError as error:
                log.info("A later page of your lists couldn't be read: %s", error.code)
                break
            lists += [item for item in more.lists if item.id not in {held.id for held in lists}]
            number = more.next_page
        return ListPage(tuple(lists), number)

    GONE_RECHECK_S = 3600   # a list known gone is asked about again at most once an hour
    FOLLOW_PAGES_MOST = 10  # Following's later pages read before a list counts as missing from it

    def followed(self, page, stored):
        """Following's page 1 was read: keep each followed list it shows."""
        cache = self.cache
        changed = False
        if stored is not None:
            cache.merge(stored)
        for item in page.lists:
            changed = cache.remember(item) or changed
        self.gone -= {item.id for item in page.lists}
        if changed:
            self.keep_followed()

    def check_gone(self, page, known):
        """After page 1 is shown, its own later read: the followed lists this PC kept that Following doesn't
        list (on any of its pages) are asked for one by one: deleted, or not shared any more? A list already
        known gone is asked again at most once an hour (opening the Mods page made up to 20 calls each time)."""
        api = self.api
        if api is None:
            return
        clock = time.monotonic()
        checked = self._gone_checked
        recent = {list_id for list_id in self.gone if clock - checked.get(list_id, -1e9) < self.GONE_RECHECK_S}
        candidates = tuple(dict.fromkeys(known))

        def work():
            listed = {item.id for item in page.lists}
            next_page, pages = page.next_page, 0
            try:
                while next_page and pages < self.FOLLOW_PAGES_MOST and any(c not in listed for c in candidates):
                    more = api.lists("following", page=next_page)
                    listed |= {item.id for item in more.lists}
                    next_page, pages = (more.next_page if more.next_page and more.next_page > next_page else None,
                                        pages + 1)
            except Exception as error:   # noqa: BLE001 - not sure what Following lists: nothing is marked gone
                log.info("modlists/list (following, later pages) failed: %s", type(error).__name__)
                return None
            missing = [key for key in candidates if key not in listed]
            gone, asked = [key for key in missing if key in recent], []
            for list_id in [key for key in missing if key not in recent][:CHECK_MOST]:
                try:
                    api.get(list_id)   # readable: still there (unfollowed elsewhere)
                except ModsError as error:
                    if error.code in GONE_CODES:
                        gone.append(list_id)
                        asked.append(list_id)
                except Exception as error:   # noqa: BLE001 - a network failure never marks a list gone
                    log.info("modlists/get (gone check) failed: %s", type(error).__name__)
            return listed, tuple(gone), tuple(asked)

        def done(answer):
            if answer is None:
                return
            listed, gone, asked = answer
            for list_id in asked:
                checked[list_id] = clock
            self.gone = {list_id for list_id in gone if list_id in self.cache.docs} - listed
            self.changed.emit()

        read_later(self, "followed gone", work, done)

    def keep_followed(self):
        """Write the kept followed lists to disk, off the UI thread. While the ones on disk weren't read yet (What
        changed on a world's page) they stay: the copy of a list its owner deleted is nowhere else."""
        cache, docs, whole = self.cache, dict(self.cache.docs), self.cache.loaded
        read_later(self, "followed lists", lambda: cache.write(docs if whole else {**cache.read(), **docs}),
                   lambda _done: None)

    def gone_items(self):
        """The followed lists that aren't shared any more, as kept on this PC (gone, read only)."""
        return tuple(item for item in map(self.cache.kept, sorted(self.gone)) if item is not None)

    def forget(self, item, then=None):
        """Remove a list that isn't shared any more: forget the follow on sharever.app (it may answer not_found)
        and the copy kept here. A world that used it keeps its mods."""
        def done(_result=None):
            self.cache.forget(item.id)
            self.gone.discard(item.id)
            self.keep_followed()
            self.changed.emit()
            self.reload(("following",), then)

        return self.act("unfollow", lambda api: api.unfollow(item.id), done, on_error=lambda _error: done())

    def act(self, key, call, then=None, words=None, on_error=None):
        """Run ``call(api)`` off the UI thread; ``then(result)`` on success. A failure goes to ``on_error(error)``
        when given, else a toast with ``words``."""
        api = self.api
        if api is None:
            if on_error is not None:
                on_error(ModsError("network"))
            return False

        def work():
            try:
                return call(api), None
            except ModsError as error:
                return None, error

        def done(answer):
            result, error = answer
            if error is not None:
                log.info("A Mods action (%s) failed: %s", key, error.code)
                if on_error is not None:
                    on_error(error)
                else:
                    self.failed.emit(words or error_text(error))
                return
            if hasattr(result, "mods") and getattr(result, "mine", False):
                self.known = {**self.known, result.id: result}
            if isinstance(result, ModList) and self.cache.remember(result):
                self.keep_followed()   # the last whole revision of a followed list: Save a copy once it's gone
            if then is not None:
                then(result)

        self._queue(key, work, done)
        return True

    def _queue(self, key, work, done):
        """Actions run one at a time, in the order asked, and each gets its own ``done`` (read_later merges
        asks under one key, which lost writes: three quick Adds saved two)."""
        self._actions.append((key, work, done))
        self._next_action()

    def _next_action(self):
        if self._acting or not self._actions:
            return
        key, work, done = self._actions.popleft()
        self._acting = True
        self._action_serial += 1

        def guarded():
            try:
                return True, work()
            except Exception as error:   # noqa: BLE001 - a failed action must not hold up the ones after it
                place = traceback.extract_tb(error.__traceback__)[-1]   # Connect's own fault: a report says where
                log.warning("A Mods action (%s) failed: %s in %s, line %s", key, type(error).__name__, place.name,
                            place.lineno)
                return False, None

        def finished(answer):
            ran, result = answer
            self._acting = False
            try:
                # A failure other than ModsError still answers: as a server error, so the caller's on_error (or
                # its toast) runs and whatever waits for it stops waiting.
                done(result if ran else (None, ModsError("server_error")))
            finally:
                self._next_action()

        read_later(self, f"mods {self._action_serial} {key}", guarded, finished)

    # Reading one list -------------------------------------------------------------------------------------
    def get(self, list_id, then, on_error=None, revision=None):
        return self.act(f"get {revision or ''}", lambda api: api.get(list_id, revision=revision), then,
                        on_error=on_error)

    def history(self, list_id, then, on_error=None, limit=None):
        """modlists/history: the list's last revisions with what each changed, in one call."""
        return self.act("history", lambda api: api.history(list_id, limit), then, on_error=on_error)

    def preview(self, code, then, on_error=None):
        return self.act("code", lambda api: api.get(share_code=code), then,
                        words="That code doesn’t match a list. Check it and try again.", on_error=on_error)

    # Changing lists ----------------------------------------------------------------------------------------
    def create_list(self, name, mods, then, on_error=None, forked_from=None, kind="mods", settings=None,
                    visibility=None, description=""):
        """A new list of ``kind``: a mod list needs a mod; a settings or world profile its ``settings``."""
        return self.act("create", lambda api: api.save(name=name, mods=tuple(mods), forked_from=forked_from,
                                                       kind=kind, settings=settings, visibility=visibility,
                                                       description=description or ""),
                        then, on_error=on_error)

    def save_list(self, full, then, on_error=None, *, mods=None, name=None, visibility=None, settings=None,
                  description=None):
        """Save ``full`` at the revision it was read at, with what changed. A stale revision is ModsError
        "conflict" (with the current revision) for ``on_error``: never saved over."""
        def save(api):
            return api.save(name=name or full.name, mods=full.mods if mods is None else tuple(mods),
                            list_id=full.id, expected_revision=full.revision, kind=full.kind,
                            description=full.description if description is None else description,
                            settings=full.settings if settings is None else settings,
                            tags=full.tags or None,
                            visibility=visibility or (full.visibility if full.visibility != "public" else None),
                            game=full.game_id)
        return self.act("save", save, lambda saved: (self.reload(("mine",)), then(saved)), on_error=on_error)

    def delete(self, item, then=None):
        def done(_result=None):
            self.known.pop(item.id, None)
            self.changed.emit()
            self.reload(("mine",), then)

        return self.act("delete", lambda api: api.delete(item.id), done)

    def follow(self, item=None, code=None, then=None, on_error=None):
        return self.act("follow", lambda api: api.follow(item.id if item else None, share_code=code),
                        lambda _id: self.reload(("following",), then), on_error=on_error)

    def unfollow(self, item, then=None):
        def done(_result):
            if self.cache.forget(item.id):
                self.keep_followed()
            self.reload(("following",), then)
        return self.act("unfollow", lambda api: api.unfollow(item.id), done)

    def save_copy(self, item=None, code=None, then=None, full=None):
        """A copy of a list in My lists. ``full``: the list as already read (or as kept here once it is gone: then
        the copy names no source, which sharever.app no longer has)."""
        def copy(api):
            source = full if full is not None else api.get(item.id) if item is not None else api.get(share_code=code)
            return api.save(name=f"{source.name} (copy)"[:80], mods=source.mods, kind=source.kind,
                            description=source.description, settings=source.settings,
                            forked_from=None if source.gone else source.id, game=source.game_id)
        return self.act("copy", copy, lambda _list: self.reload(("mine",), then))

    def add_mod(self, item, mod, then=None):
        """Add a Workshop mod to one of your lists (or a new "My mods" list when ``item`` is None)."""
        return self.add_mods(item, [mod], then)

    def add_mods(self, item, mods, then=None, needs=None):
        """Add Workshop mods (one, or a Steam collection's) to one of your lists, after its own, each once and at
        most MAX_MODS in all; a new "My mods" list when ``item`` is None.

        The mods they need come with them, each just above the first mod that needs it (22 Dec): ``needs`` the
        ones the player chose (the details sheet), else every id in the mods' ``requires``, named by mods/lookup
        (one Steam doesn't know as an ARK mod is left out). ``needs_added`` says how many went in, for the toast."""
        entries = tuple(ModEntry(mod.id, mod.title[:120]) for mod in mods)
        chosen = None if needs is None else tuple(ModEntry(need.id, (need.title or "")[:120]) for need in needs)
        requires = {mod.id: tuple(getattr(mod, "requires", ()) or ()) for mod in mods}
        self.needs_added = 0

        def with_needs(api):
            own = {entry.id for entry in entries}
            if chosen is not None:
                found = [entry for entry in chosen if entry.id not in own]
                if entries:   # what the sheet chose is what its mod needs
                    requires[entries[0].id] = tuple(dict.fromkeys(requires.get(entries[0].id, ()) +
                                                                  tuple(entry.id for entry in found)))
            else:
                wanted = [mod_id for ids in requires.values() for mod_id in ids if mod_id not in own]
                wanted = list(dict.fromkeys(wanted))[:50]
                found = []
                if wanted:
                    from .. import mods_ai
                    steam = mods_ai.check_on_steam(api, wanted)
                    found = [ModEntry(mod_id, (steam.titles.get(mod_id) or "")[:120]) for mod_id in wanted
                             if not steam.checked or steam.confirmed(mod_id)]
            return needs_first(entries, found, requires), {entry.id for entry in found}

        def add(api):
            ordered, need_ids = with_needs(api)
            target = item.id if item is not None else self._made_list
            full = None
            if target is not None:
                try:
                    full = api.get(target)
                except ModsError as error:
                    if item is not None or error.code != "not_found":
                        raise
                    self._made_list = None   # the list an earlier Add made is gone: start a new one
            if full is None:
                kept = unique(ordered, ())[:MAX_MODS]
                made = api.save(name="My mods", mods=kept)
                self._made_list = made.id   # actions run one at a time, so the next Add sees this
                self.needs_added = sum(1 for entry in kept if entry.id in need_ids)
                return made
            fresh = unique(ordered, full.mods)[:max(0, MAX_MODS - len(full.mods))]
            if not fresh:
                return full
            self.needs_added = sum(1 for entry in fresh if entry.id in need_ids)
            merged = list(full.mods)
            for entry in fresh:   # a needed mod goes above a mod of the list that needs it
                above = next((index for index, held in enumerate(merged)
                              if entry.id in need_ids and entry.id in requires.get(held.id, ())), None)
                merged.insert(above, entry) if above is not None else merged.append(entry)
            return api.save(name=full.name, mods=tuple(merged), list_id=full.id,
                            expected_revision=full.revision, kind=full.kind, description=full.description,
                            settings=full.settings, game=full.game_id, tags=full.tags or None,   # kept, not cleared
                            # a save without it makes the list private again on older servers: keep who sees it
                            visibility=full.visibility if full.visibility != "public" else None)
        return self.act("add", add, lambda _list: self.reload(("mine",), then))

    def share(self, item, then, rotate=False, on_error=None):
        return self.act("share", lambda api: api.share(item.id, rotate=rotate),
                        lambda answer: (self.reload(("mine",)), then(answer)), on_error=on_error)

    def publish(self, full, then, on_error=None):
        """Put your list in Community (modlists/publish), then read it again: ``then(the list now)``."""
        def publish(api):
            answer = api.publish(full.id)
            return answer if answer is not None else api.get(full.id)
        return self.act("publish", publish, lambda now: (self.reload(("mine",)), then(now)), on_error=on_error)

    def unpublish(self, full, then, on_error=None):
        """Take your list out of Community (modlists/unpublish), then read it again. ``on_error`` hears not_found
        when the list doesn't exist any more: it is out of every page's lists already."""
        def unpublish(api):
            answer = api.unpublish(full.id)
            return answer if answer is not None else api.get(full.id)
        return self.act("unpublish", unpublish, lambda now: (self.reload(("mine",)), then(now)), on_error=on_error)

    def mark_seen(self, item, revision=None, then=None):
        return self.act("seen", lambda api: api.seen(item.id, revision or item.revision),
                        lambda _r: self.reload(("following",), then))

    def reload(self, scopes, then=None):
        for scope in scopes:
            self.load(scope)
        if then is not None:
            then()

    # Worlds -------------------------------------------------------------------------------------------------
    def worlds(self):
        """[(world id, name)] of the worlds you own (only an owner changes a world's mods)."""
        if self._worlds is not None:
            return list(self._worlds())
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        web = getattr(views[1], "web", None) if views and len(views) > 1 else None
        found = []
        for world in getattr(web, "worlds", ()) or ():
            world_id = str(world.get("worldId") or "").lower() if isinstance(world, dict) else ""
            if world_id and world.get("role") == "owner":
                found.append((world_id, str(world.get("name") or "A world")[:60]))
        return found

    def world_call(self):
        if self._world_call is not None:
            return self._world_call
        call = getattr(getattr(self.ctx, "social", None), "call", None)
        return call if callable(call) else None

    def use_in_world(self, world_id, full, sync, then, on_error, retried=False, ask=None):
        """The world's mods become the list's (worlds/get, then worlds/update at that revision), then the world
        is linked to the list (worlds/modlist, ``sync`` follow or pinned). ``on_error(words)``. ``ask({id: name})``
        says yes or no when the world would lose mods; after a no nothing changes and ``on_error("")`` is called."""
        call = self.world_call()
        if call is None:
            on_error(ERRORS["network"])
            return False
        mods = world_mods(full)   # each with a label: the site refuses a mod without one
        if not mods:   # never an empty list into a world: that would take all its mods
            on_error(NO_MODS_TO_USE)
            return False

        def updated(reply, error, code=None):
            if error:
                if code == "stale_revision" and not retried:
                    self.use_in_world(world_id, full, sync, then, on_error, retried=True, ask=ask)
                else:
                    on_error(WORLD_CHANGED if code == "stale_revision" else error)
                return
            self.act("link", lambda api: api.link_world(world_id, full.id, revision=full.revision, sync=sync),
                     lambda link: (self.remember_link(world_id, full.id, link, full.revision, sync), then(link)),
                     on_error=lambda failure: on_error(error_text(failure)))

        def read(reply, error, _code=None):
            revision = reply.get("revision") if isinstance(reply, dict) else None
            if error or not isinstance(revision, int) or isinstance(revision, bool):
                on_error(error or "Connect couldn’t read the world. Try again.")
                return
            if not isinstance(reply.get("mods"), list):   # what it would lose isn't known: nothing is written
                on_error("Connect couldn’t read the world’s mods. Try again.")
                return
            goes = world_loses(reply.get("mods"), full.mods) if callable(ask) else {}
            if goes and not ask(goes):
                on_error("")
                return
            if not call("worlds/update", {"worldId": world_id, "expectedRevision": revision, "mods": mods}, updated,
                        "set this world’s mods"):
                on_error(ERRORS["network"])

        if not call("worlds/get", {"worldId": world_id}, read, "read this world"):
            on_error(ERRORS["network"])
            return False
        return True

    def read_world(self, world_id, then, on_error):
        """The world as worlds/get has it (its revision, mods, map and INI lines), for a preview: ``then(reply)``,
        or ``on_error(words)``. Only its owner may change it."""
        call = self.world_call()
        if call is None:
            on_error(ERRORS["network"])
            return False

        def read(reply, error, _code=None):
            revision = reply.get("revision") if isinstance(reply, dict) else None
            if error or not isinstance(revision, int) or isinstance(revision, bool):
                on_error(error or "Connect couldn’t read the world. Try again.")
            elif reply.get("role") not in (None, "owner") or reply.get("canEdit") is False:
                on_error(OWNER_ONLY)
            else:
                then(reply)

        if not call("worlds/get", {"worldId": world_id}, read, "read this world"):
            on_error(ERRORS["network"])
            return False
        return True

    def use_profile_in_world(self, world_id, full, revision, then, on_error, sync="follow", map_change=False,
                             keep_mods=False, take_out=(), world=None, applied=lambda: None):
        """A settings or world profile in a world, after its preview (``world``: the reply it showed, read at
        ``revision``): ARK's ordinary settings go in as the world's own settings, the profile's other lines become
        the world's (profile_in_world.plan; one worlds/update at that revision; a world changed meanwhile is never
        written over, the preview is read again). A file the profile has no other lines for stays as the world has
        it, unless the player chose to take the world's lines out (``take_out``: its names). A world
        profile also sets the world's mods (and its map when ``map_change``), then links the world to it
        (worlds/modlist); one without mods, or with ``keep_mods``, leaves the world's mods and its link alone.
        ``applied()``: the world has it, whatever comes of the link."""
        call = self.world_call()
        settings = full.settings
        if call is None or settings is None:
            on_error(ERRORS["network"])
            return False
        ini, game = settings.ini or "", settings.game_ini or ""
        if len(ini) > WORLD_INI_MAX or len(game) > WORLD_INI_MAX:   # characters, as sharever.app counts them
            on_error(TOO_LONG_FOR_WORLD)
            return False
        # 0.5.0: the host's own check (Game Studio's render) before anything is written: a profile carrying a
        # password, RCON, a web address or a line the host can't apply never reaches the world.
        from ..ini_safety import profile_problem
        from .mods_parts import world_refusal
        problem = profile_problem(ini, game)
        if problem is not None:
            log.info("A profile was refused before it reached a world: %s", problem[1])
            on_error(world_refusal(problem))
            return False
        from ..profile_in_world import plan
        found = plan(ini, game, world_after(world, full), take_out)
        if any(len(text) > WORLD_INI_MAX for text in found.texts.values()):   # with the world's lines that stay
            on_error(TOO_LONG_FOR_WORLD)
            return False
        body = {"worldId": world_id, "expectedRevision": revision, **found.texts}
        if found.settings:
            body["settings"] = found.settings
        sets_mods = full.kind == "world" and bool(full.mods) and not keep_mods
        if sets_mods:
            body["mods"] = world_mods(full)
        if full.kind == "world" and map_change and settings.map_id:
            body["mapId"] = settings.map_id
        if len(body) == 2:
            on_error(KEPT_AND_NOTHING if keep_mods else NOTHING_TO_USE)
            return False

        def updated(_reply, error, code=None):
            if error:
                on_error(WORLD_CHANGED if code == "stale_revision" else error)
                return
            applied()
            if sets_mods:
                self.act("link", lambda api: api.link_world(world_id, full.id, revision=full.revision, sync=sync),
                         lambda link: (self.remember_link(world_id, full.id, link, full.revision, sync), then(link)),
                         on_error=lambda failure: on_error(error_text(failure)))
            else:
                then(None)

        if not call("worlds/update", body, updated, "change this world’s settings"):
            on_error(ERRORS["network"])
            return False
        return True


# Hooks for the other Mods parts ------------------------------------------------------------------------------
def community_panel(view):
    """The Community tab's content. Part C builds it (views/mods_community.py) and returns its widget here; until
    then a placeholder says what comes."""
    holder = EmptyState()
    holder.set("Globe", "Community lists", "Public lists from other players show here: browse them, follow one or "
                                           "save a copy.")
    return holder


def list_tools(view):
    """Extra buttons on a list's screen after its own, as factories (list screen) -> widget (board M04): Publish
    (or Unpublish) through Community's own flow, and Check list, which opens Mod Doctor for the list as shown."""
    return [publish_tool, check_tool, report_tool]


def tool_button(words, action, kind, glyph, name=None):
    control = button(words, lambda checked=False: action(), kind, glyph)
    control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    control.setAccessibleName(name or words)
    return control


def in_community(screen):
    """The Community tab, for somebody else's list that is in it; else None."""
    full = screen.full
    if full is None or full.mine or full.visibility != "public" or no_longer_shared(full):
        return None
    return getattr(screen.view, "community", None)


def report_tool(screen):
    community = in_community(screen)
    return tool_button("Report", lambda: community.report(screen.full), "secondary", "Flag") if community else None


def publish_tool(screen):
    """Publish (your list, not in Community yet) or Unpublish (in it): the Community tab's own dialogs."""
    full, view = screen.full, screen.view
    community = getattr(view, "community", None)
    if full is None or not full.mine or full.hidden is not None or community is None:
        return None
    if full.visibility == "public":
        return tool_button("Unpublish", lambda: community.unpublish(full, then=screen.read_again), "secondary",
                           "Upload")
    if full.kind != "settings" and not full.mods:
        return None

    def publish():
        from .mods_community import PublishDialog
        PublishDialog(screen.window(), community.model, view.toast, item=full, after=screen.read_again).exec()
    return tool_button("Publish", publish, "secondary", "Upload")


def check_tool(screen):
    """Check list: Mod Doctor for the list's mods as shown here (unsaved changes included)."""
    full, view = screen.full, screen.view
    ai = getattr(view, "ai", None)
    if full is None or full.gone or full.kind not in ("mods", "world") or not screen.draft or ai is None:
        return None

    def check():
        api = ai.api
        if api is None:
            return
        from dataclasses import replace
        from .mods_doctor import DoctorPanel, ListSubject
        shown = replace(screen.full, mods=tuple(screen.draft))
        ai.show(DoctorPanel(ListSubject(api, shown, screen=screen, back=ai.close, saved=screen.doctor_saved), api,
                            ai.toast), screen.full.name)
    return tool_button("Check list", check, "secondary", "Sparkle")


def browse_tools(view):
    """Extra buttons beside the Workshop search on Browse, as widgets. Part B adds "Build a pack" here."""
    return []


def mod_detail_extras(view):
    """Extra parts of a mod's details sheet, as factories (sheet) -> widget, added under its own parts. Known
    issues and Check with Mod Doctor are the sheet's own part now (views/mod_sheet.py: a recent Doctor check and
    Connect's mod notes, never an AI call), so nothing is added here."""
    return []


# The page ---------------------------------------------------------------------------------------------------
class ListCard(PressCard):
    """One list as one row: its red tile, its name, one line of facts, Use in a world and More. A press on it
    opens the list. A pill only when there is something to say: it is shared, or a followed one changed."""

    def __init__(self, item, actions, more=(), open_=None, used=(), api=None):
        super().__init__()
        self.item = item
        self.used = tuple(used)
        self.open_ = open_
        self.narrow = False
        self.first_actions = [(words, action) for words, action, _kind, _icon in actions]
        self.more_actions = list(more)
        if open_ is None:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 13, 16, 13)
        row.setSpacing(14)
        self.picture = RedTile(KIND_ICONS.get(item.kind, "Puzzle"))
        list_pictures.shared().want(self.picture, api, item)
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addStretch(1)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.name = OneLine(item.name, "row-title")
        self.name.setProperty("elides", True)   # a list's name: the whole of it on hover
        top.addWidget(self.name)
        text, tone = shelf_badge(item)
        self.badge = Pill(text, tone)
        # Its one short word whole, always: squeezed beside a long name it was a dot with no word (22 Dec)
        self.badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        set_shown(self.badge, bool(text))
        top.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        words.addLayout(top)
        self.line = FactsLine(shelf_line(item, self.used))   # a separator never ends a line (22 Dec)
        words.addWidget(self.line)
        words.addStretch(1)
        row.addLayout(words, 1)
        self.buttons = {}
        for words_, action, kind, icon_name in actions:
            control = button(words_, action, kind, icon_name)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setAccessibleName(f"{words_}: {item.name}")
            self.buttons[words_] = control
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self.more_button = button("More", self.show_more, "ghost", "More")
        self.more_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more_button.setAccessibleName(f"More for {item.name}")
        set_shown(self.more_button, bool(self.more_actions))
        self.buttons["More"] = self.more_button
        row.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setAccessibleName(f"{item.name}, {self.line.text()}")

    def in_menu(self):
        """What More holds: the rarer actions, and in a small window the row's own as well."""
        return (self.first_actions if self.narrow else []) + self.more_actions

    def show_more(self):
        menu = self.menu = PopMenu(self.more_button, name="listCardMore")
        for words, action in self.in_menu():
            if words in LAST and not menu.isEmpty():
                menu.addSeparator()
            menu.addAction(icon(MORE_ICONS.get(words, "Info"), "secondary", 16), words, action)
        menu.open(align="right")

    def more(self, words):
        """Run a "More" action by its words (what a pick in the menu does)."""
        for name, action in self.in_menu():
            if name == words:
                action()
                return True
        return False

    def set_narrow(self, narrow):
        """A small window: the words get the room, and the row's buttons are in More."""
        if narrow != self.narrow:
            self.narrow = narrow
            for words, _action in self.first_actions:
                set_shown(self.buttons[words], not narrow)
            set_shown(self.more_button, bool(self.in_menu()))

    def mousePressEvent(self, event):   # noqa: N802
        if self.open_ is not None and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.open_(self.item)
            return
        super().mousePressEvent(event)


class ModsView(QWidget):
    """The Mods page."""

    def __init__(self, ctx, model=None):
        super().__init__()
        self.ctx = ctx
        self.tab = "browse"
        self.model = model or ModsModel(ctx)
        self.model.changed.connect(self.redraw)
        # A method, not a lambda: the model's connection to a lambda that holds this page kept the page (and its
        # window) alive after it was deleted.
        self.model.failed.connect(self.model_failed)
        self.pictures = mod_pictures.shared()
        self.screen = None   # an open list's ListScreen
        self.sheet = None    # a mod's details sheet (views/mod_sheet.py) while it is open
        widget, layout = page(roomy=True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.home = QWidget()
        home = QVBoxLayout(self.home)
        home.setContentsMargins(0, 0, 0, 0)
        home.setSpacing(22)
        self.heading, self.summary, actions = header(home, "Mods")
        from .friends import beside
        beside(self.heading, hint(WHAT))   # the same place as on Friends
        # One Import for everything that comes from elsewhere: a Steam collection, a file, a folder, text, a code
        self.import_any = button("Import", self.open_import_menu, "secondary", "Link")
        self.import_any.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        actions.addWidget(self.import_any)
        self.import_menu = None
        from .mods_interrupted import InterruptedCard
        self.interrupted = InterruptedCard(ctx, self.home, running=True)   # a server's mod download, running, paused or cut off
        home.addWidget(self.interrupted)
        self.tabs = TabStrip()
        for key, words in TABS:
            self.tabs.add(key, words, lambda k=key: self.show_tab(k))
        strip = QHBoxLayout()
        strip.setSpacing(12)
        strip.addWidget(self.tabs)
        strip.addStretch(1)
        self.new_list = button("New list", self.start_list, "primary", "Plus")
        self.new_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.new_list.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        keep = self.new_list.sizePolicy()
        keep.setRetainSizeWhenHidden(True)   # the tabs' line is as high on every tab
        self.new_list.setSizePolicy(keep)
        self.new_list.hide()
        strip.addWidget(self.new_list, 0, Qt.AlignmentFlag.AlignVCenter)
        home.addLayout(strip)
        self.tabs.select("browse", animate=False)
        self.panels = {"browse": self.build_browse()}
        home.addWidget(self.panels["browse"])
        self.states, self.skeletons, self.lists = {}, {}, {}
        self.panels["mine"] = self.build_mine()
        home.addWidget(self.panels["mine"])
        # Mods part C hook: the Community tab's content comes from community_panel (views/mods_community.py).
        self.panels["community"] = community_panel(self)
        home.addWidget(self.panels["community"])
        from .mods_community import attach as attach_community
        attach_community(self, home)   # replaces the placeholder with the live Community panel
        layout.addWidget(self.home)
        self.detail = QVBoxLayout()
        self.detail.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.detail)
        layout.addStretch()
        self.cards = {scope: [] for scope in self.lists}
        self.part_heads = {scope: [] for scope in self.lists}
        self.signatures = {}
        # Mods part B hook: Mod Doctor (a Check on each list) and Build a pack (views/mods_builder.py)
        from .mods_builder import AiScreens
        self.ai = AiScreens(self, actions)
        actions.addWidget(self.ai.build_button)   # after Import
        mods_here = getattr(ctx, "client_mods", None)
        if mods_here is not None and hasattr(mods_here, "changed"):
            mods_here.changed.connect(self.show_worlds)
        self.redraw()

    def build_browse(self):
        browse = QWidget()
        box = QVBoxLayout(browse)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(14)
        self.added_now = {}     # world id -> mod ids added here, until that world's own list says so
        self.world_mods = {}    # mod id -> the names of your worlds that have it
        self.search = ModsGrid(self.worlds_with)
        self.search.add.connect(self.add_anywhere)
        self.search.opened.connect(self.open_mod)
        self.browse_row = QHBoxLayout()
        self.browse_row.setSpacing(10)
        for widget in browse_tools(self):   # Mods part B hook point
            self.browse_row.addWidget(widget)
        box.addLayout(self.browse_row)
        box.addWidget(self.search)
        self.intro = EmptyState()
        self.intro.set("Search", *SEARCH_FIRST)
        box.addWidget(self.intro)
        self.search.field.textChanged.connect(lambda _text: self.show_intro())
        self.search.browsing.connect(lambda _on: self.show_intro())
        box.addStretch(1)   # a tall window's room goes under it all, not between the search and its card
        return browse

    def build_mine(self):
        """My lists: mod lists, world profiles and settings profiles, each its own part when there are any (the
        ones a world uses first), then the lists you follow. Nothing here folds."""
        panel = QWidget()
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self.list_filter = QLineEdit()   # only once there are more than a handful (render_scope)
        self.list_filter.setPlaceholderText(FIND_LIST)
        self.list_filter.setAccessibleName(FIND_LIST)
        self.list_filter.setClearButtonEnabled(True)
        self.list_filter.setMaxLength(80)
        self.list_filter.addAction(icon("Search", "secondary", 16), QLineEdit.ActionPosition.LeadingPosition)
        self.list_filter.textChanged.connect(lambda _text: self.redraw())
        self.list_filter.hide()
        column.addWidget(self.list_filter)
        self.build_scope("mine", column)
        self.follow_part = QWidget()
        under = QVBoxLayout(self.follow_part)
        under.setContentsMargins(0, 18, 0, 0)
        under.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.follow_head = label("Following", "section")
        head.addWidget(self.follow_head)
        head.addWidget(hint(FOLLOW_HINT), 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        under.addLayout(head)
        self.build_scope("following", under)
        self.follow_part.hide()
        column.addWidget(self.follow_part)
        return panel

    def build_scope(self, scope, column):
        """The rows of one kind of list, and what stands in their place while there are none."""
        skeleton = Skeleton(3, "Loading lists")
        skeleton.hide()
        column.addWidget(skeleton)
        state = EmptyState()
        state.hide()
        column.addWidget(state)
        holder = QVBoxLayout()
        holder.setSpacing(10)
        column.addLayout(holder)
        self.states[scope], self.skeletons[scope], self.lists[scope] = state, skeleton, holder

    def model_failed(self, words):
        self.toast("Couldn’t do that", words)

    def toast(self, title, body="", *more):
        show = getattr(self.ctx, "toast", None)
        if callable(show):
            show(title, body, *more)

    # Hooks the list screen asks for ----------------------------------------------------------------------
    def list_tools(self):
        return list_tools(self)   # Mods part B hook point

    def lists_changed(self, scopes):
        self.model.reload(scopes)

    # Tabs -------------------------------------------------------------------------------------------------
    def show_tab(self, key):
        key = "mine" if key == "following" else key   # the followed lists stand under yours
        if self.screen is not None and not self.close_list(lambda: self.show_tab(key)):
            self.tabs.select(self.tab)
            return
        if key == "browse" and self.tab != "browse":
            self.model.browse_opened()
        self.tab = key
        self.tabs.select(key)
        for scope in ("mine", "following") if key == "mine" else ():
            if self.model.lists.get(scope) is None or scope in self.model.errors:
                self.model.load(scope)
        self.redraw()

    def refresh(self):
        """The page is opening: read the open tab's lists, and Following for its count and dot."""
        mods_here = getattr(self.ctx, "client_mods", None)
        if mods_here is not None and getattr(mods_here, "inventory", ()) is None and hasattr(mods_here,
                                                                                          "read_inventory"):
            mods_here.read_inventory()   # off the UI thread: Browse's Installed badges come with its changed
        self.model.browse_opened()   # the page opening: a read refused earlier may be tried again
        self.model.load("following")
        if self.tab == "mine" or self.model.lists.get("mine") is None:
            self.model.load("mine")
        self.redraw()

    def back_one(self):
        """The mouse's back button: a mod's details sheet closes first, then an open list."""
        if self.sheet is not None:
            return self.sheet.close_sheet()
        return self.screen is not None and self.close_list()

    def set_tab_text(self, key, text, dot=False):
        """A tab's words, and (``dot``) the app's small red dot after them: a followed list changed."""
        set_tab_words(self.tabs, key, text, dot)

    def redraw(self):
        model = self.model
        mine, changed = tab_text("My lists", model.list_count()), model.changed_count()
        self.set_tab_text("mine", mine, dot=bool(changed))
        self.tabs.tabs["mine"].setAccessibleName(mine + (f", {changed} you follow changed" if changed else ""))
        set_shown(self.home, self.screen is None)
        set_shown(self.new_list, self.tab == "mine" and model.live)
        if self.tab == "browse":
            model.read_members()   # your lists' mods, for a mod's own sheet (once per revision)
            self.show_worlds()
        for key, panel in self.panels.items():
            set_shown(panel, key == self.tab)
        if self.tab == "mine":
            self.render_scope("mine")
            self.render_scope("following")

    def render_scope(self, scope):
        model = self.model
        page_ = model.lists.get(scope)
        count = len(page_.lists) if page_ is not None and model.live else 0
        if scope == "mine":
            many = count > HANDFUL
            if not many and self.list_filter.text():
                self.list_filter.clear()   # gone with its field: nothing stays filtered out of sight (redraws)
            set_shown(self.list_filter, many)
        typed = self.list_filter.text() if scope == "mine" else ""
        found = matching.search(page_.lists, typed, lambda item: list_names(item, model.known.get(item.id))) \
            if count and typed.strip() else None
        state = self.state_for(scope)
        if state is None and found is not None and not found:
            state = ("Search", f"No list of yours matches “{typed.strip()}”",
                     "Try a list’s name, or a mod that is in it.",
                     (("Clear the search", self.list_filter.clear, "secondary", "Close"),))
        loading = state == "loading"
        set_shown(self.skeletons[scope], loading)
        set_shown(self.states[scope], state is not None and not loading)
        if state is not None and not loading:
            self.states[scope].set(*state)
        items = page_.lists if page_ is not None and model.live else ()
        used = {item.id: tuple(model.worlds_using(item.id)) for item in items} if scope == "mine" else {}
        items = tuple(sorted(items, key=lambda item: not used.get(item.id)))   # a world uses it: first; else as saved
        if found is not None:
            items = tuple(found)   # the best match first
        if scope == "following" and model.live:
            items = items + model.gone_items()
        if scope == "following":
            # Shown once there is one. An error or a load says so only in place of lists that were there: the page
            # has its own state above
            set_shown(self.follow_part, bool(items))
            self.follow_head.setText(f"Following · {len(items)}" if items else "Following")
        signature = (items, tuple(model.cache.whole(item.id) is not None for item in items if item.gone),
                     tuple(sorted(used.items())), found is not None)
        if self.signatures.get(scope) == signature:
            return
        self.signatures[scope] = signature
        for old in (*self.cards[scope], *self.part_heads[scope]):
            self.lists[scope].removeWidget(old)
            old.hide()
            old.deleteLater()
        self.cards[scope] = [ListCard(item, self.actions_for(scope, item), self.more_for(scope, item),
                                      None if item.gone else self.open_list, used=used.get(item.id, ()), api=self.model.api)
                             for item in items]
        self.part_heads[scope] = []
        parts = PARTS if scope == "mine" and found is None else (None,)   # words typed: the best match first, no parts
        for kind in parts:
            part = [card for card in self.cards[scope] if kind in (None, card.item.kind)]
            if part and kind is not None:
                head = label(f"{PARTS[kind]} · {len(part)}", "section")
                head.setContentsMargins(0, 14 if self.part_heads[scope] else 0, 0, 0)
                self.part_heads[scope].append(head)
                self.lists[scope].addWidget(head)
            for widget in part:
                widget.set_narrow(self.width() < NARROW)
                self.lists[scope].addWidget(widget)

    def resizeEvent(self, event):   # noqa: N802
        narrow = event.size().width() < NARROW   # decided before the page lays its cards out
        for cards in self.cards.values():
            for card in cards:
                card.set_narrow(narrow)
        super().resizeEvent(event)

    def state_for(self, scope):
        """None (show the cards), "loading", or (glyph, title, detail, actions) for the tab's EmptyState."""
        model = self.model
        if not model.live:
            return ("Info", "Not on Sharever yet", NOT_YET, ())
        page_ = model.lists.get(scope)
        code = model.error_codes.get(scope)
        retry = (("Try again", lambda: model.load(scope), "primary", "Refresh"),)
        if code is not None and page_ is None:
            if code == "network":
                return ("Alert", OFFLINE[0], OFFLINE[1], retry)
            if code == "unauthorized":
                return ("Lock", "Signed out", ERRORS["unauthorized"], ())
            return ("Alert", "Sharever isn’t answering", model.errors.get(scope, ""), retry)
        if page_ is None:
            return "loading"
        if not page_.lists and not (scope == "following" and model.gone_items()):
            glyph, title, detail = EMPTY[scope]
            if scope == "mine":
                return glyph, title, detail, (("New list", self.start_list, "primary", "Plus"),)
            return glyph, title, detail, (("Enter a code", self.open_code, "primary", "Link"),
                                          ("Open Community", lambda: self.show_tab("community"), "secondary", None))
        return None

    def actions_for(self, scope, item):
        model = self.model
        usable = (item.kind != "mods" or item.mod_count) and not no_longer_shared(item)
        if scope == "mine":
            first = (("Use in a world", lambda checked=False, i=item: self.use_item_in_world(i), "secondary",
                      "Worlds"),) if usable else ()
            return first
        remove = (("Remove", lambda checked=False, i=item: self.remove(i), "secondary", "trash"),)
        if item.gone:   # deleted by its owner: a copy of the last revision this PC got, if it kept one
            kept = model.cache.whole(item.id)
            copy = (("Save a copy", lambda checked=False, i=item, k=kept: model.save_copy(
                full=k, then=lambda: self.toast("Copy saved", i.name)), "secondary", "Copy"),) if kept else ()
            return copy + remove
        first = (("See what changed", lambda checked=False, i=item: self.what_changed(i), "primary", "swap"),) \
            if item.changed and not no_longer_shared(item) else ()
        world = (("Use in a world", lambda checked=False, i=item: self.use_item_in_world(i), "secondary",
                  "Worlds"),) if usable else ()
        if no_longer_shared(item):   # the last chance to keep it: a button, not under More
            copy = (("Save a copy", lambda checked=False, i=item: model.save_copy(
                i, then=lambda: self.toast("Copy saved", i.name)), "secondary", "Copy"),)
            return first + world + copy + remove
        return first + world

    def more_for(self, scope, item):
        if scope == "mine":
            return (("Open", lambda i=item: self.open_list(i)), ("Share", lambda i=item: self.share(i)),
                    ("Rename", lambda i=item: self.rename(i)),
                    ("Duplicate", lambda i=item: self.model.save_copy(i, then=lambda: self.toast("Copy saved", i.name))),
                    ("Delete", lambda i=item: self.delete(i)))
        if item.gone:
            return ()
        copy = () if no_longer_shared(item) else ((
            "Save a copy", lambda i=item: self.model.save_copy(i, then=lambda: self.toast("Copy saved", i.name))),)
        return (("Open", lambda i=item: self.open_list(i)), *copy, ("Unfollow", lambda i=item: self.unfollow(i)))

    # A list's own screen ----------------------------------------------------------------------------------
    def open_list(self, item, name="", kind="mods", back_words=None):
        from .mods_list import ListScreen
        if self.screen is not None and not self.close_list(lambda: self.open_list(item, name, kind, back_words)):
            return
        back = back_words or "My lists"
        self.screen = ListScreen(self, item, name=name, back_words=back, kind=kind)
        self.screen.closed.connect(self.list_closed)
        self.detail.addWidget(self.screen)
        self.redraw()

    def close_list(self, then=None):
        """Close the open list (asks first when it has unsaved changes); True when it closed. While a save is on
        its way it closes after the answer, and ``then`` runs once it did."""
        return self.screen is None or self.screen.close_screen(then=then)

    def list_closed(self):
        screen, self.screen = self.screen, None
        if screen is not None:
            self.detail.removeWidget(screen)
            screen.hide()
            screen.deleteLater()
        if self.strip is not None:
            self.strip.follow()
        self.model.reload(("mine", "following"))
        self.redraw()

    strip = None   # the window's docked bar for an open list's changes (mods_list.ListStrip)

    def start_list(self):
        if not self.model.live:
            return
        chosen = NewListDialog.ask(self.window(), "New list", "Create")
        if isinstance(chosen, str):
            chosen = (chosen, "mods")
        if chosen and chosen[0]:
            self.open_list(None, name=chosen[0], kind=chosen[1])

    # Actions ----------------------------------------------------------------------------------------------
    # Add: to a world, or to a list -------------------------------------------------------------------------
    def worlds_with(self, mod_id):
        return self.world_mods.get(mod_id, ())

    def show_worlds(self):
        """The cards' "In Ragnarok", from what this PC last read of your worlds and what was added here since."""
        from .worlds import uuid_key
        lists = {uuid_key(world_id): read[0] for world_id, read in (
            getattr(getattr(self.ctx, "client_mods", None), "lists", None) or {}).items()}
        found = {}
        for world_id, name in self.model.worlds():
            ids = {str(number) for number in lists.get(uuid_key(world_id)) or ()}
            waiting = self.added_now.get(world_id)
            if waiting is not None:
                waiting -= ids   # its own list has them now
                ids |= waiting
            for mod_id in ids:
                found.setdefault(mod_id, []).append(name)
        self.world_mods = {mod_id: tuple(names) for mod_id, names in found.items()}
        self.search.refresh_added()

    def add_anywhere(self, item):
        """A card's Add. With one world the mod goes in at once; else a short list asks where."""
        worlds = self.model.worlds()
        inside = self.worlds_with(item.id)
        if len(worlds) == 1 and not inside:
            return self.put_in(worlds[0], item)
        menu = self.add_menu(item, worlds, inside)
        menu.open(align="left")
        return menu

    def add_menu(self, item, worlds, inside=()):
        card = self.search.card_ids.get(item.id)
        menu = PopMenu(card.button if card is not None else None, name="addMod")
        for world in worlds:
            action = menu.addAction(icon("Worlds", "secondary", 16), world[1], lambda w=world: self.put_in(w, item))
            if world[1] in inside:
                refuse(action, "Already there")
        if not worlds and self.create_view() is not None:
            menu.addAction(icon("Plus", "secondary", 16), "Make a world first", self.make_world)
        if not menu.isEmpty():
            menu.addSeparator()
        menu.addAction(icon("Puzzle", "secondary", 16), "One of my lists", lambda: self.add_mod(item))
        self.adding = menu
        return menu

    def make_world(self):
        from .common import NEW_WORLD
        self.ctx.window.open_view(NEW_WORLD)

    def put_in(self, world, item):
        """``item`` into one world. The mods it needs are named first; without any it goes in at this press."""
        from .mods_browse import AddToWorld, add_to_world
        world_id, name = world
        if any(mod_id != item.id for mod_id in getattr(item, "requires", ()) or ()):
            return AddToWorld(self.window(), self.model, item, self.toast, world=world_id,
                              added=lambda w, n, ids: self.went_in(w, n, item, ids)).exec()
        went = []

        def done(words, _needs=0):
            if words is None:
                self.went_in(world_id, name, item, tuple(went))
            else:
                self.toast(f"{item.title} wasn’t added", words, "warning")
        add_to_world(self.model, world_id, item, done, needs=(), went=went)

    def went_in(self, world_id, name, item, ids):
        self.added_now.setdefault(world_id, set()).update(ids)
        self.show_worlds()
        more = f" with {plural(len(ids) - 1, 'mod')} it needs" if len(ids) > 1 else ""
        self.toast(f"Added to {name}", f"{item.title}{more}. It’s there from the world’s next start.", "success",
                   ("Undo", lambda: self.take_out(world_id, name, item, ids)))

    def take_out(self, world_id, name, item, ids):
        from .mods_browse import take_from_world

        def done(words):
            if words is not None:
                return self.toast(f"{item.title} is still in {name}", words, "warning")
            self.added_now.get(world_id, set()).difference_update(ids)
            here = getattr(self.ctx, "client_mods", None)
            for known in tuple(getattr(here, "lists", None) or ()):
                if same_world(known, world_id) and callable(getattr(here, "reread", None)):
                    here.reread(known)   # it may have read the world while the mod was in
            self.show_worlds()
            self.toast(f"Taken out of {name}", item.title)
        take_from_world(self.model, world_id, set(ids), done)

    def installed_here(self, mod_id):
        """Whether ARK's Mods folder on this PC has the mod (the folder as last read, never read here)."""
        inventory = getattr(getattr(self.ctx, "client_mods", None), "inventory", None)
        return any(entry[0] == mod_id for entry in inventory or ())

    def add_to_world(self, mod, needs=None):
        """Add to world; the mods it needs come along (``needs`` from the sheet, else its ``requires``)."""
        from .mods_browse import AddToWorld
        AddToWorld(self.window(), self.model, mod, self.toast, needs=needs).exec()

    def show_intro(self):
        """"Find a mod" until there is something to see: hidden while mods are listed or words are typed."""
        set_shown(self.intro, not self.search.field.text().strip() and self.search.query is None)

    def add_mod(self, mod):
        self.add_mods([mod])

    def add_mods(self, mods, needs=None):
        """Add Workshop mods to one of your mod lists: the only one, the one you choose, or a new "My mods". The
        mods they need come along (``needs`` chosen on the details sheet, else every one their ``requires`` names)
        and the toast says so: "Added Primal Fear and 1 mod it needs"."""
        mods = list(mods)
        if not mods:
            return
        if not self.model.live:
            self.toast("Lists aren’t ready yet", NOT_YET)
            return
        if needs is None and len(mods) > 1:
            needs = ()   # a Steam collection comes in as its author made it
        if self.screen is not None and self.screen.mine and len(mods) == 1 and self.screen.add_mod(mods[0], needs):
            return
        mine = self.model.lists.get("mine")
        mods_lists = [item for item in (mine.lists if mine else ()) if item.kind == "mods" and item.mine]
        target = mods_lists[0] if len(mods_lists) == 1 else None
        if len(mods_lists) > 1:
            target = AddToList.choose(self.window(), mods_lists)
            if target is False:
                return
        what = mods[0].title if len(mods) == 1 else plural(len(mods), "mod")

        def added():
            where = f"→ {target.name if target else 'My mods'}"
            count = getattr(self.model, "needs_added", 0)
            if count:
                they = "it needs" if len(mods) == 1 else "they need"
                self.toast(f"Added {what} and {plural(count, 'mod')} {they}", where)
            else:
                self.toast("Added", f"{what} {where}")
        self.model.add_mods(target, mods, then=added, needs=needs)

    def open_mod(self, mod):
        """A mod's details: the side sheet (board M02) sliding in over the page. One sheet at a time."""
        from .mod_sheet import ModSheet
        if self.sheet is not None:
            self.sheet.close_sheet()
        sheet = ModSheet.show_over(self, mod, self.sheet_actions())
        self.sheet = sheet
        sheet.closed.connect(lambda: setattr(self, "sheet", None) if self.sheet is sheet else None)
        return sheet

    def sheet_actions(self):
        """What a details sheet opened from anywhere can do: add to a list or a world (with the mods it needs),
        check it with Mod Doctor, and what this PC and your lists already hold."""
        from .mod_sheet import SheetActions
        return SheetActions(
            add_to_list=lambda item, needs: self.add_mods([item], needs=needs),
            add_to_world=lambda item, needs: self.add_to_world(item, needs),
            doctor=lambda item, needs: self.ai.open_mod_doctor(item, needs),
            in_lists=lambda mod_id: [item.name for item in self.model.lists_with(mod_id)],
            installed=self.installed_here, client_mods=getattr(self.ctx, "client_mods", None),
            workshop=self.search.workshop, pictures=self.pictures, toast=self.toast,
            describer=self.describer())

    def describer(self):
        """The Details sheet's AI summaries (mods/describe): one for the page, so a summary read once stays."""
        if getattr(self, "_describer", None) is None:
            from ..mods_ai import Describer
            self._describer = Describer(lambda: self.model.api)
        return self._describer

    def share(self, item):
        def show(full):
            ShareDialog(self.window(), self.model, full, self.toast,
                        saved=lambda _full: self.model.reload(("mine",))).exec()
        self.model.get(item.id, show)

    def rename(self, item):
        name = NameDialog.ask(self.window(), "Rename the list", "Rename", item.name,
                              public=item.visibility == "public")
        if name and name != item.name:
            self.model.get(item.id, lambda full: self.model.save_list(
                full, lambda saved: self.toast("Renamed", saved.name), name=name))

    def delete(self, item):
        if confirm(self.window(), f"Delete {item.name}?", delete_words(item), "Delete", destructive=True):
            self.model.delete(item, lambda: self.toast("List deleted", item.name))

    def unfollow(self, item):
        if confirm(self.window(), f"Unfollow {item.name}?",
                   "You stop seeing its new versions. Worlds that use it keep their mods.", "Unfollow"):
            self.model.unfollow(item)

    def remove(self, item):
        """A list that isn't shared any more leaves Following (and this PC's copy of it goes)."""
        if confirm(self.window(), f"Remove {item.name}?",
                   "It leaves Following. Worlds that used it keep their mods.", "Remove"):
            self.model.forget(item, then=lambda: self.toast("Removed", item.name))

    def what_changed(self, item):
        from .mods_list import WhatChanged
        old = item.seen_revision if item.seen_revision and item.seen_revision < item.revision else item.revision - 1
        WhatChanged(self.window(), self.model, item, max(1, old), item.revision, seen=item.following,
                    use_in_world=self.use_in_world, pictures=self.pictures).exec()

    def use_item_in_world(self, item):
        self.model.get(item.id, self.use_in_world)

    def use_in_world(self, full):
        """Use a list in one of your worlds: a mod list sets its mods; a settings or world profile shows what
        changes in the world first (mods_kinds.UseProfileInWorld)."""
        new_world = self.new_world_with if self.create_view() is not None else None
        if full.kind == "mods":
            UseInWorld(self.window(), self.model, full, self.toast, new_world=new_world).exec()
        else:
            from .mods_kinds import UseProfileInWorld
            UseProfileInWorld(self.window(), self.model, full, self.toast, new_world=new_world).exec()

    # New world from Mods (build26) ----------------------------------------------------------------------
    def create_view(self):
        """New world's page (views/create_world), or None when this page stands alone."""
        from .common import NEW_WORLD
        views = getattr(getattr(self.ctx, "window", None), "views", None)
        view = views[NEW_WORLD] if views and len(views) > NEW_WORLD else None
        return view if hasattr(view, "start_from_list") else None

    def new_world_with(self, full):
        """New world with this list: the short sheet (its name, a map if the list has none, who plays, Create),
        with More options into the full New world flow. Its mods go in (a profile's settings too) and the
        world is linked to it."""
        view = self.create_view()
        if view is None:
            return False
        if callable(getattr(view, "quick_create", None)):
            from .quick_world import QuickWorld
            QuickWorld(self.window(), view, full).exec()
            return True
        return view.start_from_list(full)

    def new_world_from(self, profile):
        """New world with an import applied (Import's "Create a world with this")."""
        view = self.create_view()
        return view is not None and view.start_from_profile(profile)

    def open_import_menu(self):
        menu = self.import_menu
        if menu is None:
            menu = self.import_menu = PopMenu(self.import_any, name="importMods")
            for key, words, glyph in IMPORTS:
                menu.addAction(icon(glyph, "secondary", 16), words, lambda k=key: self.open_import_any(k))
            menu.addSeparator()
            menu.code = menu.addAction(icon("Link", "secondary", 16), "A friend’s code", self.open_code)
        refuse(menu.code, "" if self.model.live else NOT_YET)
        menu.open(align="right")
        return menu

    def open_import_any(self, start=None):
        if start == "collection":   # its mods go straight into a list; it says what Steam left out
            from .mods_browse import ImportCollection
            return ImportCollection(self.window(), self.search.workshop, self.add_mods).exec()
        from .mods_import import open_import
        return open_import(self, provider=self.search.workshop, start=start)

    def open_code(self):
        if self.model.live:
            CodeDialog(self.window(), self.model, self.toast,
                       use_in_world=lambda item: self.use_in_world(item)).exec()
