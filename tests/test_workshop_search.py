"""The keyless Workshop search (20 Dec): a saved page shape read right, a broken one turned into the fallback, a
gentle pace and a short memory, and the picker's search cards. Nothing here asks Steam."""

import json
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from sharever_connect import workshop_search as ws

AUTHOR = "76561190000000001"


def browse_page(results, total=None, personas=None, wrap=True):
    """A Workshop browse page as Steam serves it (20 Dec): the results as JSON in a script tag, queryData a
    JSON string of react-query queries. The values are made up."""
    queries = [{"queryKey": ["apphub", 346110], "state": {"data": {"name": "ARK"}}},
               {"queryKey": ["workshop_browse", {"appid": 346110, "search_text": "structures", "page": 1}],
                "state": {"data": {"eresult": 1, "current_page": 1, "total_pages": 1,
                                   "total_count": len(results) if total is None else total, "results": results,
                                   "next_cursor": "", "creator_player_link_details": []}}}]
    for steamid, name in (personas or {AUTHOR: "Builder Bob"}).items():
        queries.append({"queryKey": ["PlayerLinkDetails", steamid],
                        "state": {"data": {"public_data": {"steamid": steamid, "persona_name": name},
                                           "private_data": {}}}})
    ssr = {"route": {}, "renderContext": {"queryData": json.dumps({"mutations": [], "queries": queries})}}
    body = json.dumps(ssr).replace("</", "<\\/")
    script = f'<script type="application/json" id="valve-ssr-data" nonce="abc">{body}</script>'
    return f"<!DOCTYPE html><html><head></head><body><div id=root></div>{script if wrap else body}</body></html>"


def result(number, title, subs=1000, appid=346110, **extra):
    row = {"publishedfileid": str(number), "title": title, "creator": AUTHOR, "subscriptions": subs,
           "file_size": "60998180", "time_updated": 1680660170, "consumer_appid": appid, "banned": False,
           "preview_url": f"https://images.steamusercontent.com/ugc/{number}/ABC/"}
    row.update(extra)
    return row


GOOD = browse_page([result(731604991, "Structures Plus (S+)", 5360764), result(889745138, "Awesome Spyglass!", 2900000),
                    result(1404697612, "Awesome Teleporters!", 950)], total=412)


class ParseTests(unittest.TestCase):
    def test_a_good_page_gives_the_mods_with_their_authors(self):
        page = ws.parse_page(GOOD, "structures")
        self.assertEqual(page.total, 412)
        self.assertEqual([item.id for item in page.items], ["731604991", "889745138", "1404697612"])
        first = page.items[0]
        self.assertEqual((first.title, first.author, first.subscribers, first.size),
                         ("Structures Plus (S+)", "Builder Bob", 5360764, 60998180))
        self.assertTrue(first.preview_url.startswith("https://images.steamusercontent.com/"))

    def test_items_that_arent_arks_mods_or_are_odd_are_left_out(self):
        page = ws.parse_page(browse_page([
            result(731604991, "Fine"),
            result(731604992, "Another game's", appid=440),
            result(731604993, "Banned", banned=True),
            result("12", "Too short an id"),
            result(731604994, ""),
            result(731604991, "Repeated"),
            result(731604995, "Odd picture", preview_url="http://evil.example/x.png"),
            "not a row",
        ]))
        self.assertEqual([item.id for item in page.items], ["731604991", "731604995"])
        self.assertEqual(page.items[1].preview_url, "", "only https on Steam's image hosts")

    def test_titles_lose_control_characters_and_stay_short(self):
        page = ws.parse_page(browse_page([result(731604991, "S+\u202e\x07 " + "x" * 300)]))
        self.assertEqual(page.items[0].title[:3], "S+ ")
        self.assertLessEqual(len(page.items[0].title), ws.MAX_TEXT)

    def test_broken_pages_are_unavailable_never_a_crash(self):
        broken = [
            "", "<html>Steam is down</html>", None, 42,
            browse_page([], wrap=False),
            GOOD.replace('"queryData"', '"other"'),
            '<script type="application/json" id="valve-ssr-data">{not json</script>',
            '<script type="application/json" id="valve-ssr-data">{"renderContext": {"queryData": "[1,2]"}}</script>',
            '<script type="application/json" id="valve-ssr-data">{"renderContext": {"queryData": {"queries": 5}}}'
            '</script>',
            browse_page({"x": [result(731604991, "Results not a list")]}, total=1),
            "x" * (ws.PAGE_LIMIT + 1),
        ]
        for page in broken:
            with self.subTest(page=str(page)[:60]):
                with self.assertRaises(ws.SearchUnavailable):
                    ws.parse_page(page)

    def test_the_search_address_is_steams_own_with_only_the_words(self):
        url = ws.search_url("structures plus")
        self.assertTrue(url.startswith("https://steamcommunity.com/workshop/browse/?appid=346110&"))
        self.assertIn("searchtext=structures+plus", url)
        self.assertEqual(ws.search_text("  a  "), "", "one letter is too short to search")
        self.assertEqual(ws.search_text("dino\nstorage"), "dino storage")

    def test_it_never_follows_another_host(self):
        asked = []
        with self.assertRaises(ws.SearchUnavailable):
            ws._get("https://evil.example/workshop/browse/", lambda host: host == ws.SEARCH_HOST, 10,
                    opener=lambda *a, **k: asked.append(a))
        self.assertEqual(asked, [])
        self.assertIsNone(ws.fetch_image("https://evil.example/x.png", opener=lambda *a, **k: asked.append(a)))
        self.assertEqual(asked, [])

    def test_the_request_has_no_cookie_and_a_plain_user_agent(self):
        seen = []

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, limit):
                return GOOD.encode()

        def opener(request, timeout):
            seen.append((request, timeout))
            return Reply()

        ws.fetch(ws.search_url("structures"), opener=opener)
        request, timeout = seen[0]
        headers = {key.casefold(): value for key, value in request.header_items()}
        self.assertNotIn("cookie", headers)
        self.assertEqual(headers["user-agent"], ws.USER_AGENT)
        self.assertNotIn("sharever", headers["user-agent"].casefold())
        self.assertLessEqual(timeout, 10)

    def test_counts_and_sizes_read_short(self):
        self.assertEqual([ws.shown_count(n) for n in (950, 35_400, 5_360_764, 120_000_000)],
                         ["950", "35.4K", "5.4M", "120M"])
        self.assertEqual(ws.shown_size(60998180), "58 MB")


