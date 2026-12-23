"""Mods > Browse in numbered pages (23 Dec, the owner: "only 60 mods? Make pages"; loading more on scroll jumped and
left a ghost):

- a page of Browse is 24 mods, the server's pages 2p-1 and 2p, shown once both are in, each mod once;
- the pager under them, "‹ Previous 1 2 3 … N Next ›": N from mods/search's ``total`` when it has one (read
  tolerantly), else the pages seen so far and Next while more follow;
- a page turns in one crossfade from the top: the window stays as it was, pixel for pixel, until the page is
  whole under it; nothing jumps and nothing half made shows;
- a filter, sort or search change goes back to page 1; "That's all · N mods" is on the true last page only; the
  server's page 100 (Browse's 50) is the limit.

Only the local fake of sharever.app's mods/search answers; nothing reaches the network."""

import time
import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QRect

from sharever_connect import workshop_search as ws
from sharever_connect.views import workshop_results as wr
from tests.fake_mods_server import FakeModsServer, search_catalog
from tests.test_mods_browse import APP, NoPage, pump
from tests.test_mods_browse_cards import SwapBase


def by_subscribers(rows):
    return [row["id"] for row in sorted(rows, key=lambda row: -(row["subscriptions"] or 0))]


class Entries(unittest.TestCase):
    def test_the_numbers_a_pager_shows(self):
        gap = None
        for current, last, shown in ((1, 1, [1]), (1, 2, [1, 2]), (1, 3, [1, 2, 3]), (1, 50, [1, 2, 3, gap, 50]),
                                     (2, 50, [1, 2, 3, gap, 50]), (3, 50, [1, 2, 3, 4, gap, 50]),
                                     (4, 50, [1, 2, 3, 4, 5, gap, 50]), (5, 50, [1, gap, 4, 5, 6, gap, 50]),
                                     (25, 50, [1, gap, 24, 25, 26, gap, 50]), (47, 50, [1, gap, 46, 47, 48, 49, 50]),
                                     (49, 50, [1, gap, 48, 49, 50]), (50, 50, [1, gap, 48, 49, 50]),
                                     (4, 7, [1, 2, 3, 4, 5, 6, 7]), (2, 2, [1, 2])):
            with self.subTest(current=current, last=last):
                self.assertEqual(wr.page_entries(current, last), shown)
        for last in range(1, 51):
            for current in range(1, last + 1):
                entries = wr.page_entries(current, last)
                numbers = [number for number in entries if number is not None]
                self.assertEqual(numbers, sorted(set(numbers)))
                self.assertLessEqual(len(numbers), wr.Pager.SLOTS)
                self.assertTrue({1, current, last} <= set(numbers))
                self.assertLessEqual(entries.count(None), 2)

    def test_the_pager_names_its_buttons_and_takes_no_tab_focus(self):
        from sharever_connect.components import apply_theme
        apply_theme(APP)
        pager = wr.Pager()
        self.addCleanup(pager.deleteLater)
        picked = []
        pager.picked.connect(picked.append)
        self.assertEqual((pager.previous.text(), pager.next.text()), ("‹ Previous", "Next ›"),
                         "an arrow always has its word")
        for made in [pager.previous, pager.next] + pager.numbers:
            self.assertEqual(made.focusPolicy().value, 0, "NoFocus")
        for current in range(1, 51):
            pager.set(current, 50)
            self.assertEqual(pager.shown_numbers(), ["…" if n is None else n for n in wr.page_entries(current, 50)])
            now = [made for made in pager.numbers if not made.isHidden() and made.property("kind") == "primary"]
            self.assertEqual([made.number for made in now], [current], "only the page shown is marked")
            self.assertEqual(now[0].accessibleName(), f"Page {current}, shown now")
            self.assertEqual(pager.previous.isEnabled(), current > 1)
            self.assertEqual(pager.next.isEnabled(), current < 50)
        pager.set(5, 50)
        pager.next.click()
        pager.previous.click()
        shown = {made.number: made for made in pager.numbers if not made.isHidden()}
        shown[50].click()
        shown[5].click()   # the page shown: nothing
        self.assertEqual(picked, [6, 4, 50])
        pager.set(3, 3, more=True)   # no total: the pages seen, and Next while more follow
        self.assertEqual(pager.shown_numbers(), [1, 2, 3])
        self.assertTrue(pager.next.isEnabled())
        pager.next.click()
        self.assertEqual(picked[-1], 4)
        pager.set(3, 3)
        self.assertFalse(pager.next.isEnabled())

    def test_a_long_pager_wraps_in_a_narrow_window_and_cuts_nothing(self):
        from sharever_connect.components import apply_theme
        from tests.test_no_clipping import clipped
        apply_theme(APP)
        pager = wr.Pager()
        self.addCleanup(pager.deleteLater)
        pager.set(25, 50)
        for width in (900, 420, 260):
            with self.subTest(width=width):
                pager.resize(width, pager.layout().heightForWidth(width))
                pager.show()
                for _ in range(3):
                    APP.processEvents()
                shown = [pager.previous, pager.next] + [made for made in pager.numbers if not made.isHidden()]
                for made in shown:
                    self.assertTrue(pager.rect().contains(made.geometry()), f"{made.text()} at {width}")
                    self.assertGreaterEqual(made.width(), made.sizeHint().width())
                self.assertEqual(clipped(pager), [])


