"""Games and News: the feed's strict checks, where it comes from, and the two pages. Runs offscreen."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect.components import apply_theme
from sharever_connect.views import feed as feeds
from sharever_connect.views.feed import BUNDLED, FeedError, FeedModel, NewsMemory, allowed_link, parse, validate
from sharever_connect.views.news import relative_date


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

    def test_relative_dates(self):
        today = date(2026, 12, 5)
        self.assertEqual(relative_date(date(2026, 12, 5), today), "Today")
        self.assertEqual(relative_date(date(2026, 12, 4), today), "Yesterday")
        self.assertEqual(relative_date(date(2026, 12, 1), today), "4 days ago")
        self.assertEqual(relative_date(date(2026, 11, 20), today), "2 weeks ago")
        self.assertEqual(relative_date(date(2026, 9, 1), today), "3 months ago")
        self.assertEqual(relative_date(date(2024, 1, 2), today), "2 January 2024")


class FeedModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def ui(self):
        """A fresh UiState over this folder's preferences.json, as after a restart."""
        from sharever_connect.local import PreferencesStore
        from sharever_connect.views.ui_state import UiState
        store = PreferencesStore(self.folder / "preferences.json")
        return UiState(store, store.load())

    def model(self, **kwargs):
        kwargs.setdefault("fetch", False)
        kwargs.setdefault("ui", self.ui())
        model = FeedModel(self.folder, **kwargs)
        self.addCleanup(model.deleteLater)
        return model

    def test_falls_back_to_the_bundled_copy(self):
        model = self.model()
        self.assertEqual(model.source, "bundled")
        self.assertEqual(model.feed.news[0].title, "Sharever Connect 0.3.0")
        (self.folder / feeds.CACHE_NAME).write_text("{broken", encoding="utf-8")
        self.assertEqual(self.model().source, "bundled")
        self.assertEqual(self.model(bundled=self.folder / "missing.json").feed, feeds.EMPTY)

    def test_good_copy_is_cached_and_used_next_time(self):
        model = self.model()
        data = json.dumps(document()).encode()
        self.assertTrue(model.accept(data))
        self.assertEqual(model.source, "network")
        self.assertEqual((self.folder / feeds.CACHE_NAME).read_bytes(), data)
        again = self.model()
        self.assertEqual(again.source, "cache")
        self.assertEqual(again.feed.news_ids, ("new", "old"))
        self.assertFalse(model.accept(json.dumps(news(body="<script>")).encode()))
        self.assertEqual(model.feed.news_ids, ("new", "old"))  # a bad copy changes nothing
        self.assertEqual((self.folder / feeds.CACHE_NAME).read_bytes(), data)

    def test_fetch_is_rate_limited_and_off_in_tests(self):
        self.assertFalse(self.model().refresh(opened=True))  # fetch off
        model = self.model(fetch=True)
        with patch("PySide6.QtNetwork.QNetworkAccessManager.get") as get:
            self.assertTrue(model.refresh(opened=True))
            request = get.call_args[0][0]
            self.assertEqual(request.url().toString(), feeds.FEED_URL)
            self.assertEqual(request.transferTimeout(), feeds.TIMEOUT_MS)
            model.reply = None
            self.assertFalse(model.refresh(opened=True))   # again within a minute
            self.assertFalse(model.refresh())              # and not again for 6 hours
            model.last_attempt -= feeds.REFRESH_SECONDS + 1
            (self.folder / feeds.CACHE_NAME).write_text(json.dumps(document()), encoding="utf-8")
            self.assertFalse(model.refresh())              # a fresh cache counts as fetched
        self.assertEqual(get.call_count, 1)

    def test_unreachable_feed_never_blocks_or_logs(self):
        import time

        from PySide6.QtCore import QCoreApplication

        with patch.object(feeds, "FEED_URL", "http://127.0.0.1:9/connect-feed-v2.json"),                 patch.object(feeds, "FALLBACK_URL", "http://127.0.0.1:9/connect-feed.json"),                 self.assertNoLogs(level="DEBUG"):
            started = time.monotonic()
            model = self.model(fetch=True, bundled=self.folder / "missing.json")
            self.assertTrue(model.refresh(opened=True))
            self.assertLess(time.monotonic() - started, 1.0)  # the request runs in the background
            deadline = time.monotonic() + 10
            while model.reply is not None and time.monotonic() < deadline:
                QCoreApplication.processEvents()
                time.sleep(0.01)
            self.assertIsNone(model.reply)
            self.assertEqual((model.feed, model.source), (feeds.EMPTY, "bundled"))
            self.assertFalse((self.folder / feeds.CACHE_NAME).exists())

    def test_unread_and_seen_survive_a_restart(self):
        model = self.model()
        self.assertEqual(len(model.unread), 2)
        model.mark_seen()
        self.assertEqual(model.unread, [])
        self.assertEqual(self.model().unread, [])
        model.accept(json.dumps(document()).encode())
        self.assertEqual([item.id for item in model.unread], ["new", "old"])

    def test_news_memory_baseline_then_new_ids(self):
        memory = NewsMemory.load(self.ui())
        self.assertEqual(memory.remember({"a", "b"}), set())  # the first look is a baseline
        self.assertEqual(memory.remember({"a", "b", "c"}), {"c"})
        self.assertEqual(NewsMemory.load(self.ui()).remember({"a", "b", "c"}), set())
        self.assertEqual(NewsMemory.load(None).remember({"a"}), set())  # no preferences: this session only

    def test_news_memory_lives_in_the_preferences_not_connect_news(self):
        ui = self.ui()
        model = self.model(ui=ui)
        model.mark_seen()
        self.assertEqual(ui.news_seen, ("connect-0.3.0", "play-together"))
        self.assertIsNone(ui.news_known)  # nothing remembered yet: the next feed is still a baseline
        model.memory.remember({"connect-0.3.0"})
        stored = json.loads((self.folder / "preferences.json").read_text(encoding="utf-8"))["preferences"]
        self.assertEqual(stored["news_known"], ["connect-0.3.0"])
        self.assertEqual(stored["news_seen"], ["connect-0.3.0", "play-together"])
        self.assertFalse((self.folder / "connect-news.json").exists())

    def test_old_connect_news_is_moved_in_once_and_never_written_again(self):
        (self.folder / "connect-news.json").write_text(
            json.dumps({"version": 1, "seen": ["connect-0.3.0"], "known": ["connect-0.3.0", "play-together"]}),
            encoding="utf-8")
        model = self.model()
        self.assertFalse((self.folder / "connect-news.json").exists())
        self.assertEqual([item.id for item in model.unread], ["play-together"])
        model.mark_seen()
        self.assertEqual(self.model().unread, [])
        self.assertFalse((self.folder / "connect-news.json").exists())


class PagesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def make(self, ready=True):
        from tests.test_ui import LIVE, ScreenTests
        self.screens = ScreenTests("run")
        self.screens.app = self.app
        self.addCleanup(self.screens.doCleanups)
        window = self.screens.make(LIVE, ready=ready)
        return window

    def test_page_numbers_stay_put_and_the_sidebar_order(self):
        from sharever_connect.views import common
        from sharever_connect.window import NAVIGATION
        self.assertEqual((common.HOME, common.WORLDS, common.HOSTING, common.SETTINGS, common.DIAGNOSTICS,
                          common.SUPPORT, common.GAMES, common.NEWS, common.HELP, common.FRIENDS), tuple(range(10)))
        self.assertEqual([name for _, name in NAVIGATION],
                         ["Home", "Worlds", "Friends", "Games", "Hosting", "News", "Settings", "Diagnostics"])
        window = self.make()
        self.assertEqual([type(view).__name__ for view in window.views[6:]], ["GamesView", "NewsView", "HelpView", "FriendsView"])
        window.nav[common.NEWS].click()
        self.assertEqual(window.stack.currentIndex(), common.NEWS)
        self.assertIn("Ctrl+6", window.nav[common.NEWS].toolTip())
        self.assertIn("Ctrl+5", window.nav[common.HOSTING].toolTip())
        self.assertIn("Ctrl+3", window.nav[common.FRIENDS].toolTip())

    def test_games_page_pills_and_host_button(self):
        from sharever_connect.views.common import GAMES, HOSTING, WORLDS
        window = self.make()
        games = window.views[GAMES]
        pills = {key: (pill.text.text(), pill.property("tone")) for key, pill in games.pills.items()}
        self.assertEqual(pills["ark-se"], ("In development", "warning"))
        self.assertEqual(pills["valheim"], ("Planned", "neutral"))
        self.assertEqual(games.grid.count(), 4)
        window.ctx.feed.accept(json.dumps(document(games=[
            {"id": "ark-se", "name": "ARK", "status": "supported", "blurb": ""}])).encode())
        self.assertEqual(games.pills["ark-se"].text.text(), "Ready to host")
        self.assertEqual(games.pills["ark-se"].property("tone"), "success")
        self.assertFalse(games.planned_title.isVisibleTo(games))
        games.hosts[0].click()
        self.assertEqual(window.stack.currentIndex(), WORLDS)
        with patch.object(type(window.ctx.preparation), "ready", False):
            games.hosts[0].click()
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        with patch.object(window.ctx, "open_web") as web:
            games.roadmap.click()
        web.assert_called_once_with("/#roadmap")

    def test_news_unread_dot_clears_when_the_page_opens(self):
        from sharever_connect.views.common import HOME, NEWS
        window = self.make()
        self.assertTrue(window.news_dot.isVisibleTo(window))
        self.assertEqual(window.nav[NEWS].accessibleName(), "News, new updates")
        page = window.views[NEWS]
        self.assertEqual([card.title.text() for card in page.cards],
                         ["Sharever Connect 0.3.0", "Play together. Host together."])
        self.assertEqual(page.cards[0].tag.text.text(), "Release")
        self.assertTrue(page.cards[0].when.toolTip())
        window.open_view(NEWS)
        self.app.processEvents()
        self.assertFalse(window.news_dot.isVisibleTo(window))
        window.open_view(HOME)
        window.ctx.feed.accept(json.dumps(document()).encode())
        self.assertTrue(window.news_dot.isVisibleTo(window))

    def test_long_news_folds_and_empty_state(self):
        from sharever_connect.views.common import NEWS
        window = self.make()
        window.resize(1180, 860)
        long = " ".join(["Plenty to say about this release."] * 40)
        window.ctx.feed.accept(json.dumps(news(body=long, url="https://sharever.app/")).encode())
        window.open_view(NEWS)
        self.app.processEvents()
        card = window.views[NEWS].cards[0]
        self.assertTrue(card.more.isVisibleTo(card))
        folded = card.body.maximumHeight()
        card.more.click()
        self.assertEqual(card.more.text(), "Show less")
        card.motion.finish()
        self.assertGreater(card.body.maximumHeight(), folded)
        card.more.click()  # and back: it folds to the same four lines
        self.assertEqual(card.more.text(), "Read more")
        card.motion.finish()
        self.assertEqual(card.body.maximumHeight(), folded)
        card.more.click()
        card.motion.finish()
        self.assertTrue(card.open.isVisibleTo(card))
        window.ctx.feed.accept(json.dumps(document(news=[])).encode())
        self.assertTrue(window.views[NEWS].empty.isVisibleTo(window.views[NEWS]))
        self.assertEqual(window.views[NEWS].empty_text.text(), "No news right now. Check back soon.")

    def test_sections_show_five_points_then_read_more(self):
        from sharever_connect.views.common import NEWS
        window = self.make()
        item = {"id": "r", "date": "2026-12-08", "title": "Connect 0.3.8", "body": "", "tag": "release",
                "version": "0.3.8", "sections": {"new": [f"New {n}" for n in range(4)],
                                                 "fixed": [f"Fix {n}" for n in range(3)]}}
        window.ctx.feed.accept(json.dumps(document(schemaVersion=2, news=[item])).encode())
        window.open_view(NEWS)
        self.app.processEvents()
        card = window.views[NEWS].cards[0]
        shown = [point.text() for _, point in card.points if point.isVisibleTo(card)]
        self.assertEqual(shown, ["•  New 0", "•  New 1", "•  New 2", "•  New 3", "•  Fix 0"])
        self.assertFalse(card.body.isVisibleTo(card))
        self.assertTrue(card.more.isVisibleTo(card))
        card.more.click()
        self.assertEqual(sum(point.isVisibleTo(card) for _, point in card.points), 7)

    def test_whats_new_once_per_new_release_and_respects_the_switch(self):
        window = self.make()
        notes = self.screens.notes
        # The bundled feed seen at first launch is a baseline: no "What's new" for it.
        self.assertEqual(window.ctx.feed.memory.known, {"connect-0.3.0", "play-together"})
        window.ctx.feed.accept(json.dumps(document()).encode())
        self.assertEqual([note.kind for note in notes], ["whats_new"])
        self.assertEqual(notes[0].title, "What’s new in Sharever")
        self.assertEqual(notes[0].body, "Newer")
        window.ctx.feed.accept(json.dumps(document(news=list(reversed(document()["news"])))).encode())
        self.assertEqual(len(notes), 1)
        window.ui.set(notifications=False)
        extra = document()
        extra["news"].append({"id": "newest", "date": "2026-12-04", "title": "Newest", "body": "x", "tag": "release"})
        window.ctx.feed.accept(json.dumps(extra).encode())
        self.assertEqual(len(notes), 1)


if __name__ == "__main__":
    unittest.main()
