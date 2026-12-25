"""Search the Steam Workshop for ARK: Survival Evolved mods by name, without a key (20 Dec, the owner: "mods aren't
wired to Steam, so they're hard to find and add").

Steam has no keyless search API. Its public Workshop browse page carries its results as JSON in the page itself
(a script tag, id "valve-ssr-data"), so Connect reads that one page per search: the same request a person's
browser makes when they search the Workshop. To stay a person's search and not a crawler:

- a request is made only for what someone typed, after they stop typing, never in the background;
- at most one request every MIN_GAP_S, one page of 30 results, no cookies, no sign-in, no redirects followed,
  a plain browser User-Agent with nothing about the PC or the person in it;
- answers are kept for CACHE_S, so going back to a word asks Steam nothing;
- anything unexpected in the page (a new layout, an error page, too big, not ARK's items) is "not available",
  and the picker says so and offers pasting a Workshop link or ID instead.

Everything here is plain Python with no Qt: the picker calls ``Searcher.search`` off the UI thread. A Sharever
server endpoint can take the page's place later: only ``fetch`` changes.
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from functools import lru_cache

from . import matching

APP_ID = 346110                       # ARK: Survival Evolved
SEARCH_URL = "https://steamcommunity.com/workshop/browse/"
SEARCH_HOST = "steamcommunity.com"
IMAGE_HOSTS = ("images.steamusercontent.com", "steamuserimages-a.akamaihd.net")
PAGE_LIMIT = 3 * 1024**2              # the browse page is about 0.6 MB
IMAGE_LIMIT = 1024**2
TIMEOUT_S = 10
WHOLE_S = 20      # a whole download, however slowly the bytes trickle in (TIMEOUT_S is per read)
MIN_GAP_S = 2.0                       # between two requests to Steam
CACHE_S = 600
CACHE_SIZE = 40
MIN_LETTERS = 2
MAX_TEXT = 80
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
SSR = re.compile(r'<script[^>]*\bid="valve-ssr-data"[^>]*>(.*?)</script>', re.S)
ID = re.compile(r"[1-9][0-9]{4,19}")
TITLES_KEPT = 2000                    # Workshop titles remembered for this run (known_title)
_titles = {}
_titles_lock = threading.Lock()
_sizes = {}                          # Workshop id -> its download size, from any answer of this run (known_size)


def remember_titles(titles):
    """Workshop titles learnt from mods/lookup, a search or Steam's details: {id: title}. Kept for this run, so a
    row that only knows an id never says "Workshop item <id>" when Connect has read its name already."""
    with _titles_lock:
        for item_id, title in (titles or {}).items():
            item_id, title = str(item_id), clean_text(title or "", 120)
            if ID.fullmatch(item_id) and title:
                _titles.pop(item_id, None)
                _titles[item_id] = title
        while len(_titles) > TITLES_KEPT:
            _titles.pop(next(iter(_titles)))


def known_title(item_id):
    """The title remembered for Workshop id ``item_id``, or ""."""
    with _titles_lock:
        return _titles.get(str(item_id), "")


def known_size(item_id):
    """A mod's download size in bytes, once any search or lookup of this run had it, else None."""
    return _sizes.get(str(item_id))


def label_titles(mods):
    """The names a world's own list from sharever.app carries, for the ids nothing better is known of."""
    from .parity import mod_title
    remember_titles({number: mod_title(number, item.get("label")) for item in mods or () if isinstance(item, dict)
                     for number in (str(item.get("id") or ""),) if not known_title(number)})


def shown_title(item_id, folder_name=None):
    """A mod's Workshop name; ``folder_name`` (its mod.info: "AEPFCompat2") only while Connect knows no better."""
    return known_title(item_id) or folder_name


UNAVAILABLE = "Search isn’t available right now. Paste the mod’s Steam link instead."


class SearchUnavailable(Exception):
    """Steam couldn't be asked, or its answer wasn't one Connect can read."""


class NoPicture(SearchUnavailable):
    """Steam answered that there is no such picture (404 or 410): not a network error."""


@dataclass(frozen=True)
class Preview:
    """One of a mod's extra pictures (mods/lookup's "previews"): its checked address, and its size when sent."""
    url: str
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class WorkshopItem:
    id: str
    title: str
    author: str = ""
    subscribers: int | None = None
    size: int | None = None           # bytes
    updated: int | None = None        # Unix time
    preview_url: str = ""             # checked: https on a Steam image host, else ""
    # sharever.app's mods/search and mods/lookup (website 2ff6ec9): each optional, None/empty when not sent
    tags: tuple = ()                  # Steam Workshop tag names, exactly as Steam has them (at most 12)
    votes_up: int | None = None
    votes_down: int | None = None
    vote_score: float | None = None   # 0-1
    created: int | None = None        # Unix time
    lifetime_subscribers: int | None = None
    favorites: int | None = None
    lifetime_favorites: int | None = None
    views: int | None = None
    summary: str = ""                 # plain text, at most 600 letters
    description: str = ""             # the summary on search, the full text (up to 4000) on lookup
    # mods/lookup's "descriptionText" (website a72fa68): the description with its paragraphs, "• " list lines
    # and headings on their own line, no pictures; "" from a server before it (then ``description`` is shown)
    description_text: str = ""
    requires: tuple = ()              # Workshop ids this mod needs
    # mods/lookup's "previews" (website 064a8e1): the mod's other pictures, in Steam's order, the main one not
    # among them; () from mods/search and from a server before it (then Details shows no strip)
    previews: tuple = ()              # of Preview, at most MAX_PREVIEWS