class TheModel(unittest.TestCase):
    def setUp(self):
        self.server = FakeModsServer()
        self.server.catalog = search_catalog(60)
        self.workshop = ws.ServerWorkshop(self.server.route, NoPage())

    def pages(self):
        return [body["page"] for path, body in self.server.calls if path == "mods/search"]

    def test_a_view_is_two_server_pages_in_order_each_mod_once(self):
        first = ws.browse_view(self.workshop, "", "subscribed", (), 1)
        self.assertEqual(self.pages(), [1, 2])
        self.assertEqual([item.id for item in first.items], by_subscribers(self.server.catalog)[:24])
        self.assertEqual((first.view, first.has_next, first.total, first.failed), (1, True, 60, ""))
        third = ws.browse_view(self.workshop, "", "subscribed", (), 3)
        self.assertEqual(self.pages(), [1, 2, 5], "60 mods end on the server's page 5: no page 6 is asked")
        self.assertEqual([item.id for item in third.items], by_subscribers(self.server.catalog)[48:])
        self.assertFalse(third.has_next)
        self.assertEqual((ws.VIEW_SIZE, ws.MAX_VIEW), (24, 50))
        # A mod the server repeats on the second page (the list moved between the two reads) shows once
        half = self.workshop.browse("", "subscribed", (), 1)
        again = ws.BrowsePage(half.items[-3:] + self.workshop.browse("", "subscribed", (), 2).items, True, 2,
                              "subscribed")
        with mock.patch.object(self.workshop, "browse", lambda text, sort, tags, page: half if page == 1 else again):
            mixed = ws.browse_view(self.workshop, "", "subscribed", (), 1)
        self.assertEqual([item.id for item in mixed.items], by_subscribers(self.server.catalog)[:24])

    def test_the_second_page_is_not_asked_when_the_first_is_the_last(self):
        self.server.catalog = search_catalog(30)
        view = ws.browse_view(self.workshop, "", "subscribed", (), 2)
        self.assertEqual(self.pages(), [3], "page 3 says nothing follows: page 4 isn't asked")
        self.assertEqual((len(view.items), view.has_next), (6, False))

    def test_kept_only_asks_nothing(self):
        self.assertIsNone(ws.browse_view(self.workshop, "", "subscribed", (), 1, kept_only=True))
        self.workshop.browse("", "subscribed", (), 1)
        self.assertIsNone(ws.browse_view(self.workshop, "", "subscribed", (), 1, kept_only=True), "half is no page")
        self.workshop.browse("", "subscribed", (), 2)
        kept = ws.browse_view(self.workshop, "", "subscribed", (), 1, kept_only=True)
        self.assertEqual(len(kept.items), 24)
        self.assertEqual(self.pages(), [1, 2])

    def test_a_second_half_that_fails_leaves_the_first_and_says_so(self):
        real = self.workshop.browse

        def half(text, sort, tags, page):
            if page == 2:
                raise ws.SearchUnavailable(ws.RATE_LIMITED)
            return real(text, sort, tags, page)

        with mock.patch.object(self.workshop, "browse", half):
            view = ws.browse_view(self.workshop, "", "subscribed", (), 1)
        self.assertEqual((len(view.items), view.failed, view.has_next), (12, ws.RATE_LIMITED, True))
        with mock.patch.object(self.workshop, "browse", side_effect=ws.SearchUnavailable("")):
            with self.assertRaises(ws.SearchUnavailable):
                ws.browse_view(self.workshop, "", "subscribed", (), 1)

    def test_the_view_never_asks_past_the_servers_page_100(self):
        self.server.catalog = search_catalog(12 * 100 + 30)
        last = ws.browse_view(self.workshop, "", "subscribed", (), 50)
        self.assertEqual(self.pages(), [99, 100])
        self.assertEqual((len(last.items), last.has_next, last.total), (24, False, 1200))
        ws.browse_view(self.workshop, "", "subscribed", (), 51)   # clamped: the kept pages answer
        ws.browse_view(self.workshop, "", "subscribed", (), 999)
        self.assertEqual(self.pages(), [99, 100])
        self.assertEqual(self.server.do_mods_search({"gameId": "ark_se", "page": 101})[0], 400)

    def test_total_is_read_only_when_it_is_a_whole_number(self):
        self.assertEqual(self.workshop.browse("", "subscribed", (), 1).total, 60)
        for sent, read in ((None, None), (False, None), ("60", None), (-1, None), (2.5, None),
                           ([60], None), (0, 0), (37.0, 37), (1200, 1200)):
            with self.subTest(sent=sent):
                server = FakeModsServer()
                server.search_total = sent
                page = ws.ServerWorkshop(server.route, NoPage()).browse("", "subscribed", (), 1)
                self.assertEqual(page.total, read)
                self.assertEqual(len(page.items), 12, "an odd total never drops the page")
        self.assertIsNone(ws._count(True), "true is no number")
        self.assertEqual([ws.view_count(total) for total in (None, 0, 1, 24, 25, 48, 49, 1200, 5000)],
                         [None, 1, 1, 1, 2, 2, 3, 50, 50])