class SearcherTests(unittest.TestCase):
    def make(self):
        self.now = [100.0]
        self.slept = []
        self.asked = []

        def fetch(url):
            self.asked.append(url)
            return GOOD

        def sleep(seconds):
            self.slept.append(round(seconds, 2))
            self.now[0] += seconds

        return ws.Searcher(fetch, clock=lambda: self.now[0], sleep=sleep)

    def test_the_same_words_ask_steam_once_for_ten_minutes(self):
        searcher = self.make()
        searcher.search("Structures")
        searcher.search("structures ")
        self.assertEqual(len(self.asked), 1)
        self.now[0] += ws.CACHE_S + 1
        searcher.search("structures")
        self.assertEqual(len(self.asked), 2)

    def test_two_searches_are_at_least_the_gap_apart(self):
        searcher = self.make()
        searcher.search("dino")
        self.now[0] += 0.5
        searcher.search("storage")
        self.assertEqual(self.slept, [ws.MIN_GAP_S - 0.5])
        self.assertEqual(len(self.asked), 2)

    def test_too_short_words_ask_nothing(self):
        searcher = self.make()
        self.assertEqual(searcher.search(" x ").items, ())
        self.assertEqual(self.asked, [])

    def test_the_memory_stays_small(self):
        searcher = self.make()
        for index in range(ws.CACHE_SIZE + 10):
            self.now[0] += ws.MIN_GAP_S
            searcher.search(f"word{index}")
        self.assertEqual(len(searcher.cache), ws.CACHE_SIZE)


class FakeWorkshop(ws.WorkshopProvider):
    def __init__(self, page=None, fail=False):
        self.page, self.fail, self.asked = page, fail, []

    def search(self, text):
        self.asked.append(text)
        if self.fail:
            raise ws.SearchUnavailable("down")
        return self.page

    def lookup(self, ids):
        return {}


class PickerSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def settle(self):
        from tests.test_ui import settle_reads
        settle_reads(self.app)
        for _ in range(4):
            self.app.processEvents()

    def picker(self, workshop):
        from sharever_connect.views.mod_picker import ModPicker
        picker = ModPicker(lookup=lambda ids: {}, workshop=workshop)
        self.addCleanup(picker.deleteLater)
        return picker

    def test_results_show_as_cards_and_add_puts_the_mod_in_the_list_once(self):
        workshop = FakeWorkshop(ws.parse_page(GOOD, "structures"))
        picker = self.picker(workshop)
        seen = []
        picker.changed.connect(seen.append)
        with mock.patch.object(ws, "fetch_image", lambda url, opener=None: None):
            picker.search.field.setText("structures")
            picker.search.start()
            self.settle()
        self.assertEqual(workshop.asked, ["structures"])
        cards = picker.search.cards
        self.assertEqual([card.item.title for card in cards],
                         ["Structures Plus (S+)", "Awesome Spyglass!", "Awesome Teleporters!"])
        self.assertIn("Builder Bob", cards[0].facts.text())
        self.assertIn("5.4M subscribers", cards[0].facts.text())
        cards[0].button.click()
        self.assertEqual(seen[-1], (("731604991", "Structures Plus (S+)", True),))
        self.assertEqual((cards[0].button.text(), cards[0].button.isEnabled()), ("Added", False))
        picker.add_found(cards[0].item)
        self.assertEqual(len(picker.mods), 1, "added once")
        picker.remove("731604991")
        self.assertEqual((cards[0].button.text(), cards[0].button.isEnabled()), ("Add", True))

    def test_a_pasted_mod_shows_as_added_in_the_results(self):
        picker = self.picker(FakeWorkshop(ws.parse_page(GOOD, "structures")))
        picker.field.setText("889745138")
        picker.add_pasted()
        with mock.patch.object(ws, "fetch_image", lambda url, opener=None: None):
            picker.search.field.setText("structures")
            picker.search.start()
            self.settle()
        added = {card.item.id: card.button.text() for card in picker.search.cards}
        self.assertEqual(added["889745138"], "Added")
        self.assertEqual(added["731604991"], "Add")

    def test_when_steam_cant_be_asked_it_offers_pasting_and_pasting_still_works(self):
        picker = self.picker(FakeWorkshop(fail=True))
        picker.search.field.setText("structures")
        picker.search.start()
        self.settle()
        self.assertEqual(picker.search.status.text(), ws.UNAVAILABLE)
        self.assertFalse(picker.search.status.isHidden())
        self.assertEqual(picker.search.cards, [])
        picker.field.setText("731604991")
        picker.add_pasted()
        self.assertEqual([mod[0] for mod in picker.mods], ["731604991"])

    def test_nothing_found_says_so(self):
        from sharever_connect.views.workshop_results import NO_RESULTS
        picker = self.picker(FakeWorkshop(ws.SearchPage("zzz", (), 0)))
        picker.search.field.setText("zzz")
        picker.search.start()
        self.settle()
        self.assertEqual(picker.search.status.text(), NO_RESULTS)

    def test_typing_waits_for_a_pause_and_short_words_ask_nothing(self):
        workshop = FakeWorkshop(ws.parse_page(GOOD, "structures"))
        picker = self.picker(workshop)
        for text in ("s", "st", "str", "stru"):
            picker.search.field.setText(text)
        self.app.processEvents()
        self.assertEqual(workshop.asked, [], "nothing while typing")
        self.assertTrue(picker.search.timer.isActive())
        picker.search.field.setText("s")
        self.assertFalse(picker.search.timer.isActive(), "one letter: no search")

    def test_more_results_come_a_few_at_a_time(self):
        from sharever_connect.views.workshop_results import FIRST_SHOWN
        many = browse_page([result(731604991 + index, f"Mod {index}") for index in range(20)])
        picker = self.picker(FakeWorkshop(ws.parse_page(many, "mod")))
        with mock.patch.object(ws, "fetch_image", lambda url, opener=None: None):
            picker.search.field.setText("mod")
            picker.search.start()
            self.settle()
            self.assertEqual(len(picker.search.cards), FIRST_SHOWN)
            self.assertFalse(picker.search.more.isHidden())
            picker.search.more.click()
            self.settle()
        self.assertEqual(len(picker.search.cards), 2 * FIRST_SHOWN)

    def test_the_provider_is_one_interface(self):
        provider = ws.SteamWorkshop(searcher=ws.Searcher(lambda url: GOOD, sleep=lambda s: None),
                                    details=lambda ids: {i: "Named" for i in ids})
        self.assertIsInstance(provider, ws.WorkshopProvider)
        self.assertEqual(provider.search("structures").items[0].id, "731604991")
        self.assertEqual(provider.lookup(["731604991"]), {"731604991": "Named"})


class OddDateTests(unittest.TestCase):
    def test_a_date_out_of_range_is_simply_not_shown(self):
        """Year 1 raises OSError on Windows (and OverflowError elsewhere): one bad date never fails a page."""
        self.assertIsNone(ws._unix("0001-01-01T00:00:00"))
        with mock.patch("datetime.datetime") as fake:
            fake.fromisoformat.return_value.timestamp.side_effect = OverflowError("too far")
            self.assertIsNone(ws._unix("2030-01-01T00:00:00Z"))
        raw = {"id": "731604991", "title": "Structures Plus", "found": True, "appMatches": True,
               "updatedAt": "0001-01-01T00:00:00"}
        item = ws.server_item(raw)
        self.assertIsNotNone(item)
        self.assertIsNone(item.updated)


if __name__ == "__main__":
    unittest.main()