@dataclass(frozen=True)
class SearchPage:
    text: str
    items: tuple
    total: int


# Browsing (22 Dec, the owner: Browse was empty until a search; show mods at once, like the Workshop page) -------
# sharever.app's mods/search with an empty text lists mods in the order a tab asks for, 12 a page, pages 1-100;
# with text Steam ranks by the words and the order is ignored. Tags narrow both: an item has ALL of them.
# The tabs, in the order shown; the first one a server has is the one Browse opens on (23 Dec, the owner: "Most
# popular: popular because of what?"). One table: (the "sort" value sent, the tab's words, its tooltip). Edit
# it here when sharever.app's keys change. "trend" is Steam's RankedByTrend over 7 days with a subscriber floor
# on the server; "subscribed" is all time.
SORT_TABLE = (
    ("subscribed", "Most subscribed", "Most subscribed: the mods the most people use, all time"),
    ("trend", "Trending this week", "Trending this week: mods many people subscribed to in the last 7 days"),
    ("updated", "Recently updated", "Recently updated: mods their makers changed most recently"),
    ("newest", "New", "New: the newest mods on the Workshop"),
)
SORTS = tuple((key, words) for key, words, _tip in SORT_TABLE)
SORT_TIPS = {key: tip for key, _words, tip in SORT_TABLE}
DEFAULT_SORT = SORT_TABLE[0][0]
RELEVANCE = "relevance"               # words typed: results come best match first, whatever the tab
MAX_TAGS = 5
FILTER_TAGS = 7                       # filters offered: the most common tags of the first pages browsed
GENERIC_SHARE = 0.85                  # a tag on more of the items than this says nothing ("Mod"): no filter
MAX_PAGE = 100
BROWSE_CACHE_S = 300
BROWSE_CACHE_SIZE = 200
BROWSE_LATER = "Browsing isn’t available right now. Type a mod’s name to search."


@dataclass(frozen=True)
class BrowsePage:
    """One page of browsed or searched mods. ``sort`` and ``tags`` are what the results really are: on a server
    without a sort or tags, they differ from what was asked, and the page shows that instead."""
    items: tuple
    has_next: bool
    page: int = 1
    sort: str = RELEVANCE
    tags: tuple = ()
    total: int | None = None   # how many mods the whole list has, when the server says (mods/search "total")


# Browse shows numbered pages (23 Dec, the owner: "only 60 mods? Make pages"; loading more on scroll jumped and
# left a ghost). One page of Browse is two of the server's: page p is the server's pages 2p-1 and 2p.
VIEW_PAGES = 2
VIEW_SIZE = 24                        # mods on one page of Browse (two server pages of 12)
MAX_VIEW = MAX_PAGE // VIEW_PAGES     # the server stops at page 100: Browse's page 50


@dataclass(frozen=True)
class BrowseView:
    """One numbered page of Browse: its mods in order, each once. ``failed`` says why its second half is missing
    (the first half shows; "" when it is whole)."""
    items: tuple
    has_next: bool
    view: int = 1
    sort: str = RELEVANCE
    tags: tuple = ()
    total: int | None = None
    failed: str = ""


