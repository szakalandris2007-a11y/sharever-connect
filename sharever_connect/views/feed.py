"""The Games and News feed: a small JSON document from sharever.app, checked strictly, shown as plain text.

Where the feed comes from, best first:
1. a fresh copy from FEED_URL (fetched in the background, 5 s timeout, at most every 6 hours and
   when the Games or News page opens),
2. the last good copy cached in Connect's state folder,
3. the copy bundled with Connect (assets/feed.json).

Nothing from the feed is ever rendered as HTML. Links are allowed only to Sharever's own pages.
"""

import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

from ..local import news_ids

FEED_URL = "https://sharever.app/connect-feed-v2.json"        # schema 2: what's new in sections
FALLBACK_URL = "https://sharever.app/connect-feed.json"     # schema 1, for Connect 0.3.6 and older
BUNDLED = Path(__file__).resolve().parent.parent / "assets" / "feed.json"
CACHE_NAME = "connect-feed.json"
SCHEMA_VERSION = 1
SCHEMA_VERSIONS = (1, 2)       # 2: news items may carry "version" and "sections"
# What changed, in this order: (key in the feed, heading shown)
SECTIONS = (("new", "New"), ("improved", "Better"), ("fixed", "Fixed"))
SECTION_POINTS = 8
POINT_MAX = 120
MAX_BYTES = 256 * 1024
TIMEOUT_MS = 5000
REFRESH_SECONDS = 6 * 3600
OPEN_GAP_SECONDS = 60          # a page opening again right away doesn't fetch again
FETCH_ENV = "SHAREVER_FEED_FETCH"  # "0" turns network fetches off (the test suite does)

GAME_STATUSES = ("supported", "in-development", "planned")
NEWS_TAGS = ("release", "update", "community")
ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
MARKUP = re.compile(r"<\s*[a-zA-Z/!?]|&[a-zA-Z#][a-zA-Z0-9]*;")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# Only these links may be opened from the feed: https, no login part, no port.
LINK_RULES = (
    (("sharever.app", "www.sharever.app"), ""),
    (("patreon.com", "www.patreon.com"), "/cw/sharever"),
    (("buymeacoffee.com", "www.buymeacoffee.com"), "/sharever"),
)


class FeedError(ValueError):
    pass


@dataclass(frozen=True)
class Game:
    id: str
    name: str
    status: str
    blurb: str = ""
    features: tuple = ()


@dataclass(frozen=True)
class NewsItem:
    id: str
    date: date
    title: str
    body: str
    tag: str
    url: str = ""
    version: str = ""
    sections: tuple = ()          # ((heading, (point, ...)), ...) in SECTIONS order, empty ones left out


@dataclass(frozen=True)
class Feed:
    games: tuple = ()
    news: tuple = ()              # newest first

    @property
    def news_ids(self):
        return tuple(item.id for item in self.news)


EMPTY = Feed()


def allowed_link(url):
    """True for an https link to sharever.app, patreon.com/cw/sharever or buymeacoffee.com/sharever."""
    if not isinstance(url, str) or len(url) > 300 or CONTROL.search(url) or " " in url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or port is not None:
        return False
    host = (parts.hostname or "").lower()
    path = parts.path or "/"
    for hosts, prefix in LINK_RULES:
        if host in hosts:
            return not prefix or path == prefix or path.startswith(prefix + "/")
    return False


def _text(value, limit, *, empty=False):
    if not isinstance(value, str):
        raise FeedError("text expected")
    value = value.strip()
    if (not value and not empty) or len(value) > limit:
        raise FeedError("text length")
    if MARKUP.search(value) or CONTROL.search(value):
        raise FeedError("plain text only")
    return value


def _id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise FeedError("bad id")
    return value


