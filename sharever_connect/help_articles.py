"""Help's articles (Help plan, articles v1): one data file, assets/help-articles-v1.json, loaded once.

An article has a slug, a title, a group, a short answer, up to five steps, "more", "why" and a footer. Every error
code and every Help topic points at one article (codeArticle, topicArticle), so an error's Learn more and
Help's search open the right page. The words are a draft that the owner still reviews; the app only shows them."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

FILE = Path(__file__).resolve().parent / "assets" / "help-articles-v1.json"
MAX_STEPS = 5


@dataclass(frozen=True)
class Article:
    slug: str
    title: str
    group: str
    short: str
    steps: tuple = ()
    more: str = ""
    why: str = ""
    footer: str = ""
    codes: tuple = ()


@dataclass(frozen=True)
class Library:
    version: int
    articles: dict            # slug -> Article, in the file's order
    by_code: dict             # "SV-AUTH-001" -> slug
    by_topic: dict            # "signing-in" -> slug

    def article(self, slug):
        return self.articles.get(slug)

    def for_code(self, code):
        """The article an error code's Learn more opens, or None."""
        return self.articles.get(self.by_code.get(code, ""))

    def for_topic(self, topic):
        return self.articles.get(self.by_topic.get(topic, ""))

    def groups(self):
        """[(group, [Article, ...]), ...] in the file's order."""
        seen = {}
        for article in self.articles.values():
            seen.setdefault(article.group, []).append(article)
        return list(seen.items())


def _text(value):
    return value if isinstance(value, str) else ""


def parse(data):
    """A Library from the JSON's data. Anything malformed is left out (and logged), never shown half."""
    articles = {}
    for item in data.get("articles", ()) if isinstance(data, dict) else ():
        if not isinstance(item, dict) or not _text(item.get("slug")) or not _text(item.get("title")):
            log.warning("help article skipped: no slug or title")
            continue
        steps = tuple(step for step in item.get("steps") or () if isinstance(step, str))
        if len(steps) > MAX_STEPS:
            log.warning("help article %s has %d steps, showing %d", item["slug"], len(steps), MAX_STEPS)
            steps = steps[:MAX_STEPS]
        codes = tuple(code for code in item.get("codes") or () if isinstance(code, str))
        articles[item["slug"]] = Article(item["slug"], item["title"], _text(item.get("group")), _text(item.get("short")),
                                         steps, _text(item.get("more")), _text(item.get("why")),
                                         _text(item.get("footer")), codes)

    def links(name):
        value = data.get(name) if isinstance(data, dict) else None
        return {key: slug for key, slug in (value or {}).items()
                if isinstance(key, str) and isinstance(slug, str) and slug in articles}

    version = data.get("version") if isinstance(data, dict) else None
    return Library(version if isinstance(version, int) else 0, articles, links("codeArticle"), links("topicArticle"))


@lru_cache(maxsize=1)
def library():
    try:
        return parse(json.loads(FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        log.exception("Help articles couldn't be read")
        return Library(0, {}, {}, {})