def view_count(total):
    """How many pages of Browse ``total`` mods make (at least 1, at most MAX_VIEW), or None when unknown."""
    if total is None:
        return None
    return max(1, min(MAX_VIEW, -(-total // VIEW_SIZE)))


def browse_view(workshop, text, sort, tags=(), view=1, kept_only=False):
    """Page ``view`` of Browse from ``workshop``: its two server pages, the second only when the first says more
    follow. With ``kept_only`` nothing is asked: the view from pages already at hand, or None. Raises
    SearchUnavailable when the first half can't be read; a second half that can't is ``failed``."""
    view = max(1, min(MAX_VIEW, int(view)))
    first_page = VIEW_PAGES * (view - 1) + 1

    def get(page):
        return workshop.browse_cached(text, sort, tags, page) if kept_only else workshop.browse(text, sort, tags, page)

    first = get(first_page)
    if first is None:
        return None
    items, has_next, total, failed = list(first.items), first.has_next, first.total, ""
    if has_next:
        try:
            second = get(first_page + 1)
        except SearchUnavailable as error:
            second, failed = None, str(error) or BROWSE_LATER
        if second is None and not failed:
            return None
        if second is not None:
            held = {item.id for item in items}
            for item in second.items:   # a mod the first half had is never shown twice
                if item.id not in held:
                    held.add(item.id)
                    items.append(item)
            has_next = second.has_next
            total = second.total if second.total is not None else total
    return BrowseView(tuple(items), has_next and view < MAX_VIEW, view, first.sort, tuple(first.tags), total, failed)


PASTED = re.compile(r"\s*(?:https?://)?(?:www\.)?steamcommunity\.com/(?:sharedfiles|workshop)/filedetails/?\?"
                    r"(?:[^\s#]*&)?id=([0-9]{5,12})(?:&[^\s#]*)?\s*|\s*([0-9]{5,12})\s*")


def pasted_id(text):
    """The Workshop id when ``text`` is only a Workshop id or an item's Workshop link, else ""."""
    found = PASTED.fullmatch(str(text or "")[:400])
    return (found.group(1) or found.group(2)) if found else ""


def browse_tags(tags):
    """Tags as sent: trimmed, 1-40 letters, no repeats, at most MAX_TAGS."""
    kept = []
    for tag in tags or ():
        tag = clean_text(tag, 40)
        if tag and tag not in kept:
            kept.append(tag)
    return tuple(kept[:MAX_TAGS])


def common_tags(items, limit=FILTER_TAGS):
    """The filters for browsing: the tags that really appear on ``items`` (names exactly as Steam returns them),
    most common first, each on at least two items; a tag on nearly every item is left out."""
    counts = {}
    for item in items:
        for tag in set(getattr(item, "tags", ()) or ()):
            counts[tag] = counts.get(tag, 0) + 1
    total = len(items)
    kept = [tag for tag, count in counts.items()
            if count >= 2 and not (total >= 8 and count > GENERIC_SHARE * total)]
    kept.sort(key=lambda tag: (-counts[tag], tag.casefold()))
    return tuple(kept[:limit])


def rank_matches(text, items, tags=()):
    """A typed search's first page, best match first (23 Dec, the owner: "Auto Engrams" found "Auto Engrams!" in a
    list's Add search but not in Browse). A mod whose name IS the words typed comes first (most subscribed first
    among those); then, with filters on, the mods that carry all of them; the rest keep the order they came in.
    Nothing is ever left out."""
    # Case, accents, spaces, punctuation and "!" don't count: "Auto Engrams!" = "auto engrams"
    wanted, tags = matching.squeeze(text), tuple(tags or ())
    if not wanted:
        return tuple(items)

    def tier(item):
        if matching.squeeze(item.title) == wanted:
            return 0
        return 1 if tags and all(tag in item.tags for tag in tags) else 2

    order = sorted(range(len(items)), key=lambda index: (
        tier(items[index]), -(items[index].subscribers or 0) if tier(items[index]) == 0 else 0, index))
    return tuple(items[index] for index in order)


def clean_text(value, limit=MAX_TEXT):
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e]", " ", value)).strip()[:limit]


def search_text(text):
    """What is sent for ``text``: trimmed, one line, at most MAX_TEXT letters; "" when too short to search."""
    text = clean_text(text)
    return text if len(text) >= MIN_LETTERS else ""


def search_url(text, page=1):
    query = {"appid": APP_ID, "searchtext": text, "browsesort": "textsearch", "section": "readytouseitems",
             "actualsort": "textsearch", "p": max(1, int(page))}
    return f"{SEARCH_URL}?{urllib.parse.urlencode(query)}"


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        return int(value)
    return None


def image_url(value):
    """A preview picture's address when it is https on one of Steam's image hosts, else ""."""
    if not isinstance(value, str) or len(value) > 2000:
        return ""
    parts = urllib.parse.urlsplit(value)
    if parts.scheme != "https" or parts.hostname not in IMAGE_HOSTS or parts.username or parts.port:
        return ""
    return value


PREVIEWS_FIELD = "previews"   # the item field with the extra pictures: read here and nowhere else
MAX_PREVIEWS = 20
PREVIEW_URL_MAX = 500


def _side(value):
    """A picture's width or height when it is a whole number above 0, else None."""
    return value if type(value) is int and 0 < value <= 100_000 else None


def previews_from(raw):
    """A lookup item's extra pictures as Previews, read tolerantly: the first MAX_PREVIEWS entries of a list, each
    an object whose url is a string of at most PREVIEW_URL_MAX letters that passes image_url (https, one of
    Steam's image hosts). Anything else is dropped, and so is an address given twice."""
    values = raw.get(PREVIEWS_FIELD) if isinstance(raw, dict) else None
    if not isinstance(values, list):
        return ()
    kept = {}
    for entry in values[:MAX_PREVIEWS]:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not isinstance(url, str) or len(url) > PREVIEW_URL_MAX or not image_url(url) or url in kept:
            continue
        if any(ord(letter) <= 32 or ord(letter) == 127 for letter in url):
            continue
        kept[url] = Preview(url, _side(entry.get("width")), _side(entry.get("height")))
    return tuple(kept.values())


def parse_page(html, text=""):
    """The results in a Workshop browse page. Raises SearchUnavailable for anything else."""
    if not isinstance(html, str) or len(html) > PAGE_LIMIT:
        raise SearchUnavailable("not a page")
    found = SSR.search(html)
    if found is None:
        raise SearchUnavailable("no results data")
    try:
        doc = json.loads(found.group(1))
        queries = doc["renderContext"]["queryData"]
        queries = json.loads(queries) if isinstance(queries, str) else queries
        queries = queries["queries"]
    except (ValueError, KeyError, TypeError) as error:
        raise SearchUnavailable("unreadable results data") from error
    if not isinstance(queries, list):
        raise SearchUnavailable("unreadable results data")
    browse, names = None, {}
    for query in queries:
        if not isinstance(query, dict):
            continue
        key, state = query.get("queryKey"), query.get("state")
        data = state.get("data") if isinstance(state, dict) else None
        if not isinstance(key, list) or not key or not isinstance(data, dict):
            continue
        if key[0] == "workshop_browse" and browse is None:
            browse = data
        elif key[0] == "PlayerLinkDetails":
            public = data.get("public_data")
            if isinstance(public, dict) and isinstance(public.get("steamid"), str):
                names[public["steamid"]] = clean_text(public.get("persona_name"), 40)
    if browse is None or not isinstance(browse.get("results"), list):
        raise SearchUnavailable("no results in the page")
    for details in browse.get("creator_player_link_details") or ():
        public = details.get("public_data") if isinstance(details, dict) else None
        if isinstance(public, dict) and isinstance(public.get("steamid"), str):
            names.setdefault(public["steamid"], clean_text(public.get("persona_name"), 40))
    items, seen = [], set()
    for row in browse["results"][:100]:
        if not isinstance(row, dict) or row.get("banned") is True:
            continue
        number = str(row.get("publishedfileid") or "")
        if not ID.fullmatch(number) or number in seen or _number(row.get("consumer_appid")) != APP_ID:
            continue
        title = clean_text(row.get("title"))
        if not title:
            continue
        seen.add(number)
        creator = row.get("creator") if isinstance(row.get("creator"), str) else ""
        items.append(WorkshopItem(number, title, names.get(creator, ""), _number(row.get("subscriptions")),
                                  _number(row.get("file_size")), _number(row.get("time_updated")),
                                  image_url(row.get("preview_url"))))
    total = _number(browse.get("total_count"))
    return SearchPage(text, tuple(items), total if total is not None else len(items))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@lru_cache(maxsize=1)
def _trust():
    """The certificates Windows trusts, read once: every single picture read them all again (25 Dec)."""
    context = ssl.create_default_context()
    context.set_alpn_protocols(["http/1.1"])
    return context


def _opener():
    # No cookie handler, no proxy auth, no redirects: one plain GET.
    return urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=_trust())).open