class PagerBase(SwapBase):
    mods = 12 * 40   # 480 mods: 20 pages of Browse

    def setUp(self):
        super().setUp()
        self.server.catalog = search_catalog(self.mods)

    def pages(self):
        return [body["page"] for body in self.searches()]

    def ids(self):
        return [card.item.id for card in self.results.cards]

    def number(self, number):
        return next(made for made in self.results.pager.numbers if not made.isHidden() and made.number == number)

    def turn(self, press):
        press()
        self.rest()


class Pages(PagerBase):
    def test_the_total_gives_the_pages_and_a_number_goes_straight_to_its_page(self):
        self.open()
        results, pager = self.results, self.results.pager
        self.assertTrue(pager.isVisibleTo(results))
        self.assertEqual(pager.shown_numbers(), [1, 2, 3, "…", 20], "480 mods: ceil(480 / 24) pages")
        self.assertFalse(pager.previous.isEnabled())
        self.assertEqual(self.pages(), [1, 2])
        order = by_subscribers(self.server.catalog)
        self.assertEqual(self.ids(), order[:24])
        self.turn(self.number(3).click)
        self.assertEqual(self.pages(), [1, 2, 5, 6], "page 3 is the server's pages 5 and 6")
        self.assertEqual(self.ids(), order[48:72])
        self.assertEqual(pager.shown_numbers(), [1, 2, 3, 4, "…", 20])
        self.turn(self.number(20).click)
        self.assertEqual(self.pages(), [1, 2, 5, 6, 39, 40])
        self.assertEqual(self.ids(), order[456:])
        self.assertEqual(pager.shown_numbers(), [1, "…", 18, 19, 20])
        self.assertFalse(pager.next.isEnabled())
        self.assertEqual(results.footer.text(), "That’s all · 480 mods")
        self.turn(pager.previous.click)
        self.assertEqual(results.view_page, 19)
        self.assertTrue(results.footer.isHidden(), "That's all is on the true last page only")
        self.turn(self.number(1).click)
        self.assertEqual(self.pages(), [1, 2, 5, 6, 39, 40, 37, 38], "page 1 is back from the kept pages")
        self.assertEqual(self.ids(), order[:24])

    def test_without_a_total_it_shows_the_pages_seen_and_next_while_more_follow(self):
        for sent in (False, None, "many"):
            with self.subTest(total=sent):
                self.server = FakeModsServer()
                self.server.catalog = search_catalog(60)
                self.server.search_total = sent
                self.workshop = ws.ServerWorkshop(self.server.route, NoPage())
                self.results._workshop = self.workshop
                self.results.query = None
                self.scroll.hide()
                self.open()
                results, pager = self.results, self.results.pager
                self.assertIsNone(results.total)
                self.assertEqual(pager.shown_numbers(), [1])
                self.assertTrue(pager.next.isEnabled() and pager.isVisibleTo(results))
                self.turn(pager.next.click)
                self.assertEqual(pager.shown_numbers(), [1, 2])
                self.assertTrue(pager.next.isEnabled())
                self.assertTrue(results.footer.isHidden())
                self.turn(pager.next.click)
                self.assertEqual(pager.shown_numbers(), [1, 2, 3])
                self.assertFalse(pager.next.isEnabled(), "hasNext is false: no Next")
                self.assertEqual(len(results.cards), 12)
                self.assertEqual(results.footer.text(), "That’s all · 60 mods")
                self.assertEqual(self.pages(), [1, 2, 3, 4, 5])
                self.turn(self.number(1).click)
                self.assertEqual(pager.shown_numbers(), [1, 2, 3], "the pages seen stay")
                self.assertTrue(results.footer.isHidden())

    def test_one_page_of_mods_has_no_pager(self):
        self.server.catalog = search_catalog(20)
        self.open()
        self.assertEqual(len(self.results.cards), 20)
        self.assertFalse(self.results.pager.isVisibleTo(self.results))
        self.assertEqual(self.results.footer.text(), "That’s all · 20 mods")
        self.assertEqual(self.pages(), [1, 2])

    def test_a_filter_a_sort_and_words_each_go_back_to_page_one(self):
        self.open()
        results = self.results
        changes = (("a filter", lambda: next(iter(results.chips.values())).click()),
                   ("a sort", lambda: results.sort_tabs.tabs["newest"].click()),
                   ("words", lambda: (results.field.setText("mod 1"), results.start())),
                   ("no words", lambda: results.field.setText("")))
        for what, change in changes:
            with self.subTest(change=what):
                self.turn(self.results.pager.next.click)
                self.assertEqual((results.view_page, results.pager.current), (2, 2))
                before = len(self.searches())
                self.turn(change)
                self.assertEqual((results.view_page, results.pager.current), (1, 1), what)
                asked = [body["page"] for body in self.searches()[before:]]
                self.assertIn(asked, ([1, 2], []), "page 1's own two halves, or its kept ones")
                self.assertFalse(results.pager.previous.isEnabled())
        self.assertEqual(results.query, ("", "newest", (next(iter(results.chips)),)))

    def test_typed_words_still_say_best_match_and_page_too(self):
        self.open()
        results = self.results
        results.field.setText("Test mod")
        self.turn(results.start)
        self.assertFalse(results.best_match.isHidden())
        self.assertEqual(results.best_match.text(), "Sorted by best match")
        self.assertEqual(len(results.cards), 24)
        self.assertEqual(self.searches()[-1]["sort"], "popular")
        self.turn(results.pager.next.click)
        self.assertEqual(results.view_page, 2)
        self.assertEqual([body["page"] for body in self.searches() if body["text"]], [1, 2, 3, 4])
        self.assertFalse(results.best_match.isHidden())

    def test_page_50_is_the_last_one_and_says_the_list_goes_on(self):
        self.server.catalog = search_catalog(12 * 100 + 30)
        self.open()
        results, pager = self.results, self.results.pager
        self.assertEqual(results.total, 1200, "the server's total stops at 1200")
        self.assertEqual(pager.shown_numbers(), [1, 2, 3, "…", 50])
        self.turn(self.number(50).click)
        self.assertEqual(self.pages(), [1, 2, 99, 100])
        self.assertEqual(len(results.cards), 24)
        self.assertFalse(pager.next.isEnabled())
        self.assertEqual(results.footer.text(), "That’s the first 1,200 mods · Search by name to find more")
        self.assertNotIn("That’s all", results.footer.text(), "more follow: this is not the true last page")
        results.go_to(51)
        results.go_to(400)
        pump(lambda: False, 0.2)
        self.assertEqual(results.view_page, 50)
        self.assertTrue(all(1 <= page <= 100 for page in self.pages()))
        self.assertEqual(self.pages(), [1, 2, 99, 100])

    def test_a_total_that_was_too_high_ends_on_the_page_that_has_mods(self):
        self.server.catalog = search_catalog(45)
        self.server.search_total = 72   # three pages by the total; the mods fill two
        self.open()
        results, pager = self.results, self.results.pager
        self.assertEqual(pager.shown_numbers(), [1, 2, 3])
        self.turn(self.number(3).click)
        self.assertEqual(results.view_page, 2, "the last page that has mods")
        self.assertEqual(len(results.cards), 21)
        self.assertEqual(pager.shown_numbers(), [1, 2])
        self.assertFalse(pager.next.isEnabled())
        self.assertEqual(results.footer.text(), "That’s all · 45 mods", "the mods there are, not the total's")


