"""The feed's strict checks, and the bundled copy."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect.components import apply_theme
from sharever_connect.views import feed as feeds
from sharever_connect.views.feed import BUNDLED, FeedError, allowed_link, parse, validate


def document(**changes):
    doc = {
        "schemaVersion": 1,
        "games": [{"id": "ark-se", "name": "ARK: Survival Evolved", "status": "in-development",
                   "blurb": "First supported game.", "features": ["Mods"]},
                  {"id": "valheim", "name": "Valheim", "status": "planned", "blurb": "Planned candidate."}],
        "news": [{"id": "old", "date": "2026-11-01", "title": "Older", "body": "Hello.", "tag": "community"},
                 {"id": "new", "date": "2026-12-01", "title": "Newer", "body": "Hi.", "tag": "release",
                  "url": "https://sharever.app/blog"}],
    }
    doc.update(changes)
    return doc


def news(**item):
    base = {"id": "n", "date": "2026-12-01", "title": "T", "body": "B", "tag": "update"}
    base.update(item)
    return document(news=[{key: value for key, value in base.items() if value is not None}])


class FeedValidationTests(unittest.TestCase):
    def test_valid_feed_sorts_news_newest_first(self):
        feed = validate(document())
        self.assertEqual([item.id for item in feed.news], ["new", "old"])
        self.assertEqual(feed.news[0].date, date(2026, 12, 1))
        self.assertEqual(feed.games[0].features, ("Mods",))

    def test_schema_2_has_versions_and_short_sections(self):
        item = {"id": "connect-0-3-8", "date": "2026-12-08", "title": "Connect 0.3.8", "body": "", "tag": "release",
                "version": "0.3.8", "sections": {"new": ["Start here", "Ctrl+K search"], "fixed": ["A fix"]}}
        entry, = validate(document(schemaVersion=2, news=[item])).news
        self.assertEqual(entry.version, "0.3.8")
        self.assertEqual(entry.sections, (("New", ("Start here", "Ctrl+K search")), ("Fixed", ("A fix",))))
        for odd in ({"new": ["x" * 121]}, {"later": ["x"]}, {"new": ["<b>x</b>"]}, {"new": ["x"] * 9}, ["x"]):
            with self.subTest(odd=odd), self.assertRaises(FeedError):
                validate(document(schemaVersion=2, news=[{**item, "sections": odd}]))
        with self.assertRaises(FeedError):              # schema 1 stays strict
            validate(document(news=[item]))
        with self.assertRaises(FeedError):              # without sections a body is still needed
            validate(document(schemaVersion=2, news=[{**item, "sections": {}}]))

    def test_links_only_to_sharever_pages_over_https(self):
        for good in ("https://sharever.app/", "https://sharever.app/#roadmap", "https://www.patreon.com/cw/sharever",
                     "https://patreon.com/cw/sharever/posts", "https://buymeacoffee.com/sharever"):
            self.assertTrue(allowed_link(good), good)
        for bad in ("http://sharever.app/", "https://sharever.app.evil.com/", "https://evil.com/sharever.app",
                    "https://user@sharever.app/", "https://sharever.app:8443/", "javascript:alert(1)",
                    "https://www.patreon.com/someoneelse", "https://patreon.com/cw/shareverx",
                    "https://buymeacoffee.com/other", "file:///C:/Windows", "https://sharever.app/ x"):
            self.assertFalse(allowed_link(bad), bad)
            with self.assertRaises(FeedError):
                validate(news(url=bad))

    def test_html_and_markup_are_rejected(self):
        for text in ("<b>bold</b>", "Click <a href='x'>here</a>", "&amp; more", "<!-- hi -->", "line\x07bell"):
            with self.assertRaises(FeedError, msg=text):
                validate(news(body=text))
            with self.assertRaises(FeedError, msg=text):
                validate(news(title=text))
        self.assertEqual(validate(news(body="3 < 4 and 5 > 2 & that's fine")).news[0].body,
                         "3 < 4 and 5 > 2 & that's fine")

    def test_shape_is_checked_strictly(self):
        bad = [
            document(schemaVersion=3), document(extra=1), {"schemaVersion": 1, "games": []},
            news(tag="rumour"), news(date="2026-13-01"), news(date="1 Dec 2026"), news(id="Has Spaces"),
            news(title=""), news(body=None), news(title="x" * 121),
            document(games=[{"id": "a", "name": "A", "status": "soon", "blurb": ""}]),
            document(games=[{"id": "a", "name": "A", "status": "planned", "blurb": "", "logo": "x.png"}]),
            document(games=[{"id": "a", "name": "A", "status": "planned", "blurb": ""}] * 2),
        ]
        for doc in bad:
            with self.assertRaises(FeedError, msg=json.dumps(doc)[:80]):
                validate(doc)
        with self.assertRaises(FeedError):
            parse(b"not json")
        with self.assertRaises(FeedError):
            parse(b" " * (feeds.MAX_BYTES + 1))

    def test_bundled_feed_is_valid_and_matches_the_website(self):
        feed = feeds.read_feed(BUNDLED)
        self.assertIsNotNone(feed)
        self.assertEqual([(game.name, game.status) for game in feed.games], [
            ("ARK: Survival Evolved", "in-development"), ("Minecraft", "planned"), ("Valheim", "planned"),
            ("Terraria", "planned"), ("Palworld", "planned")])
        self.assertEqual(feed.games[0].blurb,
                         "First supported game. Settings studio, mods and local hosting via Connect.")
        self.assertTrue(all(game.blurb == "Planned candidate." for game in feed.games[1:]))
        self.assertEqual([(item.title, item.tag) for item in feed.news],
                         [("Sharever Connect 0.3.0", "release"), ("Play together. Host together.", "community")])


if __name__ == "__main__":
    unittest.main()