def _get(url, host_ok, limit, opener=None):
    if not host_ok(urllib.parse.urlsplit(url).hostname):
        raise SearchUnavailable("wrong host")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "en"})
    deadline = time.monotonic() + WHOLE_S
    try:
        with (opener or _opener())(request, timeout=TIMEOUT_S) as reply:
            data = b""
            while len(data) <= limit:
                wanted = min(64 * 1024, limit + 1 - len(data))
                chunk = reply.read(wanted)
                data += chunk
                if len(chunk) < wanted:   # read(n) returns less only at the end
                    break
                if time.monotonic() > deadline:
                    raise SearchUnavailable("too slow")
    except urllib.error.HTTPError as error:
        if error.code in (404, 410):
            raise NoPicture("not there") from None
        raise SearchUnavailable("Steam couldn't be reached") from error
    except (OSError, urllib.error.URLError, ValueError, http.client.HTTPException) as error:
        raise SearchUnavailable("Steam couldn't be reached") from error
    if len(data) > limit:
        raise SearchUnavailable("too big")
    return data


def fetch(url, opener=None):
    return _get(url, lambda host: host == SEARCH_HOST, PAGE_LIMIT, opener).decode("utf-8", "replace")


def fetch_image(url, opener=None, strict=False, box=(160, 160)):
    """A result's preview picture, small (Steam scales it to fit ``box``): bytes, or None. ``strict``: a failure
    raises instead (NoPicture when Steam says there is none, SearchUnavailable when it couldn't be reached)."""
    url = image_url(url)
    if not url:
        return None
    width, height = (max(16, min(1920, int(side))) for side in box)
    sized = url + ("&" if "?" in url else "?") + f"imw={width}&imh={height}&ima=fit&impolicy=Letterbox"
    try:
        return _get(sized, lambda host: host in IMAGE_HOSTS, IMAGE_LIMIT, opener)
    except SearchUnavailable:
        if strict:
            raise
        return None


