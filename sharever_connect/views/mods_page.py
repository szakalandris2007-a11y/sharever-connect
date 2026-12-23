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
from collections import deque

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QMenu, QSizePolicy, QVBoxLayout, QWidget

from .. import mod_pictures
from ..background import read_later
from ..components import IconTile, OneLine, Pill, Skeleton, button, confirm, label, set_shown
from ..mods_api import MAX_MODS, WORLD_INI_MAX, ModEntry, ModList, ModsApi, ModsError
from ..mods_follow import CHECK_MOST, GONE_CODES, FollowCache, world_mods
from ..pages import header, page
from ..theme import TabStrip
from .mods_dialogs import AddToList, CodeDialog, ModDetail, NameDialog, NewListDialog, ShareDialog, UseInWorld
from .mods_parts import KIND_ICONS, EmptyState, FactsLine, badge, list_line, no_longer_shared, plural
from .workshop_results import WorkshopResults

log = logging.getLogger("sharever.mods_page")

SUBTITLE = "Find mods, keep them in lists and share a list with a code."
TABS = (("browse", "Browse"), ("mine", "My lists"), ("following", "Following"), ("community", "Community"))
NOT_YET = ("Shared mod lists aren’t on sharever.app yet. Browse works now; lists, codes and following turn on by "
           "themselves when sharever.app has them.")
FOLLOW_LINE = "Following never changes a world. A new version waits until the world’s creator applies it."
LISTS_LINE = "A list is a set of mods in order. A world that uses one keeps its own copy."
BROWSE_NOTE = "Mods are other people’s code from the Steam Workshop. Connect checks each one arrives intact."
SEARCH_FIRST = ("Find a mod", "Type a mod’s name above. Its picture, size and subscribers come from the Steam "
                "Workshop.")
EMPTY = {"mine": ("Puzzle", "No lists yet", "Start one here, or add mods from Browse."),
         "following": ("Users", "Not following anything yet", "Type a code from a friend to follow their list.")}
OFFLINE = ("You are offline", "Connect couldn’t reach sharever.app. The mods on this PC still work.")
ERRORS = {"network": "Connect couldn’t reach sharever.app. It tries again when you open this tab.",
          "unauthorized": "Sign in to your Sharever account to see your lists.",
          "rate_limited": "sharever.app asked Connect to slow down. Try again in a minute.",
          "not_found": "That code doesn’t match a list. Check it and try again.",
          "limit_reached": "You have as many lists as an account can keep. Delete one to make room.",
          "conflict": "This list changed meanwhile. Open it again to see the newest version.",
          "payload_too_large": "That list is too big to save. Take some mods off and try again."}
WORLD_CHANGED = "The world changed meanwhile. Try again."
OWNER_ONLY = "Only the world’s owner can change its mods and settings."
TOO_LONG_FOR_WORLD = ("These settings are longer than a world can hold (200,000 characters in each file). Shorten "
                      "them first.")
PROFILES_ROW = ("Settings and world profiles", "{count}. They are shared and followed the same way.")
NARROW = 940   # a page narrower than this puts a list card's buttons under its words (board M23)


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


def error_text(error):
    code = getattr(error, "code", "")
    return ERRORS.get(code, "Something went wrong on sharever.app. Try again in a moment.")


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
        return [(world_id, names.get(world_id), revision, mode) for world_id, (revision, mode) in found.items()]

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

    def load(self, scope):
        api = self.api
        if api is None or not self.live or scope in self.loading:
            return False
        self.loading.add(scope)
        self.changed.emit()
        cache = self.cache
        known, read_disk = cache.ids(), not cache.loaded

        def work():
            try:
                page = api.lists(scope)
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
        """Write the kept followed lists to disk, off the UI thread."""
        cache, docs = self.cache, dict(self.cache.docs)
        read_later(self, "followed lists", lambda: cache.write(docs), lambda _done: None)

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
                log.info("A Mods action (%s) failed: %s", key, type(error).__name__)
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
            self.known.pop(item.id, None)   # Browse's "In 2 of your lists" stops counting it at once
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
        """Take your list out of Community (modlists/unpublish), then read it again."""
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

    def use_in_world(self, world_id, full, sync, then, on_error, retried=False):
        """The world's mods become the list's (worlds/get, then worlds/update at that revision), then the world
        is linked to the list (worlds/modlist, ``sync`` follow or pinned). ``on_error(words)``."""
        call = self.world_call()
        if call is None:
            on_error(ERRORS["network"])
            return False
        mods = world_mods(full)   # each with a label: the site refuses a mod without one

        def updated(reply, error, code=None):
            if error:
                if code == "stale_revision" and not retried:
                    self.use_in_world(world_id, full, sync, then, on_error, retried=True)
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

    def use_profile_in_world(self, world_id, full, revision, then, on_error, sync="follow", map_change=False):
        """A settings or world profile in a world, after its preview (read at ``revision``): the world's INI lines
        become the profile's (worlds/update iniOverrides and gameIniOverrides at that revision; a world changed
        meanwhile is never written over, the preview is read again). A world profile also sets the world's mods
        (and its map when ``map_change``), then links the world to it (worlds/modlist)."""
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
        body = {"worldId": world_id, "expectedRevision": revision, "iniOverrides": ini, "gameIniOverrides": game}
        if full.kind == "world":
            body["mods"] = world_mods(full)
            if map_change and settings.map_id:
                body["mapId"] = settings.map_id

        def updated(_reply, error, code=None):
            if error:
                on_error(WORLD_CHANGED if code == "stale_revision" else error)
            elif full.kind == "world":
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
    return [publish_tool, check_tool]