class Failing(PagerBase):
    def test_a_page_that_cannot_load_keeps_the_pager_and_try_again_brings_it(self):
        self.open()
        results, pager = self.results, self.results.pager
        with mock.patch.object(self.workshop, "browse", side_effect=ws.SearchUnavailable("")):
            self.turn(pager.next.click)
        self.assertEqual(results.cards, [])
        self.assertFalse(results.status.isHidden())
        self.assertTrue(results.retry.isVisibleTo(results))
        self.assertTrue(pager.isVisibleTo(results), "the way back stays")
        self.assertEqual((pager.current, pager.previous.isEnabled()), (2, True))
        results.retry.click()
        self.rest()
        self.assertEqual(self.ids(), by_subscribers(self.server.catalog)[24:48])
        self.assertTrue(results.retry.isHidden())
        self.assertEqual(results.status.text(), "")

    def test_half_a_page_shows_and_try_again_adds_the_other_half_under_it(self):
        self.open()
        results = self.results
        real = self.workshop.browse

        def half(text, sort, tags=(), page=1):
            if page == 4:
                raise ws.SearchUnavailable("")
            return real(text, sort, tags, page)

        with mock.patch.object(self.workshop, "browse", half):
            self.turn(results.pager.next.click)
        order = by_subscribers(self.server.catalog)
        self.assertEqual(self.ids(), order[24:36])
        self.assertEqual(results.footer.text(), wr.MORE_FAILED)
        self.assertTrue(results.retry.isVisibleTo(results))
        kept = list(results.cards)
        results.retry.click()
        self.rest()
        self.assertEqual(self.ids(), order[24:48], "the missing half under the first, each mod once")
        self.assertEqual(results.cards[:12], kept, "the cards that were there stay")
        self.assertTrue(results.retry.isHidden())
        self.assertTrue(results.footer.isHidden())
        self.assertEqual(self.pages(), [1, 2, 3, 4])