class Searcher:
    """Searches with a short memory and a gentle pace. Safe to call from any thread."""

    def __init__(self, fetch_page=None, clock=time.monotonic, sleep=time.sleep):
        self.fetch_page = fetch_page or fetch
        self.clock, self.sleep = clock, sleep
        self.cache = {}            # text (casefolded) -> (time, SearchPage)
        self.last = None           # when Steam was last asked
        self.line = []             # the searches waiting for their turn, the newest last
        self.lock = threading.Lock()

    def cached(self, text):
        text = search_text(text)
        with self.lock:
            hit = self.cache.get(text.casefold())
            if hit and self.clock() - hit[0] < CACHE_S:
                return hit[1]
        return None

    def take_turn(self):
        """Wait until Steam may be asked again (MIN_GAP_S after the last time). Of several searches waiting, the
        newest goes first: a new search never waits for the ones typed before it."""
        me = object()
        with self.lock:
            self.line.append(me)
        rested = None   # the last request this one has already waited the whole gap for
        while True:
            with self.lock:
                last = self.last
                wait = 0.0 if last is None or last == rested else MIN_GAP_S - (self.clock() - last)
                first = self.line[-1] is me
                if first and wait <= 0:
                    self.line.remove(me)
                    self.last = self.clock()
                    return
            if wait > 0:
                self.sleep(wait)
                rested = last
            else:
                self.sleep(0.05)   # a newer one is just going

    def search(self, text):
        """The first page of results for ``text``. Raises SearchUnavailable."""
        text = search_text(text)
        if not text:
            return SearchPage("", (), 0)
        hit = self.cached(text)
        if hit is not None:
            return hit
        self.take_turn()
        page = parse_page(self.fetch_page(search_url(text)), text)
        with self.lock:
            self.cache[text.casefold()] = (self.clock(), page)
            while len(self.cache) > CACHE_SIZE:
                self.cache.pop(min(self.cache, key=lambda key: self.cache[key][0]))
        return page


def shown_count(number):
    """1.2M, 35K, 950: subscriber counts as a card shows them."""
    if number is None:
        return ""
    for size, mark in ((1_000_000, "M"), (1_000, "K")):
        if number >= size:
            value = number / size
            return f"{value:.1f}".rstrip("0").rstrip(".") + mark if value < 100 else f"{round(value)}{mark}"
    return str(number)


def shown_size(number):
    if not number:
        return ""
    for size, mark in ((1024**3, "GB"), (1024**2, "MB"), (1024, "KB")):
        if number >= size:
            value = number / size
            return f"{value:.1f}".rstrip("0").rstrip(".") + f" {mark}" if value < 10 else f"{round(value)} {mark}"
    return f"{number} B"


def shown_rating(item):
    """"94% liked" from Steam's votes on ``item``; Steam's own score when only it came; "" with too few to say."""
    up, down = getattr(item, "votes_up", None), getattr(item, "votes_down", None)
    if isinstance(up, int) and isinstance(down, int):
        return f"{round(100 * up / (up + down))}% liked" if up + down >= 5 else ""
    score = getattr(item, "vote_score", None)
    return f"Rated {round(100 * score)}%" if isinstance(score, float) else ""


class WorkshopProvider:
    """What the UI asks the Workshop through, so a later Mods page or a Sharever server search can take the
    keyless page's place without the UI changing. Both methods run off the UI thread."""

    def search(self, text):          # -> SearchPage; raises SearchUnavailable
        raise NotImplementedError

    def lookup(self, ids):           # -> {id: title} for Workshop ids; {} when Steam can't be asked
        raise NotImplementedError

    def previews(self, ids):         # -> {id: preview picture address}; {} when there is no keyed route
        return {}

    def items(self, ids):
        """{id: WorkshopItem} for Workshop ids Steam confirms as ARK's (names only without sharever.app)."""
        return {key: WorkshopItem(key, title) for key, title in self.lookup(ids).items() if title}

    # Browsing: only sharever.app's search lists mods without words; the keyless page answers words only.
    def sorts(self):
        """The tabs' sorts this provider really browses by, best first; () when it can only search by name."""
        return ()

    def tags_ok(self):
        return False

    def browse_cached(self, text, sort, tags=(), page=1):
        """A page already at hand (no request), or None."""
        return None

    def browse(self, text, sort, tags=(), page=1):
        """One BrowsePage. Without browsing: the words' search as one page, best match first. Raises
        SearchUnavailable."""
        text = search_text(text)
        if not text:
            raise SearchUnavailable(BROWSE_LATER)
        if page > 1:
            return BrowsePage((), False, page)
        return BrowsePage(self.search(text).items, False, 1)


