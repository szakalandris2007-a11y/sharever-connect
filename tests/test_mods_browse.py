"""Mods > Browse (22 Dec, the owner: "Browse is empty until you search"; "Show more worked once, then the list
ended"): mods at once in the tab's order, the four sort tabs and what each sends, best match with words, filters
from the tags the first pages really carry, numbered pages of 24 (two server pages each, asked once, stopping
at the last; nothing loads on scroll), pages kept a few minutes, the fallback on a server before the 22 Dec
Publish, and showing a page inside the 8 ms frame budget. Only the local fake of sharever.app's mods/search answers; nothing reaches the network."""

import time
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget

from sharever_connect import workshop_search as ws
from sharever_connect.components import apply_theme
from sharever_connect.views import workshop_results as wr
from tests.fake_mods_server import FakeModsServer, search_catalog

APP = QApplication.instance() or QApplication([])


class NoPage(ws.WorkshopProvider):
    """The keyless page in the server's place: never asked in these tests."""

    def search(self, text):
        raise ws.SearchUnavailable("not in tests")

    def lookup(self, ids):
        return {}


def pump(until, longest=3.0):
    """Run the event loop (reads on threads, card batches, scroll checks) until ``until()`` or ``longest``."""
    from tests.test_ui import settle_reads
    end = time.monotonic() + longest
    while time.monotonic() < end:
        settle_reads(APP, 0.2)
        APP.processEvents()
        if until():
            for _ in range(3):
                APP.processEvents()
            return True
        time.sleep(0.01)
    return False


def mod_pixmap():
    from PySide6.QtGui import QPixmap
    picture = QPixmap(wr.PICTURE, wr.PICTURE)
    picture.fill()
    return picture


class BrowseBase(unittest.TestCase):
    height = 2000   # a tall window: nothing to scroll unless a test says so

    def setUp(self):
        apply_theme(APP)
        self.server = FakeModsServer()
        self.workshop = ws.ServerWorkshop(self.server.route, NoPage())
        self.pictures = mock.MagicMock()
        self.pictures.cached.return_value = None
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        page = QWidget()
        column = QVBoxLayout(page)
        self.results = wr.WorkshopResults(lambda _id: False, self.workshop, self.pictures, "Add to list", "Details",
                                          browse=True, in_lists=lambda mod_id: "In My mods" if mod_id == "731604991"
                                          else "")
        column.addWidget(self.results)
        column.addStretch()
        self.scroll.setWidget(page)
        self.scroll.resize(1000, self.height)
        self.addCleanup(self.scroll.deleteLater)

    def searches(self):
        return [body for path, body in self.server.calls if path == "mods/search"]

    def open(self):
        self.scroll.show()
        self.assertTrue(pump(lambda: self.results.cards and not self.results.queue and not self.results.loading))

    def settled(self):
        return not self.results.queue and not self.results.loading and not self.results.batches.isActive()

    def tab(self, key):
        return self.results.sort_tabs.tabs[key]


class OpeningAndTabs(BrowseBase):
    def short_window(self):
        """A window the first page overfills."""
        self.scroll.resize(1000, 420)

    def test_the_grid_of_mods_loads_on_open_most_subscribed_first(self):
        self.short_window()
        self.open()
        self.assertEqual(self.searches()[0], {"gameId": "ark_se", "text": "", "sort": "subscribed", "page": 1})
        # Counted once everything is done. One page of Browse is the server's pages 1 and 2, each asked once,
        # whatever the window's height (23 Dec: with loading on scroll it was 12, 14 or 24 cards by timing).
        results = self.results
        self.assertTrue(pump(lambda: self.settled() and not results.settle.isActive()
                             and results.swap.phase == "idle"))
        pump(lambda: False, 0.3)
        self.assertTrue(self.settled() and not results.settle.isActive())
        pages = [body["page"] for body in self.searches()]
        self.assertEqual(pages, [1, 2], "each page once, in order, and no more")
        self.assertEqual(len(results.cards), 24)
        self.assertEqual(len({card.item.id for card in results.cards}), len(results.cards))
        best = sorted(search_catalog(), key=lambda row: -(row["subscriptions"] or 0))[:24]
        self.assertEqual([card.item.id for card in results.cards], [row["id"] for row in best],
                         "in the server's order: its page 1, then its page 2")
        self.assertEqual(self.results.sort_tabs.current, "subscribed")
        self.assertEqual([tab.text() for tab in self.results.sort_tabs.tabs.values()],
                         ["Most subscribed", "Trending this week", "Recently updated", "New"])
        self.assertEqual(self.results.columns, 2, "two cards a row in a wide window")
        self.assertEqual(self.results.grid.getItemPosition(1)[:2], (0, 1))

    def test_each_tab_sends_its_sort(self):
        self.open()
        for key in ("trend", "updated", "newest", "subscribed"):
            self.tab(key).click()
            pump(self.settled)
            self.assertEqual(self.results.sort_tabs.current, key)
        firsts = [body["sort"] for body in self.searches() if body["page"] == 1]
        self.assertEqual(firsts, ["subscribed", "trend", "updated", "newest"],
                         "Most subscribed again comes from the kept page")
        newest = [body for body in self.searches() if body["page"] == 1][-1]
        self.assertEqual(newest, {"gameId": "ark_se", "text": "", "sort": "newest", "page": 1})
        self.assertEqual([(body["sort"], body["page"]) for body in self.searches()],
                         [(sort, page) for sort in firsts for page in (1, 2)], "each sort's two pages, once")

    def test_words_sort_by_best_match_and_grey_the_tabs(self):
        self.open()
        self.assertTrue(self.results.best_match.isHidden())
        self.results.field.setText("primal")
        self.results.start()
        pump(self.settled)
        self.assertEqual(self.searches()[-1], {"gameId": "ark_se", "text": "primal", "sort": "popular", "page": 1})
        self.assertFalse(self.results.best_match.isHidden())
        self.assertEqual(self.results.best_match.text(), "Sorted by best match")
        self.assertFalse(self.tab("subscribed").isEnabled())
        self.assertEqual([card.item.title for card in self.results.cards], ["Primal Fear"])
        self.assertEqual(self.results.footer.text(), "That’s all · 1 mod")
        self.results.field.setText("")
        pump(self.settled)
        self.assertTrue(self.results.best_match.isHidden())
        self.assertTrue(self.tab("subscribed").isEnabled())
        self.assertGreaterEqual(len(self.results.cards), 12)
        opening = [body for body in self.searches() if body["sort"] == "subscribed" and body["page"] == 1]
        self.assertEqual(len(opening), 1, "the browse list is back from its kept page")

    def test_cards_say_subscribers_rating_and_in_my_mods_only_when_known(self):
        self.open()
        first = next(card for card in self.results.cards if card.item.id == "731604991")
        self.assertIn("subscribers", first.facts.text())
        self.assertIn("% liked", first.facts.text())
        self.assertNotIn("by ", first.facts.text(), "a browse card stays compact")
        self.assertEqual(first.in_list.text.text(), "In My mods")
        other = next(card for card in self.results.cards if card.item.id != "731604991")
        self.assertIsNone(other.in_list)
        self.tab("trend").click()   # the fake's mods without a subscriber count are on this order's first page
        pump(self.settled)
        nulls = next(card for card in self.results.cards if card.item.subscribers is None)
        self.assertNotIn("subscribers", nulls.facts.text())