class OneCrossfadeAPage(PagerBase):
    def watch_turn(self, press):
        """Follow a page turn at every turn of the event loop."""
        results, bar, view = self.results, self.scroll.verticalScrollBar(), self.scroll.viewport()
        seen = []

        def look():
            swap = results.swap
            seen.append({"phase": swap.phase, "cards": len(results.cards), "queue": len(results.queue),
                         "loading": results.loading, "level": swap.level, "shown": swap.isVisible(),
                         "bar": bar.value(), "over": swap.parentWidget() is view,
                         "covers": swap.geometry() == view.rect(), "area": QRect(self.scroll.geometry())})

        press()
        look()
        end = time.monotonic() + 3.0
        from tests.test_ui import settle_reads
        while time.monotonic() < end:
            settle_reads(APP, 0.01)
            APP.processEvents()
            look()
            if results.swap.phase == "idle" and self.settled():
                break
        return seen

    def one_turn(self, press, cards=24):
        results = self.results
        old = self.ids()
        area = QRect(self.scroll.geometry())
        seen = self.watch_turn(press)
        self.assertEqual(results.swap.phases, ["hold", "fade", "idle"], "one hold, one fade, then gone")
        self.assertEqual(seen[0]["phase"], "hold", "the still is up within the click")
        holding = [look for look in seen if look["phase"] == "hold"]
        fading = [look for look in seen if look["phase"] == "fade"]
        self.assertTrue(holding and fading)
        for look in holding:
            self.assertTrue(look["shown"] and look["level"] == 1.0, "whole while the page is made")
            self.assertTrue(look["over"] and look["covers"], "over the whole window the page scrolls in")
        # Nothing half made is ever seen: the still only starts to go once the page's cards are all there
        self.assertEqual((fading[0]["cards"], fading[0]["queue"], fading[0]["loading"]), (cards, 0, False))
        levels = [look["level"] for look in fading]
        self.assertEqual(levels, sorted(levels, reverse=True), "it only fades out, in one go")
        for look in seen:
            self.assertEqual(look["bar"], 0, "the page is at its top from the click on: under the still")
            self.assertEqual(look["area"], area, "the scroll area doesn't move or resize")
        self.assertFalse(results.swap.isVisible())
        self.assertIs(results.swap.parentWidget(), results, "the still is back with its results")
        self.assertEqual((results.grid_host.minimumHeight(), results.minimumHeight()), (0, 0))
        self.assertEqual(len(results.cards), cards)
        self.assertFalse(set(self.ids()) & set(old), "the page's own mods, none of the last page's")
        return seen

    def test_next_from_the_end_of_the_list_is_one_crossfade_from_the_top(self):
        self.open()
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.rest()
        self.assertGreater(bar.value(), 300)
        self.assertTrue(self.results.pager.next.isVisibleTo(self.scroll.viewport()))
        self.one_turn(self.results.pager.next.click)
        self.assertEqual(self.results.view_page, 2)
        self.assertEqual(bar.value(), 0)
        top = self.results.cards[0]
        self.assertGreaterEqual(top.mapTo(self.scroll.viewport(), QPoint(0, 0)).y(), 0, "the page's first card shows")
        self.one_turn(self.number(20).click)   # and a number, to a page far on
        self.one_turn(self.results.pager.previous.click)

    def test_the_still_is_the_window_pixel_for_pixel_until_the_page_is_whole(self):
        """No ghost and no jump on the click: while the page is made and scrolled to its top, the window shows
        what it showed."""
        self.open()
        results, bar, view = self.results, self.scroll.verticalScrollBar(), self.scroll.viewport()
        bar.setValue(bar.maximum())
        self.rest()
        before = self.window_picture()
        real = self.workshop.browse

        def slow(*args, **kwargs):   # the page is on its way for a while: the still holds
            time.sleep(0.15)
            return real(*args, **kwargs)

        with mock.patch.object(self.workshop, "browse", slow):
            results.pager.next.click()
            self.assertEqual(results.swap.phase, "hold")
            self.assertEqual(bar.value(), 0, "the page went to its top under the still")
            results.swap.repaint()
            for _ in range(3):
                APP.processEvents()
            self.assertEqual(results.swap.phase, "hold")
            self.assertEqual(results.cards, [], "the last page's cards are gone under it")
            held = self.window_picture()
            ratio = held.devicePixelRatio()
            corner = view.mapTo(self.scroll.window(), QPoint(0, 0))
            area = QRect(round(corner.x() * ratio) + 2, round(corner.y() * ratio) + 2,
                         round(view.width() * ratio) - 4, round(view.height() * ratio) - 4).intersected(held.rect())
            self.assertGreater(area.height(), 200)
            self.assertEqual(before.copy(area), held.copy(area), "the window looks untouched until the page is whole")
            self.rest()
        self.assertEqual(results.swap.phases, ["hold", "fade", "idle"])
        self.assertEqual(len(results.cards), 24)

    def test_reduced_motion_turns_at_once_still_whole(self):
        self.open()
        APP.setProperty("reduceMotion", True)
        self.addCleanup(APP.setProperty, "reduceMotion", False)
        seen = self.watch_turn(self.results.pager.next.click)
        self.assertEqual(self.results.swap.phases, ["hold", "idle"], "no fade, and nothing half made either")
        self.assertTrue(all(look["level"] == 1.0 for look in seen if look["phase"] == "hold"))
        self.assertEqual(len(self.results.cards), 24)

    def test_a_filter_change_after_a_turn_is_still_its_own_crossfade(self):
        self.open()
        results = self.results
        self.turn(results.pager.next.click)
        next(iter(results.chips.values())).click()
        self.assertEqual(results.swap.phase, "hold")
        self.assertIs(results.swap.parentWidget(), results)
        self.assertTrue(results.swap.geometry().contains(results.swap_rect()))
        self.rest()
        self.assertEqual(results.swap.phases, ["hold", "fade", "idle"])
        self.assertEqual(results.view_page, 1)

    def test_hiding_the_page_in_a_turn_takes_the_still_away(self):
        self.open()
        results = self.results
        with mock.patch.object(self.workshop, "browse", side_effect=lambda *a, **k: time.sleep(0.1) or
                               ws.BrowsePage((), False)):
            results.pager.next.click()
            self.assertEqual(results.swap.phase, "hold")
            self.scroll.hide()
            self.assertEqual(results.swap.phase, "idle")
            self.assertIs(results.swap.parentWidget(), results)
            pump(lambda: not results.loading, 2.0)

    def test_pictures_fade_in_only_when_they_arrive(self):
        self.open()
        results = self.results
        self.turn(results.pager.next.click)
        self.assertTrue(pump(lambda: self.pictures.want.called, 1.0))
        card = results.cards[0]
        self.assertTrue(card.picture.pixmap().isNull(), "no picture until its own is loaded")
        self.assertTrue(card.placeholder.isVisibleTo(card))
        arrived = self.pictures.want.call_args.args[4]
        from PySide6.QtGui import QPixmap
        picture = QPixmap(wr.BROWSE_PICTURE, wr.BROWSE_PICTURE)
        picture.fill()
        with mock.patch.object(type(card.picture), "set_picture") as shown:
            arrived(card.item.id, picture)
        shown.assert_called_once_with(picture, True)


if __name__ == "__main__":
    unittest.main()