class SteamWorkshop(WorkshopProvider):
    """Today's provider: the Workshop's public browse page for searching, Steam's public details endpoint
    (no key) for names by id."""

    def __init__(self, searcher=None, details=None):
        self.searcher = searcher or Searcher()
        self.details = details

    def search(self, text):
        from dataclasses import replace
        page = self.searcher.search(text)
        return replace(page, items=rank_matches(text, page.items))

    def browse_cached(self, text, sort, tags=(), page=1):
        hit = self.searcher.cached(text) if search_text(text) and page == 1 and not tags else None
        return BrowsePage(hit.items, False, 1) if hit is not None else None

    def lookup(self, ids):
        if self.details is not None:
            found = self.details(ids)
        else:
            from .client_mods import fetch_details
            found = {key: info.title for key, info in fetch_details(ids).items()}
        remember_titles(found)
        return found


GAME_ID = "ark_se"
RATE_LIMITED = "Lots of searches just now. Try again in a few minutes, or paste a Workshop link or ID."


def _unix(text):
    from datetime import datetime
    try:
        return int(datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError, OSError, OverflowError):   # a date out of range: that date isn't shown
        return None


def server_item(raw):
    """A mods/search or mods/lookup item as a WorkshopItem, or None (not found, another game's, banned)."""
    if not isinstance(raw, dict) or not raw.get("found") or not raw.get("appMatches") or raw.get("banned"):
        return None
    item_id, title = raw.get("id"), clean_text(raw.get("title") or "", 120)
    if not isinstance(item_id, str) or not ID.fullmatch(item_id) or not title:
        return None
    size = raw.get("sizeBytes")
    size = int(size) if isinstance(size, (int, float)) and size > 0 else None
    if size and len(_sizes) < 5 * TITLES_KEPT:
        _sizes[item_id] = size
    return WorkshopItem(item_id, title, size=size,
                        updated=_unix(raw.get("updatedAt")), preview_url=image_url(raw.get("previewUrl")),
                        **_extra_facts(raw))