def tool_button(words, action, kind, glyph, name=None):
    control = button(words, lambda checked=False: action(), kind, glyph)
    control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    control.setAccessibleName(name or words)
    return control


def publish_tool(screen):
    """Publish (your list, not in Community yet) or Unpublish (in it): the Community tab's own dialogs."""
    full, view = screen.full, screen.view
    community = getattr(view, "community", None)
    if full is None or not full.mine or full.hidden is not None or community is None:
        return None
    if full.visibility == "public":
        return tool_button("Unpublish", lambda: community.unpublish(full, then=screen.load), "secondary", "Upload")
    if full.kind != "settings" and not full.mods:
        return None

    def publish():
        from .mods_community import PublishDialog
        PublishDialog(screen.window(), community.model, view.toast, item=full, after=screen.load).exec()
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
        ai.show(DoctorPanel(ListSubject(api, shown, screen=screen, back=ai.close), api, ai.toast), screen.full.name)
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
class ListCard(QFrame):
    """One list: its kind's tile, name and badge, the line under it, and its actions on the right (under it in a
    small window). A press on the card opens the list; "More" holds the rarer actions."""

    def __init__(self, item, actions, more=(), open_=None, used=()):
        super().__init__()
        self.item = item
        self.used = tuple(used)
        self.open_ = open_
        self.more_actions = list(more)
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        if open_ is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.flow = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.flow.setContentsMargins(20, 16, 20, 16)
        self.flow.setSpacing(14)
        head = QHBoxLayout()
        head.setSpacing(14)
        head.addWidget(IconTile(KIND_ICONS.get(item.kind, "Puzzle"), 44), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.name = OneLine(item.name, "row-title")
        self.name.setProperty("elides", True)   # a list's name: the whole of it on hover
        top.addWidget(self.name)
        text, tone = badge(item)
        self.badge = Pill(text, tone)
        # Its one short word whole, always: squeezed beside a long name it was a dot with no word (22 Dec)
        self.badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        set_shown(self.badge, bool(text))
        top.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        words.addLayout(top)
        # Its facts wrap onto a second line rather than end in "revis…" beside the buttons (22 Dec)
        self.line = FactsLine(list_line(item, used=self.used))   # a separator never ends a line (22 Dec)
        words.addWidget(self.line)
        head.addLayout(words, 1)
        self.flow.addLayout(head, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        self.buttons = {}
        for words_, action, kind, icon_name in actions:
            control = button(words_, action, kind, icon_name)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setAccessibleName(f"{words_}: {item.name}")
            self.buttons[words_] = control
            self.actions.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        if self.more_actions:
            more_button = button("More", self.show_more, "ghost", "More")
            more_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            more_button.setAccessibleName(f"More for {item.name}")
            self.buttons["More"] = more_button
            self.actions.addWidget(more_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.flow.addLayout(self.actions)
        self.setAccessibleName(f"{item.name}, {list_line(item, used=self.used)}")

    def show_more(self):
        menu = QMenu(self)
        for words, action in self.more_actions:
            menu.addAction(words, action)
        control = self.buttons["More"]
        menu.exec(control.mapToGlobal(control.rect().bottomLeft()))

    def more(self, words):
        """Run a "More" action by its words (what a pick in the menu does)."""
        for name, action in self.more_actions:
            if name == words:
                action()
                return True
        return False

    def set_narrow(self, narrow):
        """A small window: the buttons go under the words (board M23)."""
        direction = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        if self.flow.direction() != direction:
            self.flow.setDirection(direction)
            self.actions.setAlignment(Qt.AlignmentFlag.AlignLeft if narrow else Qt.AlignmentFlag.AlignRight)
            self.updateGeometry()

    def mousePressEvent(self, event):   # noqa: N802
        if self.open_ is not None and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.open_(self.item)
            return
        super().mousePressEvent(event)


class ProfilesRow(QFrame):
    """My lists' row for settings and world profiles (board M03): a press shows them under it, another hides them."""

    def __init__(self, toggle):
        super().__init__()
        self.toggle = toggle
        self.open = False
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 14, 20, 14)
        row.setSpacing(14)
        row.addWidget(IconTile(KIND_ICONS["settings"], 44), 0, Qt.AlignmentFlag.AlignVCenter)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = OneLine(PROFILES_ROW[0], "row-title")
        self.line = OneLine("", "small")
        words.addWidget(self.title)
        words.addWidget(self.line)
        row.addLayout(words, 1)
        self.button = button("Show", lambda checked=False: self.toggle(), "ghost", "Expand")
        self.button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignVCenter)

    def set(self, count, open_):
        self.open = open_
        self.line.setText(PROFILES_ROW[1].format(count=plural(count, "profile")))
        self.button.setText("Hide" if open_ else "Show")
        from ..components import icon
        self.button.setIcon(icon("Collapse" if open_ else "Expand", "secondary", 16))
        self.button.setAccessibleName(f"{'Hide' if open_ else 'Show'} settings and world profiles")
        self.setAccessibleName(f"{PROFILES_ROW[0]}, {self.line.text()}")

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            self.toggle()
            return
        super().mousePressEvent(event)


class ModsView(QWidget):
    """The Mods page."""

    def __init__(self, ctx, model=None):
        super().__init__()
        self.ctx = ctx
        self.tab = "browse"
        self.model = model or ModsModel(ctx)
        self.model.changed.connect(self.render)
        # A method, not a lambda: the model's connection to a lambda that holds this page kept the page (and its
        # window) alive after it was deleted.
        self.model.failed.connect(self.model_failed)
        self.pictures = mod_pictures.shared()
        self.screen = None   # an open list's ListScreen
        self.sheet = None    # a mod's details sheet (views/mod_sheet.py) while it is open
        self.profiles_open = False   # My lists: the settings and world profiles shown under their row
        widget, layout = page(roomy=True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.home = QWidget()
        home = QVBoxLayout(self.home)
        home.setContentsMargins(0, 0, 0, 0)
        home.setSpacing(22)
        self.heading, self.summary, actions = header(home, "Mods", SUBTITLE)
        self.enter_code = button("Enter a code", self.open_code, "secondary", "Link")
        self.enter_code.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # build26: Import takes a ZIP, a folder, INI files or a Steam Collection, from any tab (views/mods_import)
        self.import_any = button("Import", self.open_import_any, "secondary", "Download")
        self.import_any.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.import_any.setAccessibleName("Import a ZIP, a folder, INI files or a Steam Collection")
        actions.addWidget(self.import_any)
        actions.addWidget(self.enter_code)
        self.tabs = TabStrip()
        for key, words in TABS:
            self.tabs.add(key, words, lambda k=key: self.show_tab(k))
        home.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self.tabs.select("browse", animate=False)
        self.panels = {"browse": self.build_browse()}
        home.addWidget(self.panels["browse"])
        self.states, self.skeletons, self.lists, self.heads = {}, {}, {}, {}
        for scope in ("mine", "following"):
            self.panels[scope] = self.build_scope(scope)
            home.addWidget(self.panels[scope])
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
        self.signatures = {}
        # Mods part B hook: Mod Doctor (a Check on each list) and Build a pack (views/mods_builder.py)
        from .mods_builder import AiScreens
        self.ai = AiScreens(self, actions)
        # 22 Dec (board M01): Build a pack is Browse's main button beside the search, not a second one up top
        self.ai.build_button.hide()
        self.model.changed.connect(self.sync_browse_buttons)
        mods_here = getattr(ctx, "client_mods", None)
        if mods_here is not None and hasattr(mods_here, "changed"):
            mods_here.changed.connect(lambda: self.tab == "browse" and self.search.refresh_added())
        self.sync_browse_buttons()
        self.render()

    def build_browse(self):
        browse = QWidget()
        box = QVBoxLayout(browse)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(14)
        # 22 Dec: Browse lists mods at once (sort tabs, filters, pages loading as you scroll); see workshop_results
        self.search = WorkshopResults(self.in_a_list, add_words="Add to list", details_words="Details", browse=True,
                                      in_lists=self.lists_words, on_world=self.add_to_world,
                                      installed=self.installed_here, lists_loading=self.lists_loading)
        self.search.add.connect(self.add_mod)
        self.search.opened.connect(self.open_mod)
        self.import_button = button("Import a Steam Collection", self.import_collection, "secondary", "Download")
        self.build_button = button("Build a pack · Beta", lambda: self.ai.open_builder(), "primary", "Sparkle")
        for control in (self.import_button, self.build_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.search.add_beside(control)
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
        note = QHBoxLayout()
        note.setSpacing(8)
        glyph = label("", "small")
        from ..components import icon
        glyph.setPixmap(icon("Info", "secondary", 14).pixmap(14, 14))
        note.addWidget(glyph)
        note.addWidget(label(BROWSE_NOTE, "small", wrap=True), 1)
        box.addLayout(note)
        return browse

    def build_scope(self, scope):
        panel = QWidget()
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(2)
        title = label("", "section")
        words.addWidget(title)
        words.addWidget(label(LISTS_LINE if scope == "mine" else FOLLOW_LINE, "small", wrap=True))
        head.addLayout(words, 1)
        if scope == "mine":
            self.import_list = button("Import", self.open_import, "secondary", "Download")
            self.import_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            head.addWidget(self.import_list, 0, Qt.AlignmentFlag.AlignBottom)
            self.new_list = button("New list", self.start_list, "primary", "Plus")
            self.new_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            head.addWidget(self.new_list, 0, Qt.AlignmentFlag.AlignBottom)
        column.addLayout(head)
        self.heads[scope] = title
        skeleton = Skeleton(3, "Loading lists")
        skeleton.hide()
        column.addWidget(skeleton)
        state = EmptyState()
        state.hide()
        column.addWidget(state)
        holder = QVBoxLayout()
        holder.setSpacing(10)
        column.addLayout(holder)
        if scope == "mine":
            # Board M03: settings and world profiles sit behind one row under the mod lists
            self.profiles_row = ProfilesRow(self.toggle_profiles)
            self.profiles_row.hide()
            column.addWidget(self.profiles_row)
            self.profile_holder = QVBoxLayout()
            self.profile_holder.setSpacing(10)
            column.addLayout(self.profile_holder)
        self.states[scope], self.skeletons[scope], self.lists[scope] = state, skeleton, holder
        return panel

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
        if self.screen is not None and not self.close_list():
            self.tabs.select(self.tab)
            return
        if key == "browse" and self.tab != "browse":
            self.model.browse_opened()
        self.tab = key
        self.tabs.select(key)
        if key in ("mine", "following") and (self.model.lists.get(key) is None or key in self.model.errors):
            self.model.load(key)
        self.render()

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
        self.render()

    def back_one(self):
        """The mouse's back button: a mod's details sheet closes first, then an open list."""
        if self.sheet is not None:
            return self.sheet.close_sheet()
        return self.screen is not None and self.close_list()

    def set_tab_text(self, key, text, dot=False):
        """A tab's words, and (``dot``) the app's small red dot after them: a followed list changed."""
        tab = self.tabs.tabs[key]
        if tab.text() == text and bool(getattr(tab, "dot", None) and not tab.dot.isHidden()) == dot:
            return
        from PySide6.QtGui import QFont, QFontMetricsF
        bold = QFont(tab.font())
        bold.setWeight(QFont.Weight.DemiBold)   # the chosen tab is 600: room for it (as on Friends)
        tab.setText(text)
        if dot and getattr(tab, "dot", None) is None:
            from ..components import Dot
            row = QHBoxLayout(tab)
            row.setContentsMargins(0, 0, 10, 0)
            row.addStretch()
            tab.dot = Dot("accent", 7)
            row.addWidget(tab.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        if getattr(tab, "dot", None) is not None:
            set_shown(tab.dot, dot)
        room = 16 if dot else 0   # the dot sits in the tab's right padding, after the centred words
        tab.setMinimumWidth(round(QFontMetricsF(bold).horizontalAdvance(text)) + 2 * 14 + 2 + room)
        self.tabs.follow()

    def render(self):
        model = self.model
        self.enter_code.setEnabled(model.live)
        self.set_tab_text("mine", tab_text("My lists", model.count("mine")))
        following = tab_text("Following", model.count("following"))
        self.set_tab_text("following", following, dot=bool(model.changed_count()))
        self.tabs.tabs["following"].setAccessibleName(
            following + (f", {model.changed_count()} changed" if model.changed_count() else ""))
        set_shown(self.home, self.screen is None)
        if self.tab == "browse":
            model.read_members()          # your lists' mods, for the cards' "In <list>" (once per revision)
            self.search.refresh_added()   # "In My mods" on the cards follows the lists read meanwhile
        for key, panel in self.panels.items():
            set_shown(panel, key == self.tab)
        if self.tab in ("mine", "following"):
            self.render_scope(self.tab)

    def render_scope(self, scope):
        model = self.model
        page_ = model.lists.get(scope)
        count = len(page_.lists) if page_ is not None and model.live else 0
        self.heads[scope].setText((plural(count, "list") if scope == "mine" else
                                   f"Following {plural(count, 'list')}") if count else
                                  ("Your lists" if scope == "mine" else "Lists you follow"))
        if scope == "mine":
            set_shown(self.new_list, model.live)
            set_shown(self.import_list, model.live)
        state = self.state_for(scope)
        loading = state == "loading"
        set_shown(self.skeletons[scope], loading)
        set_shown(self.states[scope], state is not None and not loading)
        if state is not None and not loading:
            self.states[scope].set(*state)
        items = page_.lists if page_ is not None and model.live else ()
        if scope == "following" and model.live:
            items = items + model.gone_items()
        profiles = ()
        if scope == "mine":
            # Profiles go behind their row when there are mod lists too; alone, they show as they are
            lists_ = tuple(item for item in items if item.kind == "mods")
            profiles = tuple(item for item in items if item.kind != "mods")
            grouped = bool(lists_ and profiles)
            set_shown(self.profiles_row, grouped)
            if grouped:
                self.profiles_row.set(len(profiles), self.profiles_open)
                items = lists_ + (profiles if self.profiles_open else ())
            profiles = profiles if grouped and self.profiles_open else ()
        used = {item.id: tuple(model.worlds_using(item.id)) for item in items} if scope == "mine" else {}
        signature = (items, tuple(model.cache.whole(item.id) is not None for item in items if item.gone),
                     tuple(sorted(used.items())))
        if self.signatures.get(scope) == signature:
            return
        self.signatures[scope] = signature
        for old in self.cards[scope]:
            self.lists[scope].removeWidget(old)
            if scope == "mine":
                self.profile_holder.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.cards[scope] = [ListCard(item, self.actions_for(scope, item), self.more_for(scope, item),
                                      None if item.gone else self.open_list, used=used.get(item.id, ()))
                             for item in items]
        for widget in self.cards[scope]:
            widget.set_narrow(self.width() < NARROW)
            holder = self.profile_holder if scope == "mine" and widget.item in profiles else self.lists[scope]
            holder.addWidget(widget)

    def toggle_profiles(self):
        self.profiles_open = not self.profiles_open
        self.render()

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
            return ("Info", "Not on sharever.app yet", NOT_YET, ())
        page_ = model.lists.get(scope)
        code = model.error_codes.get(scope)
        retry = (("Try again", lambda: model.load(scope), "primary", "Refresh"),)
        if code is not None and page_ is None:
            if code == "network":
                return ("Alert", OFFLINE[0], OFFLINE[1], retry)
            if code == "unauthorized":
                return ("Lock", "Signed out", ERRORS["unauthorized"], ())
            return ("Alert", "sharever.app isn’t answering", model.errors.get(scope, ""), retry)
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
            return first + (("Share", lambda checked=False, i=item: self.share(i), "secondary", "share"),)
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
        copy = (("Save a copy", lambda checked=False, i=item: model.save_copy(
            i, then=lambda: self.toast("Copy saved", i.name)), "secondary", "Copy"),)
        return first + copy + world + (remove if no_longer_shared(item) else ())

    def more_for(self, scope, item):
        if scope == "mine":
            return (("Open", lambda i=item: self.open_list(i)), ("Rename", lambda i=item: self.rename(i)),
                    ("Duplicate", lambda i=item: self.model.save_copy(i, then=lambda: self.toast("Copy saved", i.name))),
                    ("Delete", lambda i=item: self.delete(i)))
        if item.gone:
            return ()
        return (("Open", lambda i=item: self.open_list(i)), ("Unfollow", lambda i=item: self.unfollow(i)))

    # A list's own screen ----------------------------------------------------------------------------------
    def open_list(self, item, name="", kind="mods", back_words=None):
        from .mods_list import ListScreen
        if self.screen is not None and not self.close_list():
            return
        back = back_words or ("Following" if item is not None and not item.mine else "My lists")
        self.screen = ListScreen(self, item, name=name, back_words=back, kind=kind)
        self.screen.closed.connect(self.list_closed)
        self.detail.addWidget(self.screen)
        self.render()

    def close_list(self):
        """Close the open list (asks first when it has unsaved changes); True when it closed."""
        return self.screen is None or self.screen.close_screen()

    def list_closed(self):
        screen, self.screen = self.screen, None
        if screen is not None:
            self.detail.removeWidget(screen)
            screen.hide()
            screen.deleteLater()
        self.model.reload(("mine", "following"))
        self.render()

    def start_list(self):
        if not self.model.live:
            return
        chosen = NewListDialog.ask(self.window(), "New list", "Create")
        if isinstance(chosen, str):
            chosen = (chosen, "mods")
        if chosen and chosen[0]:
            self.open_list(None, name=chosen[0], kind=chosen[1])

    # Actions ----------------------------------------------------------------------------------------------
    def in_a_list(self, mod_id):
        return False   # Browse adds to a list of your choice: the same mod can go into several

    def lists_loading(self):
        """True while your lists, or their mods, are being read: Browse's first cards wait for them."""
        return "mine" in self.model.loading or self.model.reading_members

    def lists_words(self, mod_id):
        """A Browse card's "In My mods" (or "In 2 of your lists"): from your lists as read on this screen
        (ModsModel.read_members reads them for Browse); "" when none is known to hold it."""
        holding = self.model.lists_with(mod_id)
        if not holding:
            return ""
        name = holding[0].name if len(holding[0].name) <= 28 else holding[0].name[:27].rstrip() + "…"
        return f"In {name}" if len(holding) == 1 else f"In {len(holding)} of your lists"

    def installed_here(self, mod_id):
        """Whether ARK's Mods folder on this PC has the mod (the folder as last read, never read here)."""
        inventory = getattr(getattr(self.ctx, "client_mods", None), "inventory", None)
        return any(entry[0] == mod_id for entry in inventory or ())

    def sync_browse_buttons(self):
        live = self.model.live
        self.build_button.setEnabled(live and self.ai.api is not None)
        self.import_button.setEnabled(live)

    def add_to_world(self, mod, needs=None):
        """Add to world; the mods it needs come along (``needs`` from the sheet, else its ``requires``)."""
        from .mods_browse import AddToWorld
        AddToWorld(self.window(), self.model, mod, self.toast, needs=needs).exec()

    def import_collection(self):
        from .mods_browse import ImportCollection
        ImportCollection(self.window(), self.search.workshop, self.add_mods).exec()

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
        detail = "It’s gone for good. Worlds that use it keep their mods."
        if item.followers:
            detail += f" Its {plural(item.followers, 'follower')} see “No longer shared”."
        if confirm(self.window(), f"Delete {item.name}?", detail, "Delete", destructive=True):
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

    def open_import_any(self):
        from .mods_import import open_import
        return open_import(self, provider=self.search.workshop)

    def open_import(self):
        """Import (board M03): a sharever.world file, Workshop IDs or links, or a Steam Collection becomes a new
        private list, which opens."""
        if not self.model.live:
            return
        from .mods_dialogs import ImportDialog
        ImportDialog(self.window(), self.model, self.toast,
                     opened=lambda full: (self.model.reload(("mine",)), self.open_list(full))).exec()

    def open_code(self):
        if self.model.live:
            CodeDialog(self.window(), self.model, self.toast,
                       use_in_world=lambda item: self.use_in_world(item)).exec()
