"""The Connect feed (release notes): a small JSON document from sharever.app, checked strictly, shown as plain text.

Connect reads only the release notes from it now ("What's new" after an update), from the copy
bundled with Connect (assets/feed.json) or the one the update check brings.

Nothing from the feed is ever rendered as HTML. Links are allowed only to Sharever's own pages.
"""

import json
import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

FEED_URL = "https://sharever.app/connect-feed-v2.json"        # schema 2: what's new in sections
FALLBACK_URL = "https://sharever.app/connect-feed.json"     # schema 1, for Connect 0.3.6 and older
BUNDLED = Path(__file__).resolve().parent.parent / "assets" / "feed.json"
SCHEMA_VERSION = 1
SCHEMA_VERSIONS = (1, 2)       # 2: news items may carry "version" and "sections"
# What changed, in this order: (key in the feed, heading shown)
SECTIONS = (("new", "New"), ("improved", "Better"), ("fixed", "Fixed"))
SECTION_POINTS = 8
POINT_MAX = 120
MAX_BYTES = 256 * 1024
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


def fetching_allowed():
    return os.environ.get(FETCH_ENV, "1") != "0"