class Filters(BrowseBase):
    def test_the_filters_are_the_approved_chips_in_their_order(self):
        self.open()
        chips = list(self.results.chips)
        self.assertEqual(chips, ["Map", "Structures", "Creatures", "Rebalancing", "Weapons", "Total Conversion",
                                 "Visuals/Sounds", "Outfits", "Game Modes"], "keyed by the exact Steam tag")
        self.assertEqual([self.results.filters.itemAt(i).widget().text() for i in range(self.results.filters.count())],
                         ["All", "Maps", "Building", "Creatures", "Balance tweaks", "Weapons", "Big overhauls",
                          "Looks & sound", "Outfits", "Game modes"])
        self.assertNotIn("Mod", chips, "a tag on every mod is no filter")
        self.assertFalse(self.results.filter_row.isHidden())
        self.assertEqual(self.results.all_chip.property("kind"), "primary")

    def test_tags_are_sent_combine_with_the_sort_and_stop_at_five(self):
        self.open()
        self.tab("newest").click()
        pump(self.settled)
        self.results.chips["Creatures"].click()
        pump(self.settled)
        self.assertEqual(self.searches()[-1], {"gameId": "ark_se", "text": "", "sort": "newest", "page": 1,
                                               "tags": ["Creatures"]})
        self.assertTrue(all("Creatures" in card.item.tags for card in self.results.cards))
        self.assertEqual(self.results.chips["Creatures"].property("kind"), "primary")
        self.results.set_filter_tags(("A", "B", "C", "D", "E", "F"))
        for tag in ("A", "B", "C", "D"):
            self.results.chips[tag].click()
            pump(self.settled)
        self.assertEqual(len(self.results.tags), 5)
        self.assertFalse(self.results.chips["E"].isEnabled(), "a sixth tag can't be chosen")
        self.assertEqual(self.searches()[-1]["tags"], ["Creatures", "A", "B", "C", "D"])
        self.assertEqual(self.results.status.text(), wr.NO_TAGGED)
        self.assertTrue(self.results.show_all.isVisibleTo(self.results), "an empty filtered answer offers Show all")
        asked = len(self.searches())
        self.results.all_chip.click()
        pump(self.settled)
        self.assertEqual(self.results.tags, ())
        self.assertEqual(self.results.query, ("", "newest", ()))
        self.assertEqual(len(self.searches()), asked, "All brings back the kept untagged page")
        # The provider itself never sends more than five
        self.workshop.browse("", "subscribed", ["a", "b", "c", "d", "e", "f", "g"], 1)
        self.assertEqual(self.searches()[-1]["tags"], ["a", "b", "c", "d", "e"])


class OldServer(BrowseBase):
    def test_before_the_publish_most_popular_and_the_filters_hide_and_subscribed_asks_popular(self):
        self.server.search_old = True
        OpeningAndTabs.short_window(self)
        self.open()
        firsts = lambda: [body["sort"] for body in self.searches() if body["page"] == 1]   # noqa: E731
        self.assertEqual(firsts(), ["subscribed", "popular"])
        self.assertTrue(self.tab("trend").isHidden(), "never a tab whose results are another sort")
        self.assertFalse(self.tab("subscribed").isHidden())
        self.assertEqual(self.results.sort_tabs.current, "subscribed")
        self.assertTrue(self.results.filter_row.isHidden())
        self.assertFalse(self.results.filters_later.isHidden())
        self.assertEqual(self.results.filters_later.text(), "Filters arrive with the next server update.")
        self.assertEqual(len(self.results.cards), 24)
        self.tab("updated").click()
        pump(self.settled)
        self.tab("subscribed").click()
        pump(self.settled)
        self.assertEqual(firsts(), ["subscribed", "popular", "updated"],
                         "Most subscribed is the kept popular page")
        self.assertTrue(all("tags" not in body for body in self.searches()))
        # The next opening of Browse this run asks no "subscribed" or "trend" again
        again = wr.WorkshopResults(lambda _id: False, self.workshop, self.pictures, browse=True)
        self.addCleanup(again.deleteLater)
        again.restart()
        self.assertEqual(again.sort, "subscribed")

    def test_a_400_for_tags_alone_hides_the_filters_and_shows_the_list_unfiltered(self):
        self.open()
        self.server.search_old = True   # tags now answer 400; the current page's sort is a kept one
        self.workshop.old_sorts = False
        self.tab("updated").click()
        pump(self.settled)
        self.results.chips["Map"].click()
        pump(self.settled)
        self.assertEqual(self.searches()[-2]["tags"], ["Map"])
        self.assertNotIn("tags", self.searches()[-1])
        self.assertEqual(self.results.tags, ())
        self.assertTrue(self.results.filter_row.isHidden())
        self.assertFalse(self.results.filters_later.isHidden())