def _list(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise FeedError("list expected")
    return value


def _object(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) or set(value) - set(required) - set(optional):
        raise FeedError("unexpected fields")
    return value


def parse_sections(value):
    """((heading, (point, ...)), ...) from {"new": [...], "improved": [...], "fixed": [...]}.
    Plain text points of up to POINT_MAX characters; raises FeedError on anything else."""
    if value is None:
        return ()
    _object(value, (), [key for key, _ in SECTIONS])
    out = []
    for key, heading in SECTIONS:
        points = tuple(_text(point, POINT_MAX) for point in _list(value.get(key, []), SECTION_POINTS))
        if points:
            out.append((heading, points))
    return tuple(out)


def validate(document):
    """A Feed from a parsed schema-1 document. Raises FeedError on anything unexpected."""
    doc = _object(document, ("schemaVersion", "games", "news"))
    if type(doc["schemaVersion"]) is not int or doc["schemaVersion"] not in SCHEMA_VERSIONS:
        raise FeedError("schema version")
    games, seen = [], set()
    for raw in _list(doc["games"], 24):
        item = _object(raw, ("id", "name", "status", "blurb"), ("features",))
        if item["status"] not in GAME_STATUSES:
            raise FeedError("game status")
        features = tuple(_text(feature, 40) for feature in _list(item.get("features", []), 8))
        game = Game(_id(item["id"]), _text(item["name"], 60), item["status"], _text(item["blurb"], 300, empty=True),
                    features)
        if game.id in seen:
            raise FeedError("duplicate id")
        seen.add(game.id)
        games.append(game)
    news, seen = [], set()
    for raw in _list(doc["news"], 50):
        later = ("version", "sections") if doc["schemaVersion"] >= 2 else ()
        item = _object(raw, ("id", "date", "title", "body", "tag"), ("url", *later))
        if item["tag"] not in NEWS_TAGS:
            raise FeedError("news tag")
        if not isinstance(item["date"], str) or not DAY.fullmatch(item["date"]):
            raise FeedError("news date")
        try:
            day = date.fromisoformat(item["date"])
        except ValueError as error:
            raise FeedError("news date") from error
        url = item.get("url", "")
        if url and not allowed_link(url):
            raise FeedError("link not allowed")
        sections = parse_sections(item.get("sections"))
        version = _text(item["version"], 20) if "version" in item else ""
        entry = NewsItem(_id(item["id"]), day, _text(item["title"], 120),
                         _text(item["body"], 2000, empty=bool(sections)), item["tag"], url, version, sections)
        if entry.id in seen:
            raise FeedError("duplicate id")
        seen.add(entry.id)
        news.append(entry)
    news.sort(key=lambda entry: entry.date, reverse=True)
    return Feed(tuple(games), tuple(news))


def parse(data):
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_BYTES:
        raise FeedError("too large")
    try:
        document = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise FeedError("not JSON") from error
    return validate(document)


def read_feed(path):
    """The Feed in ``path``, or None when it is missing or fails validation."""
    try:
        with Path(path).open("rb") as source:
            return parse(source.read(MAX_BYTES + 1))
    except (OSError, FeedError):
        return None


def write_atomic(path, data):
    path = Path(path)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
            temp = Path(pending.name)
            pending.write(data)
            pending.flush()
            os.fsync(pending.fileno())
        temp.replace(path)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def fetching_allowed():
    return os.environ.get(FETCH_ENV, "1") != "0"


@dataclass
class NewsMemory:
    """Which News ids were seen (the unread dot) and which were ever loaded (one "What's new" each).

    Kept in the preferences (news_seen, news_known) through UiState, so it survives restarts and
    shares one file with every other setting. Without a UiState it lasts for this session.
    """

    ui: Any = None                # views.ui_state.UiState, or None
    seen: set = field(default_factory=set)
    known: set = field(default_factory=set)
    started: bool = False         # False until a feed was first remembered: that first one is a baseline

    @classmethod
    def load(cls, ui=None):
        memory = cls(ui)
        if ui is None:
            return memory
        memory.seen = set(ui.news_seen or ())
        if ui.news_known is not None:
            memory.known = set(ui.news_known)
            memory.started = True
        return memory

    def save(self):
        if self.ui is None:
            return
        try:
            self.ui.set(news_seen=news_ids(self.seen),
                        news_known=news_ids(self.known) if self.started else None)
        except ValueError:
            pass  # an id the preferences refuse: it still counts for this session

    def mark_seen(self, ids):
        new = set(ids) - self.seen
        if new:
            self.seen |= new
            self.save()
        return bool(new)

    def remember(self, ids):
        """Record loaded ids; returns the ones new since last time (none on the very first look)."""
        ids = set(ids)
        new = ids - self.known if self.started else set()
        if ids - self.known or not self.started:
            self.known |= ids
            self.started = True
            self.save()
        return new


class FeedModel(QObject):
    """Holds the current Feed and refreshes it in the background without ever blocking the UI."""

    changed = Signal()

    def __init__(self, folder=None, parent=None, *, fetch=None, bundled=BUNDLED, ui=None):
        super().__init__(parent)
        self.folder = Path(folder) if folder else None
        self.cache = self.folder / CACHE_NAME if self.folder else None
        self.memory = NewsMemory.load(ui)
        self.fetch_enabled = fetching_allowed() if fetch is None else fetch
        self.reply = None
        self.manager = None
        self.last_attempt = 0.0
        self.source = "bundled"
        self.feed = read_feed(bundled) or EMPTY
        cached = read_feed(self.cache) if self.cache else None
        if cached is not None:
            self.feed, self.source = cached, "cache"
        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_SECONDS * 1000)
        self.timer.timeout.connect(self.refresh)
        if self.fetch_enabled:
            self.timer.start()
            QTimer.singleShot(3000, self, self.refresh)

    # State -----------------------------------------------------------------------------------
    @property
    def unread(self):
        return [item for item in self.feed.news if item.id not in self.memory.seen]

    def mark_seen(self):
        if self.memory.mark_seen(self.feed.news_ids):
            self.changed.emit()

    def cache_age(self):
        try:
            return time.time() - self.cache.stat().st_mtime if self.cache else None
        except OSError:
            return None

    # Fetching --------------------------------------------------------------------------------
    def refresh(self, opened=False):
        """Fetch a fresh copy when it's due: every 6 hours, or when a page opens (not twice a minute)."""
        if not self.fetch_enabled or self.reply is not None:
            return False
        now = time.monotonic()
        if opened:
            if self.last_attempt and now - self.last_attempt < OPEN_GAP_SECONDS:
                return False
        else:
            age = self.cache_age()
            if (age is not None and age < REFRESH_SECONDS) or (
                    self.last_attempt and now - self.last_attempt < REFRESH_SECONDS):
                return False
        self.last_attempt = now
        from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

        if self.manager is None:
            self.manager = QNetworkAccessManager(self)
        self._get(FEED_URL)
        return True

    def _get(self, url):
        from PySide6.QtNetwork import QNetworkRequest

        self.url = url
        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(TIMEOUT_MS)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        request.setRawHeader(b"Accept", b"application/json")
        self.reply = self.manager.get(request)
        self.reply.finished.connect(self._finished)

    def _finished(self):
        reply, self.reply = self.reply, None
        if reply is None:
            return
        try:
            from PySide6.QtNetwork import QNetworkReply

            used = reply.error() == QNetworkReply.NetworkError.NoError and self.accept(bytes(reply.read(MAX_BYTES + 1)))
        finally:
            reply.deleteLater()
        if not used and getattr(self, "url", FEED_URL) == FEED_URL:
            self._get(FALLBACK_URL)   # the schema-2 feed is missing or odd: the older one still has the news


    def accept(self, data):
        """Use ``data`` (raw feed bytes) when it validates, and cache it. Returns True when it was used."""
        try:
            feed = parse(data)
        except FeedError:
            return False
        if self.cache is not None:
            try:
                write_atomic(self.cache, bytes(data))
            except OSError:
                pass
        if feed != self.feed or self.source != "network":
            self.feed, self.source = feed, "network"
            self.changed.emit()
        return True