def _count(value):
    """A count from the server: a whole number >= 0, else None (a wrong type counts as not sent)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return value if isinstance(value, int) and 0 <= value < 10**12 else None


def _plain(value, limit):
    """Plain text kept line by line (descriptions have paragraphs), control letters out, at most ``limit``."""
    if not isinstance(value, str):
        return ""
    value = re.sub(r"[\x00-\x09\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e]", " ", value[:limit * 2])
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", value)).strip()[:limit]


def _extra_facts(raw):
    """The fields website 2ff6ec9 adds to every item, read tolerantly: each one optional, a wrong type is None.
    An item is never left out for any of them (the installed build20 ignores them all)."""
    tags = raw.get("tags")
    kept = []
    for tag in tags[:30] if isinstance(tags, list) else ():
        tag = clean_text(tag, 40)
        if tag and tag not in kept:
            kept.append(tag)
    requires = raw.get("requires")
    requires = tuple(dict.fromkeys(i for i in requires[:50] if isinstance(i, str) and ID.fullmatch(i))) \
        if isinstance(requires, list) else ()
    score = raw.get("voteScore")
    score = float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) \
        and 0 <= score <= 1 else None
    author = raw.get("author")
    facts = {"tags": tuple(kept[:12]), "votes_up": _count(raw.get("votesUp")),
             "votes_down": _count(raw.get("votesDown")), "vote_score": score,
             "created": _unix(raw.get("createdAt")) if isinstance(raw.get("createdAt"), str) else None,
             "lifetime_subscribers": _count(raw.get("lifetimeSubscriptions")),
             "favorites": _count(raw.get("favorites")), "lifetime_favorites": _count(raw.get("lifetimeFavorites")),
             "views": _count(raw.get("views")), "summary": _plain(raw.get("summary"), 600),
             "description": _plain(raw.get("description"), 4000),
             "description_text": _plain(raw.get("descriptionText"), 4000), "requires": requires,
             "author": clean_text(author, 60) if isinstance(author, str) else "",
             "subscribers": _count(raw.get("subscriptions")), "previews": previews_from(raw)}
    return facts


def _steam_collection(number):
    from .client_mods import fetch_collection
    return fetch_collection(number)


SERVER_COLLECTION = 50   # sharever.app's mods/lookup names at most this many mods of a collection


class ServerWorkshop(WorkshopProvider):
    """sharever.app's mods/search and mods/lookup (21 Dec): the Steam Web API through the server's key, which never
    reaches this PC. On a network error or "steam_unavailable" the keyless page answers instead; a rate limit is
    its own calm line; a 404 (the route went away) hands the search back to the page for good."""

    def __init__(self, route, fallback=None, whole_collection=None):
        self.route = route              # route(path, body) -> dict, raises SocialError
        self.whole_collection = whole_collection or _steam_collection
        self.fallback = fallback or SteamWorkshop()
        self.gone = False
        self.cache = {}
        self.lock = threading.Lock()
        # What this run's server lacks, learnt from its 400s (a server before the 22 Dec Publish): "trend" and
        # "subscribed" (Most popular hides; Most subscribed asks "popular", the old server's most subscribed),
        # and tags (the filters hide). Kept for the app's run, like server_features' probes.
        self.old_sorts = False
        self.no_tags = False
        self.pages = {}             # (text, sort, tags, page) -> (time, BrowsePage)

    def _ask(self, path, body):
        from .social import SocialError
        try:
            doc = self.route(path, body)
            if path == "mods/lookup":
                self._note_lookup(doc)
            return doc
        except SocialError as error:
            if error.status == 404 and path == "mods/search":
                self.gone = True
            if error.code == "rate_limited":
                raise SearchUnavailable(RATE_LIMITED) from None
            return None   # network, steam_unavailable, a server error: the keyless way answers

    @staticmethod
    def _note_lookup(doc):
        """Once per run, on the first mods/lookup reply with a mod Steam knows: whether the items carry
        descriptionText (website a72fa68). The word only, never a value."""
        items = doc.get("items") if isinstance(doc, dict) else None
        items = [item for item in items if isinstance(item, dict) and item.get("found")] \
            if isinstance(items, list) else []
        if items:
            from .social import note_once
            present = any("descriptionText" in item for item in items)
            note_once("mods/lookup descriptionText",
                      f"mods/lookup fields: descriptionText {'present' if present else 'absent'}")

    def search(self, text):
        """A list's Add search and New world's picker: the very page Browse shows for the same words (``browse``,
        no filters, page 1), so the same words find the same best match in both (23 Dec)."""
        text = search_text(text)
        if not text:
            return SearchPage("", (), 0)
        if self.gone:
            return self.fallback.search(text)
        with self.lock:
            hit = self.cache.get(text.casefold())
            if hit and time.monotonic() - hit[0] < CACHE_S:
                return hit[1]
        try:
            found = self.browse(text, RELEVANCE, (), 1)
        except SearchUnavailable as error:
            if str(error) != BROWSE_LATER:
                raise                           # a rate limit, or the keyless way's own answer
            return self.fallback.search(text)   # an answer nobody could read: the keyless way answers
        page = SearchPage(text, found.items, len(found.items) + (1 if found.has_next else 0))
        with self.lock:
            self.cache[text.casefold()] = (time.monotonic(), page)
            while len(self.cache) > CACHE_SIZE:
                self.cache.pop(min(self.cache, key=lambda key: self.cache[key][0]))
        return page

    # Browsing --------------------------------------------------------------------------------------------------
    clock = staticmethod(time.monotonic)

    def sorts(self):
        if self.gone:
            return self.fallback.sorts()
        return tuple(key for key, _ in SORTS if not (key == "trend" and self.old_sorts))

    def tags_ok(self):
        return not self.gone and not self.no_tags

    def _browse_key(self, text, sort, tags, page):
        return text.casefold(), RELEVANCE if text else sort, tuple(sorted(tag.casefold() for tag in tags)), page

    def _wanted(self, text, sort, tags, page):
        """What is really asked for: the words, a sort this server has, tags only where it takes them."""
        text = search_text(text)
        sorts = self.sorts() or (DEFAULT_SORT,)
        sort = sort if sort in sorts else sorts[0]
        return text, sort, browse_tags(tags) if self.tags_ok() else (), max(1, min(MAX_PAGE, int(page)))

    def browse_cached(self, text, sort, tags=(), page=1):
        if self.gone:
            return self.fallback.browse_cached(text, sort, (), page)
        key = self._browse_key(*self._wanted(text, sort, tags, page))
        with self.lock:
            hit = self.pages.get(key)
            if hit and self.clock() - hit[0] < BROWSE_CACHE_S:
                return hit[1]
        return None

    def browse(self, text, sort, tags=(), page=1):
        """One page of mods: the tab's order with no words, best match with words. Without words ``tags`` must
        all be on each item (the server filters). With words every category is searched and ``tags`` only lift
        their mods up the first page (rank_matches): a filter never hides the mod whose name was typed.
        On a server without "trend"/"subscribed" or tags (a 400), it asks again the way that server can and
        the page says what it really is (BrowsePage.sort and .tags). Raises SearchUnavailable."""
        if self.gone:
            return self.fallback.browse(text, sort, (), page)
        text, sort, tags, page = self._wanted(text, sort, tags, page)
        hit = self.browse_cached(text, sort, tags, page)
        if hit is not None:
            return hit
        if text and tags:   # the words' own page (one request, kept), its tagged mods lifted
            plain = self.browse(text, sort, (), page)
            found = BrowsePage(rank_matches(text, plain.items, tags) if page == 1 else plain.items,
                               plain.has_next, page, RELEVANCE, tags if self.tags_ok() else (), plain.total)
            with self.lock:
                self.pages[self._browse_key(text, sort, found.tags, page)] = (self.clock(), found)
            return found
        from .social import SocialError
        while True:
            body = {"gameId": GAME_ID, "text": text[:100],
                    "sort": "popular" if text or (sort == "subscribed" and self.old_sorts) else sort, "page": page}
            if tags:
                body["tags"] = list(tags)
            try:
                doc = self.route("mods/search", body)
                break
            except SocialError as error:
                if error.status == 400 and error.code == "invalid_request":
                    if body["sort"] in ("trend", "subscribed"):
                        # A server before the 22 Dec Publish (website 38f8a06). The new sorts and tags came in
                        # that one commit, so it has no tags either: the filters hide before one fails.
                        self.old_sorts = self.no_tags = True
                        sort = "subscribed"           # its "popular" is most subscribed: never called popular
                        tags = ()
                        continue
                    if tags:
                        self.no_tags = True
                        tags = ()
                        continue
                if error.status == 404:
                    self.gone = True
                    return self.fallback.browse(text, sort, (), page)
                if error.code == "rate_limited":
                    raise SearchUnavailable(RATE_LIMITED) from None
                if text and not tags and page == 1:
                    return self.fallback.browse(text, sort, (), page)   # the keyless page knows words too
                raise SearchUnavailable(BROWSE_LATER) from None
        if not isinstance(doc, dict) or not isinstance(doc.get("items", []), list):
            raise SearchUnavailable(BROWSE_LATER)
        items = tuple(item for item in map(server_item, doc.get("items") or ()) if item is not None)
        remember_titles({item.id: item.title for item in items})
        if text and page == 1:
            items = rank_matches(text, items)
        found = BrowsePage(items, doc.get("hasNext") is True and page < MAX_PAGE, page,
                           RELEVANCE if text else sort, tags, _count(doc.get("total")))
        with self.lock:
            self.pages[self._browse_key(text, sort, tags, page)] = (self.clock(), found)
            while len(self.pages) > BROWSE_CACHE_SIZE:
                self.pages.pop(min(self.pages, key=lambda key: self.pages[key][0]))
        return found

    def lookup(self, ids):
        ids = [i for i in dict.fromkeys(str(i) for i in ids) if ID.fullmatch(i)][:50]
        if not ids:
            return {}
        try:
            doc = self._ask("mods/lookup", {"gameId": GAME_ID, "ids": ids})
        except SearchUnavailable:
            doc = None
        if doc is None:
            return self.fallback.lookup(ids)
        found = {item.id: item.title for item in map(server_item, doc.get("items") or ()) if item is not None}
        remember_titles(found)
        return found

    def previews(self, ids):
        """{id: preview picture address} for Workshop ids (mods/lookup); {} when sharever.app can't answer: the
        keyless page has no by-id pictures, so nothing else is asked."""
        ids = [i for i in dict.fromkeys(str(i) for i in ids) if ID.fullmatch(i)][:50]
        if not ids:
            return {}
        try:
            doc = self._ask("mods/lookup", {"gameId": GAME_ID, "ids": ids})
        except SearchUnavailable:
            doc = None
        items = doc.get("items") if isinstance(doc, dict) else None
        found = [item for item in map(server_item, items if isinstance(items, list) else ()) if item is not None]
        remember_titles({item.id: item.title for item in found})   # the same answer names them: no "Workshop item"
        return {item.id: item.preview_url for item in found if item.preview_url}

    def items(self, ids):
        """{id: WorkshopItem} with every fact mods/lookup gives (its full description among them), for the ids
        Steam confirms as ARK's and not banned; {} when sharever.app can't answer."""
        ids = [i for i in dict.fromkeys(str(i) for i in ids) if ID.fullmatch(i)][:50]
        if not ids or self.gone:
            return super().items(ids) if ids else {}
        doc = self._ask("mods/lookup", {"gameId": GAME_ID, "ids": ids})
        found = doc.get("items") if isinstance(doc, dict) else None
        if not isinstance(found, list):
            return {}
        return {item.id: item for item in map(server_item, found) if item is not None and item.id in ids}

    def collection(self, collection_id):
        """The mod ids in a public Workshop collection, in its order, or None. sharever.app reads at most 50 of
        them, so for a collection that long Steam itself is asked for all."""
        if not ID.fullmatch(str(collection_id)):
            return None
        try:
            doc = self._ask("mods/lookup", {"gameId": GAME_ID, "collectionId": str(collection_id)})
        except SearchUnavailable:
            return None
        found = doc.get("collection") if isinstance(doc, dict) else None
        if not isinstance(found, list):
            return None
        found = [i for i in found if isinstance(i, str) and ID.fullmatch(i)]
        if len(found) < SERVER_COLLECTION:
            return found
        whole = self.whole_collection(str(collection_id)) or []
        return whole if len(whole) > len(found) else found


_shared = None
_server = None


def provider():
    """The app's one provider: its cache and pace are shared by every picker. sharever.app's search once its mods
    probe said yes (use_server), the keyless page before that."""
    global _shared
    if _shared is None:
        _shared = SteamWorkshop()
    return _server or _shared


def use_server(route):
    """Search through sharever.app from now on (route: SocialClient.route), the keyless page as its fallback."""
    global _server
    if _server is None:
        _server = ServerWorkshop(route, provider())