class Paging(BrowseBase):
    height = 420

    def to_bottom(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def pages(self):
        return [body["page"] for body in self.searches()]

    def turn(self, press):
        results = self.results
        press()
        self.assertTrue(pump(lambda: self.settled() and results.cards and results.swap.phase == "idle"))

    def test_scrolling_to_the_end_loads_nothing_more(self):
        self.open()
        pump(lambda: False, 0.3)
        self.assertEqual(self.pages(), [1, 2], "one page of Browse: the server's first two")
        shown = [card.item.id for card in self.results.cards]
        self.to_bottom()
        for _ in range(5):   # a burst of scroll events at the end of the list
            self.to_bottom()
            APP.processEvents()
        pump(lambda: False, 0.4)
        self.assertTrue(self.settled())
        self.assertEqual(self.pages(), [1, 2], "the next page comes from the pager, never from scrolling")
        self.assertEqual([card.item.id for card in self.results.cards], shown)
        self.assertEqual(len(set(shown)), 24)

    def test_it_goes_through_every_page_and_stops_at_the_last(self):
        self.open()
        total = len(search_catalog())
        results = self.results
        first = [card.item.id for card in results.cards]
        self.assertTrue(results.footer.isHidden(), "not the last page: no That's all")
        self.assertTrue(results.has_next)
        self.turn(results.pager.next.click)
        self.assertEqual(self.pages(), [1, 2, 3, 4], "45 mods are four pages of 12; no fifth is asked")
        second = [card.item.id for card in results.cards]
        self.assertEqual(len(second), total - 24)
        self.assertEqual(len(set(first + second)), total, "every mod once across the pages")
        best = sorted(search_catalog(), key=lambda row: -(row["subscriptions"] or 0))
        self.assertEqual(first + second, [row["id"] for row in best], "in the server's order")
        self.assertFalse(results.has_next)
        self.assertEqual(results.footer.text(), f"That’s all · {total} mods")
        self.assertFalse(results.footer.isHidden())
        self.assertFalse(results.pager.next.isEnabled(), "nothing after the last page")
        for _ in range(3):   # pressing on, and scrolling, ask for nothing
            results.pager.next.click()
            self.to_bottom()
            pump(lambda: False, 0.1)
        self.assertEqual(self.pages(), [1, 2, 3, 4])
        self.turn(results.pager.previous.click)
        self.assertEqual([card.item.id for card in results.cards], first)
        self.assertTrue(results.footer.isHidden(), "That's all is on the last page only")
        self.assertEqual(self.pages(), [1, 2, 3, 4], "a page seen comes back from the kept pages")

    def test_pictures_are_asked_only_for_cards_near_the_window(self):
        self.open()
        pump(lambda: self.pictures.want.called, 1.0)
        asked = [item_id for call in self.pictures.want.call_args_list for item_id, _url in call.args[1]]
        self.assertTrue(asked)
        # Only the cards inside the band asked about (the window and a screen around it) want their pictures
        for card in self.results.cards:
            card.pictured = False
        self.pictures.want.reset_mock()
        self.results.ask_visible((0, 200, self.scroll.widget()))
        near = [item_id for call in self.pictures.want.call_args_list for item_id, _url in call.args[1]]
        self.assertTrue(near)
        self.assertLess(len(near), len(self.results.cards), "cards far below wait for their pictures")
        self.assertEqual(near, [card.item.id for card in self.results.cards[:len(near)]])
        self.to_bottom()
        pump(lambda: False, 0.3)
        again = [item_id for call in self.pictures.want.call_args_list for item_id, _url in call.args[1]]
        self.assertEqual(len(again), len(set(again)), "a card's picture is asked for once")


class Cache(BrowseBase):
    def test_a_kept_page_asks_nothing_and_goes_stale_after_a_few_minutes(self):
        now = [1000.0]
        self.workshop.clock = lambda: now[0]
        self.open()
        self.tab("trend").click()
        pump(self.settled)
        self.tab("subscribed").click()
        pump(self.settled)
        firsts = lambda: [body["sort"] for body in self.searches() if body["page"] == 1]   # noqa: E731
        self.assertEqual(firsts(), ["subscribed", "trend"])
        now[0] += ws.BROWSE_CACHE_S + 1
        self.tab("trend").click()
        pump(self.settled)
        self.assertEqual(firsts(), ["subscribed", "trend", "trend"])


class FrameBudget(BrowseBase):
    height = 420

    def watched(self, act, done, longest=3.0):
        """Run ``act`` in a real event loop, as in the app (a test's own sleep between events would count as a
        held frame), until ``done()``; the frame watchdog's stalls."""
        from PySide6.QtCore import QEventLoop, QTimer

        from sharever_connect.frame_watchdog import FrameWatchdog
        import gc
        gc.collect()
        dog = FrameWatchdog(APP, lambda: True, sample=True)
        self.addCleanup(dog.close)
        loop = QEventLoop()
        began = time.perf_counter()
        state = {"acted": False}

        def go():
            state["acted"] = True
            act()

        poll = QTimer()
        poll.setInterval(5)
        poll.timeout.connect(lambda: (state["acted"] and done() or time.perf_counter() - began > longest)
                             and loop.quit())
        poll.start()
        QTimer.singleShot(0, go)
        loop.exec()
        poll.stop()
        dog.close()
        return dog.stalls

    def whole(self, number):
        results = self.results
        return (results.view_page == number and results.cards and self.settled()
                and results.swap.phase == "idle")

    def test_showing_a_page_holds_no_frame_longer_than_8_ms(self):
        self.server.catalog = search_catalog(12 * 8)
        self.open()
        page = self.workshop.browse("", self.results.sort, (), 3)   # page 2's server pages, read ahead
        self.workshop.browse("", self.results.sort, (), 4)
        warm = wr.BrowseCard(page.items[0], in_list="In My mods", installed=True)   # icons and pills drawn once
        warm.deleteLater()
        first = [card.item.id for card in self.results.cards]
        stalls = self.watched(self.results.pager.next.click, lambda: self.whole(2))
        self.assertEqual(len(self.results.cards), 24)
        self.assertFalse(set(first) & {card.item.id for card in self.results.cards})
        self.assertEqual(stalls, [], f"a frame was held: {[(s.ms, s.what, s.where) for s in stalls]}")

    def test_after_many_pages_a_turn_and_a_scroll_step_hold_no_frame(self):
        """22 Dec review: all of up to ~1,200 cards sat in one grid, each batch laid all of them out again, and
        every scroll pause and picture looked at every card. With numbered pages a page is 24 cards whatever its
        number: after fifteen pages, turning one and scrolling it still hold no frame longer than 8 ms."""
        from PySide6.QtCore import QTimer

        self.server.catalog = search_catalog(12 * 40)
        self.scroll.resize(1000, 800)
        self.open()
        results = self.results
        seen = [card.item.id for card in results.cards]
        for number in range(2, 16):
            results.pager.next.click()
            self.assertTrue(pump(lambda: self.whole(number), 10.0))
            seen += [card.item.id for card in results.cards]
            self.assertEqual(len(results.cards), 24)
        self.assertEqual(len(set(seen)), 24 * 15, "no mod twice across the pages")
        self.assertEqual([body["page"] for body in self.searches()], list(range(1, 31)), "each server page once")
        pump(lambda: False, 0.1)
        self.workshop.browse("", results.sort, (), 31)
        self.workshop.browse("", results.sort, (), 32)
        bar = self.scroll.verticalScrollBar()

        def turn_and_scroll():
            results.pager.next.click()
            steps = iter(range(0, 1200, 30))

            def step():   # a scroll step every 20 ms down the page, the pause checks between them
                value = next(steps, None)
                if value is not None:
                    bar.setValue(min(value, bar.maximum()))
                    QTimer.singleShot(20, step)

            QTimer.singleShot(5, step)

        stalls = self.watched(turn_and_scroll, lambda: self.whole(16) and bar.value() >= min(1170, bar.maximum()),
                              longest=8.0)
        pump(self.settled, 3.0)
        self.assertEqual(len(results.cards), 24)
        self.assertEqual(stalls, [], f"a frame was held: {[(s.ms, s.what, s.where) for s in stalls]}")
        # A batch lays out only its own block of cards, never all of them again
        self.assertEqual(len(results.blocks), -(-len(results.cards) // wr.BLOCK))
        self.assertTrue(all(grid.count() <= wr.BLOCK for _host, grid in results.blocks))
        self.assertEqual([results.block_of(card).getItemPosition(results.block_of(card).indexOf(card))[:2]
                          for card in results.cards[12:16]], [(0, 0), (0, 1), (1, 0), (1, 1)])
        # A scroll pause looks only at the cards near the window, not at all of them
        for card in results.cards:
            card.pictured = False
        looked = []
        real_map = wr.BrowseCard.mapTo
        bar.setValue(bar.maximum() // 2)
        APP.processEvents()
        with mock.patch.object(wr.BrowseCard, "mapTo", lambda card, *a: looked.append(card) or real_map(card, *a)):
            results.look_around()
        self.assertTrue(looked)
        self.assertLess(len(looked), 40, "only the cards near the window")
        # A picture that arrives finds its card without going through every card
        arrived = self.pictures.want.call_args.args[4]

        class Counted(list):
            walks = 0

            def __iter__(self):
                Counted.walks += 1
                return super().__iter__()

        results.cards = Counted(results.cards)
        last = results.cards[-1]
        arrived(last.item.id, mod_pixmap())
        self.assertEqual(Counted.walks, 0)
        self.assertTrue(last.placeholder.isHidden(), "the picture is on its card")


class ServerFields(unittest.TestCase):
    def test_new_item_fields_are_read_and_odd_ones_count_as_missing(self):
        row = dict(search_catalog()[0])
        item = ws.server_item(row)
        self.assertEqual((item.author, item.subscribers, item.votes_up), ("Maker 0", 1_000_000, 900))
        self.assertEqual(item.tags, ("Mod", "Creatures", "Map"))
        self.assertEqual(item.summary, "Structures Plus (S+): a made-up summary.")
        odd = dict(row, author=5, subscriptions="many", votesUp=-1, voteScore=3, tags="x", requires=[1, "731604991"],
                   createdAt=7, summary=None, views=True, favorites=2.5)
        item = ws.server_item(odd)
        self.assertIsNotNone(item, "an odd new field never drops the item")
        self.assertEqual((item.author, item.subscribers, item.votes_up, item.vote_score, item.tags, item.created,
                          item.summary, item.views, item.favorites),
                         ("", None, None, None, (), None, "", None, None))
        self.assertEqual(item.requires, ("731604991",))
        bare = {key: row[key] for key in ("id", "found", "title", "appMatches", "banned")}
        self.assertEqual(ws.server_item(bare).title, "Structures Plus (S+)", "an answer without them still reads")

    def test_rating_words(self):
        self.assertEqual(ws.shown_rating(ws.WorkshopItem("1", "x", votes_up=90, votes_down=10)), "90% liked")
        self.assertEqual(ws.shown_rating(ws.WorkshopItem("1", "x", votes_up=2, votes_down=1)), "")
        self.assertEqual(ws.shown_rating(ws.WorkshopItem("1", "x", vote_score=0.874)), "Rated 87%")
        self.assertEqual(ws.shown_rating(ws.WorkshopItem("1", "x")), "")

    def test_common_tags_skip_the_generic_and_the_rare(self):
        items = [ws.WorkshopItem(str(i), "x", tags=("Mod", "Maps" if i % 2 else "Creatures")) for i in range(10)]
        items.append(ws.WorkshopItem("99", "x", tags=("Mod", "Once")))
        self.assertEqual(ws.common_tags(items), ("Creatures", "Maps"))



class MembersRead(unittest.TestCase):
    """build23 review: Browse's "In <list>" reads were capped per call only. Each read's changed read the next
    MEMBERS_MOST again (30 lists gave 24 modlists/get), and the lists a refusal left were never read again."""

    def setUp(self):
        from tests import test_mods_page as tmp
        self.tmp = tmp
        self.base = tmp.MyLists("test_a_mods_details_open_from_browse")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.view, self.model, self.server = self.base.view, self.base.view.model, self.base.server

    def gets(self):
        return [body["id"] for path, body in self.server.calls if path == "modlists/get"]

    def lists(self, count):
        return [self.base.api.save(name=f"List {n}", mods=[self.tmp.S_PLUS]) for n in range(count)]

    def open_browse(self):
        self.view.show_tab("mine")
        self.view.show_tab("browse")

    def test_many_lists_make_at_most_twelve_reads_in_all(self):
        self.lists(30)
        self.view.refresh()
        self.view.show_tab("browse")
        for _ in range(5):
            self.view.render()
        self.assertEqual(len(self.gets()), self.model.MEMBERS_MOST)
        self.assertEqual(len(set(self.gets())), self.model.MEMBERS_MOST, "each list once")
        self.open_browse()   # opening Browse again reads no more for the same lists
        self.assertEqual(len(self.gets()), self.model.MEMBERS_MOST)

    def test_a_refused_read_is_tried_again_only_when_browse_opens_again(self):
        made = self.lists(3)
        self.view.show_tab("mine")
        self.server.fail["modlists/get"] = (429, {"error": "rate_limited", "retryAfterSec": 30})
        self.view.show_tab("browse")
        for _ in range(5):
            self.view.render()
        self.assertEqual(len(self.gets()), 1, "a refusal stops the rest, and nothing loops")
        self.assertEqual(self.model._members_asked, set(), "nothing counts as read that wasn't")
        self.open_browse()
        self.assertEqual(len(self.gets()), 4)
        self.assertEqual(set(self.gets()[1:]), {item.id for item in made})
        self.assertEqual(set(self.model.known), {item.id for item in made})
        for _ in range(3):
            self.view.render()
        self.assertEqual(len(self.gets()), 4, "read once per revision")

    def test_a_list_edited_while_it_was_read_keeps_the_newer_copy(self):
        from dataclasses import replace
        from sharever_connect.views import mods_page
        item, = self.lists(1)
        self.view.show_tab("mine")
        held = []
        with mock.patch.object(mods_page, "read_later", lambda owner, key, work, done: held.append((work, done))):
            self.assertTrue(self.model.read_members())
        (work, done), = held
        answer = work()   # the read, revision 1
        newer = replace(self.model.known.get(item.id) or answer[0][0], revision=2, name="Edited here")
        self.model.known = {**self.model.known, item.id: newer}   # saved here meanwhile (revision 2)
        done(answer)
        self.assertIs(self.model.known[item.id], newer, "the older copy read before never overwrites it")
        self.assertIn((item.id, 1), self.model._members_asked)


if __name__ == "__main__":
    unittest.main()


class OnTheModsPage(unittest.TestCase):
    """The Mods page turns browsing on; the Create world step and a list's own search keep the plain search."""

    def test_browse_opens_with_mods_and_marks_the_ones_in_your_lists(self):
        from tests import test_mods_page as tmp
        base = tmp.MyLists("test_a_mods_details_open_from_browse")
        base.setUp()
        self.addCleanup(base.doCleanups)
        server = base.server
        with mock.patch.object(ws, "_server", ws.ServerWorkshop(server.route, NoPage())):
            base.api.save(name="Starter", mods=[tmp.S_PLUS])
            view = base.view
            view.show_tab("mine")
            view.open_list(view.model.lists["mine"].lists[0])   # read here: the page now knows what it holds
            view.close_list()
            view.show_tab("browse")
            view.show()
            self.addCleanup(view.hide)
            self.assertTrue(pump(lambda: len(view.search.cards) >= 12 and not view.search.queue))
            self.assertTrue(view.search.browse)
            self.assertTrue(view.intro.isHidden(), "mods are listed: no Find a mod hint")
            held = next(card for card in view.search.cards if card.item.id == tmp.S_PLUS.id)
            self.assertEqual(held.in_list.text.text(), "In Starter")
            self.assertTrue(all(card.in_list is None for card in view.search.cards if card is not held))

    def test_the_create_world_picker_keeps_the_plain_search(self):
        from sharever_connect.views.mod_picker import ModPicker
        picker = ModPicker(lookup=lambda ids: {}, workshop=NoPage())
        self.addCleanup(picker.deleteLater)
        self.assertFalse(picker.search.browse)
        self.assertFalse(hasattr(picker.search, "sort_tabs"))


class BoardCards(BrowseBase):
    """Board M01, as changed on 23 Dec: each card's picture, name, grey facts, Installed, In My mods and its three
    buttons. The white summary line is gone from the card (it is in Details)."""

    def setUp(self):
        super().setUp()
        self.worlds = []
        self.results.on_world = self.worlds.append
        self.results.installed = lambda mod_id: mod_id == "839162288"

    def test_a_card_has_size_update_badges_and_buttons_and_no_summary(self):
        self.open()
        primal = next(card for card in self.results.cards if card.item.title == "Primal Fear")
        self.assertIsInstance(primal, wr.BrowseCard)
        self.assertRegex(primal.facts.text(), r"^1.9 MB · Updated \S")
        self.assertIn("subscribers", primal.facts.text())
        from PySide6.QtWidgets import QLabel
        self.assertFalse(hasattr(primal, "summary"), "no white description line on a card")
        self.assertNotIn("Primal Fear: a made-up summary.", [child.text() for child in primal.findChildren(QLabel)])
        self.assertEqual(primal.installed_pill.text.text(), "Installed")
        self.assertIsNone(primal.in_list)
        self.assertEqual([primal.button.text(), primal.world_button.text(), primal.more.text()],
                         ["Add to list", "Add to world", "Details"])
        primal.world_button.click()
        self.assertEqual(self.worlds, [primal.item])
        plus = next(card for card in self.results.cards if card.item.id == "731604991")
        self.assertIsNone(plus.installed_pill)
        self.assertEqual(plus.in_list.text.text(), "In My mods")

    def test_installed_adds_no_line_so_cards_in_a_row_line_up(self):
        """22 Dec (shot 01): the Installed pill had a line of its own under the facts, so its card was taller than
        the one beside it and that one showed an empty band above its buttons. The pill sits on the title line."""
        from PySide6.QtCore import QPoint
        item = ws.WorkshopItem("731604991", "Snap Builder Plus", "Maker", 1_000_000, 977 * 1024, 1_700_000_000, "",
                               votes_up=99, votes_down=1, vote_score=0.99,
                               summary="Better building: snap points, pull to place, and a lot more structures.")
        heights, cards = {}, {}
        for installed in (False, True):
            card = wr.BrowseCard(item, installed=installed)
            self.addCleanup(card.deleteLater)
            card.resize(441, 200)
            card.show()
            APP.processEvents()
            heights[installed] = card.layout().totalHeightForWidth(441)
            self.assertGreaterEqual(card.title.width(), card.title.fontMetrics().horizontalAdvance(item.title),
                                    "a short name stays on one line")
            cards[installed] = card
        self.assertEqual(heights[True], heights[False], "Installed adds no line")
        card = cards[True]
        pill = card.installed_pill
        self.assertTrue(pill.isVisibleTo(card))
        title_top = card.title.mapTo(card, QPoint(0, 0)).y()
        self.assertLess(pill.mapTo(card, QPoint(0, 0)).y(), title_top + card.title.height(), "on the title line")
        self.assertGreater(pill.mapTo(card, QPoint(0, 0)).x(), card.title.mapTo(card, QPoint(0, 0)).x())

    def test_one_column_at_760_and_two_above(self):
        self.open()
        self.results.resize(760, 800)
        self.assertEqual(self.results.columns, 1)
        self.assertEqual(self.results.grid.getItemPosition(1)[:2], (1, 0))
        self.results.resize(900, 800)
        self.assertEqual(self.results.columns, 2)

    def test_the_placeholder_and_a_pasted_id_or_link_show_that_mod(self):
        self.open()
        self.assertEqual(self.results.field.placeholderText(), "Search by name, ID or Workshop link")
        self.results.field.setText("https://steamcommunity.com/sharedfiles/filedetails/?id=839162288")
        pump(lambda: self.settled() and len(self.results.cards) == 1)
        self.assertEqual([card.item.title for card in self.results.cards], ["Primal Fear"])
        self.assertEqual(self.server.calls[-1], ("mods/lookup", {"gameId": "ark_se", "ids": ["839162288"]}))
        self.assertTrue(self.results.sort_row.isHidden(), "one mod by ID: no sort")
        self.assertEqual(self.results.cards[0].item.description,
                         "Primal Fear: a made-up summary.\n\nThe full made-up description.")
        self.results.field.setText("1111111111")   # not an ARK item: Steam doesn't confirm it
        pump(lambda: self.settled() and not self.results.cards)
        self.assertEqual(self.results.status.text(), "No ARK mod has that ID. Check the number or the link.")

    def test_no_words_mention_a_paste_field_where_there_is_none(self):
        for browse in (False, True):
            self.assertNotIn("below", wr.no_results_words(browse, paste_below=False))
            self.assertNotIn("below", wr.unavailable_words(browse, paste_below=False))
        self.assertIn("below", wr.no_results_words(False, paste_below=True))
        self.assertEqual(wr.end_words(30, ("Map",)), wr.MAPS_END)
        self.assertNotEqual(wr.end_words(30, ("Map",), "primal"), wr.MAPS_END)
        self.assertNotEqual(wr.end_words(30, ("Map", "Creatures")), wr.MAPS_END)
        one = wr.no_results_words(True, tags=("Map",))
        self.assertNotIn("all of these", one)
        self.assertIn("right now", one)
        self.assertEqual(wr.unavailable_words(False, True), ws.UNAVAILABLE)
        self.assertEqual(wr.unavailable_words(True, False, ws.RATE_LIMITED), ws.RATE_LIMITED)


class PageButtonsAndDialogs(unittest.TestCase):
    """Import a Steam Collection, Build a pack and Add to world on the Mods page."""

    def setUp(self):
        from tests import test_mods_page as tmp
        self.tmp = tmp
        self.base = tmp.MyLists("test_a_mods_details_open_from_browse")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.view, self.server = self.base.view, self.base.server
        patcher = mock.patch.object(ws, "_server", ws.ServerWorkshop(self.server.route, NoPage()))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_import_and_build_sit_beside_the_search_and_build_is_the_main_button(self):
        row = self.view.search.field_row
        beside = [row.itemAt(index).widget() for index in range(row.count())]
        self.assertEqual(beside, [self.view.search.field, self.view.import_button, self.view.build_button])
        self.assertEqual(self.view.import_button.text(), "Import a Steam Collection")
        self.assertEqual((self.view.build_button.text(), self.view.build_button.property("kind")),
                         ("Build a pack · Beta", "primary"))
        self.assertTrue(self.view.ai.build_button.isHidden(), "no second Build a pack up top")
        self.view.build_button.click()
        self.assertIsNotNone(self.view.ai.screen, "the Builder opens")

    def test_a_collection_is_previewed_with_its_count_and_added_to_a_list(self):
        from sharever_connect.views import mods_browse
        self.server.collections["900000001"] = ["731604991", "1111111111", "839162288", "2222222222", "99999999"]
        dialog = mods_browse.ImportCollection(None, ws.provider(), self.view.add_mods)
        self.addCleanup(dialog.deleteLater)
        dialog.field.setText("not a link")
        dialog.look_up()
        self.assertEqual(dialog.note.text.text(), mods_browse.NOT_A_COLLECTION)
        dialog.field.setText("https://steamcommunity.com/sharedfiles/filedetails/?id=900000001")
        dialog.look_up()
        pump(lambda: bool(dialog.found), 2.0)
        self.assertEqual([item.title for item in dialog.found], ["Structures Plus (S+)", "Primal Fear"],
                         "what Steam doesn't confirm as an ARK mod is left out")
        self.assertEqual(dialog.count.text(), "2 mods to add")
        self.assertEqual(dialog.confirm_button.text(), "Add 2 mods to list")
        dialog.accept()
        saved = next(item for item in self.server.lists.values())
        self.assertEqual([mod["id"] for mod in saved["mods"]], ["731604991", "839162288"])
        self.assertEqual(saved["name"], "My mods")
        self.server.collections["900000002"] = []
        dialog = mods_browse.ImportCollection(None, ws.provider(), self.view.add_mods)
        self.addCleanup(dialog.deleteLater)
        dialog.field.setText("900000002")
        dialog.look_up()
        pump(lambda: bool(dialog.note.text.text()), 2.0)
        self.assertEqual(dialog.note.text.text(), mods_browse.NO_COLLECTION)
        self.assertFalse(dialog.confirm_button.isEnabled())

    def test_add_to_world_puts_the_mod_after_the_worlds_own_once(self):
        from sharever_connect.views import mods_browse
        site = self.base.site
        site.mods = [{"id": "893735676", "enabled": True}]
        item = ws.WorkshopItem("839162288", "Primal Fear")
        dialog = mods_browse.AddToWorld(None, self.view.model, item, self.view.toast)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.confirm_button.isEnabled(), "the one world is chosen")
        self.assertIn("Primal Fear is added after Primal Sunday’s other mods", dialog.what.text.text())
        dialog.accept()
        self.assertEqual([mod["id"] for mod in site.mods], ["893735676", "839162288"])
        self.assertEqual(site.calls[-1][1]["expectedRevision"], 4)
        self.assertEqual(self.base.toasts[-1][0], "Added to world")
        again = mods_browse.AddToWorld(None, self.view.model, item, self.view.toast)
        self.addCleanup(again.deleteLater)
        again.accept()
        self.assertEqual(again.status.text.text(), "Primal Fear is already in this world.")
        self.assertEqual(len(site.mods), 2)

    def test_add_to_world_answering_after_the_dialog_closed_does_nothing(self):
        import shiboken6
        from sharever_connect.views import mods_browse
        held = []
        item = ws.WorkshopItem("839162288", "Primal Fear")
        dialog = mods_browse.AddToWorld(None, self.view.model, item, self.view.toast)
        with mock.patch.object(mods_browse, "add_to_world", lambda model, world, item, done, **k: held.append(done)):
            dialog.accept()
        shiboken6.delete(dialog)
        toasts = len(self.base.toasts)
        held[0]("The world changed meanwhile.")   # neither raises on the closed dialog
        held[0](None)
        self.assertEqual(len(self.base.toasts), toasts)


class NarrowingWindow(unittest.TestCase):
    """22 Dec (x15): Browse open at a 1280 window, then the window narrowed to 1024: the two columns stayed, the
    page grew wider than the window and was cut at its right edge ("Enter a code" as "Ent", "Build a pack" as
    "Bui", the right column of cards cut). The columns follow the room the window gives, not the results' own
    width, which two columns held up."""

    def test_browse_goes_to_one_column_and_fits_when_the_window_narrows(self):
        from PySide6.QtCore import Qt

        from tests import test_mods_page as tmp
        from tests.test_no_clipping import cut_across
        base = tmp.MyLists("test_a_mods_details_open_from_browse")
        base.setUp()
        self.addCleanup(base.doCleanups)
        with mock.patch.object(ws, "_server", ws.ServerWorkshop(base.server.route, NoPage())):
            view = base.view
            scroll = QScrollArea()   # as the window holds a page: down, never across
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(view)
            self.addCleanup(scroll.deleteLater)
            self.addCleanup(scroll.hide)
            scroll.resize(1000, 740)   # the page's room at a 1280x800 window
            scroll.show()
            view.show_tab("browse")
            results = view.search
            self.assertTrue(pump(lambda: len(results.cards) >= 12 and not results.queue))
            self.assertEqual(results.columns, 2, "two columns at 1280")
            for window, room in ((1024, 744), (900, 832)):   # the sidebar folds to icons under 940
                with self.subTest(window=window):
                    scroll.resize(room, 740)
                    pump(lambda: False, 0.3)
                    self.assertEqual(results.columns, 1, f"one column at a {window} window")
                    self.assertLessEqual(view.width(), scroll.viewport().width(), "the page fits its window")
                    cut = [problem for problem in cut_across(view) if problem.startswith(("cut button",
                                                                                           "cut by its box"))]
                    self.assertEqual(cut, [])
            scroll.resize(1000, 740)
            pump(lambda: False, 0.3)
            self.assertEqual(results.columns, 2, "two again once the window is wide")


class CardTitles(unittest.TestCase):
    """22 Dec (shot 01 at 1024): with Installed and "In Ragnarok Feral Tiers" on its title line, a card's name was
    squeezed to "Sna / Buil / Plus". The name keeps its whole width on one line, or the pills go under it."""

    def test_the_name_is_never_broken_inside_a_word_by_the_pills(self):
        from PySide6.QtCore import QPoint
        apply_theme(APP)
        item = ws.WorkshopItem("731604991", "Snap Builder Plus", "Maker", 1_000_000, 977 * 1024, 1_700_000_000, "",
                               summary="Better building: snap points, pull to place, and a lot more structures.")
        # 23 Dec: the card's own least width (the grid never makes one narrower: its picture and its buttons on
        # one row), two a row at 1280 and one a row at 1024. Installed keeps the top right corner now, so the
        # name's line is the room beside the picture less that pill.
        least = wr.BrowseCard(item, in_list="In Ragnarok Feral Tiers", installed=True)
        self.addCleanup(least.deleteLater)
        for width in (least.least_width(), 441, 671):
            with self.subTest(width=width):
                card = wr.BrowseCard(item, in_list="In Ragnarok Feral Tiers", installed=True)
                self.addCleanup(card.deleteLater)
                card.resize(width, 200)
                card.show()
                APP.processEvents()
                card.resize(width, card.layout().totalHeightForWidth(width))
                APP.processEvents()
                title = card.title
                metrics = title.fontMetrics()
                widest = max(metrics.horizontalAdvance(word) for word in item.title.split())
                self.assertGreaterEqual(title.width(), widest, "never a word broken")
                self.assertGreaterEqual(title.width(), min(metrics.horizontalAdvance(item.title),
                                                           card.words_room() - card.installed_pill.width() - 8),
                                        "the whole name on one line, else the whole line beside Installed")
                for pill in (card.installed_pill, card.in_list):
                    box = pill.geometry().translated(pill.parentWidget().mapTo(card, QPoint(0, 0)))
                    name = title.geometry().translated(title.parentWidget().mapTo(card, QPoint(0, 0)))
                    self.assertFalse(box.intersects(name), "a pill never over the name")
                    self.assertLessEqual(box.right(), card.width() - card.MARGIN, "inside the card")


class PillsFromTheStart(unittest.TestCase):
    """22 Dec (shots 01 and 14): "In Ragnarok Feral Tiers" came only once a list had been opened, so a card grew
    when its pill arrived. Your lists are read for Browse (once per revision), and the first cards wait for them,
    so each card has its pill when it first shows."""

    def test_a_card_has_its_in_list_pill_when_it_is_made(self):
        from tests import test_mods_page as tmp
        base = tmp.MyLists("test_a_mods_details_open_from_browse")
        base.setUp()
        self.addCleanup(base.doCleanups)
        made = []
        real_init = wr.BrowseCard.__init__

        def init(card, item, *args, **kwargs):
            made.append((item.id, kwargs.get("in_list", "")))
            real_init(card, item, *args, **kwargs)

        with mock.patch.object(ws, "_server", ws.ServerWorkshop(base.server.route, NoPage())), \
                mock.patch.object(wr.BrowseCard, "__init__", init):
            base.api.save(name="Starter", mods=[tmp.S_PLUS])   # never opened on this screen
            view = base.view
            view.refresh()   # the page opening: your lists are read
            view.show_tab("browse")
            view.show()
            self.addCleanup(view.hide)
            self.assertTrue(pump(lambda: len(view.search.cards) >= 12 and not view.search.queue))
            self.assertIn((tmp.S_PLUS.id, "In Starter"), made, "made with its pill")
            gets = [body["id"] for path, body in base.server.calls if path == "modlists/get"]
            view.render()
            again = [body["id"] for path, body in base.server.calls if path == "modlists/get"]
            self.assertEqual(again, gets, "a list read once per revision")

    def test_the_cards_come_anyway_when_the_lists_take_long(self):
        apply_theme(APP)
        server = FakeModsServer()
        results = wr.WorkshopResults(lambda _id: False, ws.ServerWorkshop(server.route, NoPage()), mock.MagicMock(),
                                     "Add to list", "Details", browse=True, lists_loading=lambda: True)
        results.pictures.cached.return_value = None
        self.addCleanup(results.deleteLater)
        results.resize(1000, 900)
        results.show()
        start = time.monotonic()
        self.assertTrue(pump(lambda: len(results.cards) >= 12, longest=5.0))
        self.assertGreaterEqual(time.monotonic() - start, wr.HOLD_MS / 1000 - 0.2, "they waited for the lists")
