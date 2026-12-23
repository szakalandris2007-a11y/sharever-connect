"""Mods > Browse, 23 Dec (the owner: "the cards jump and ghost when I filter"; "a bigger picture on the left, the
name and the grey line beside it, the buttons under them, Installed in the corner"):

- the results change in one crossfade: what was on screen stays, pixel for pixel, until the next results are
  whole under it, then fades away over them; the grid keeps its height meanwhile and the page never jumps;
- a browse card's new shape at the widths the 1024x700 and 1280x800 windows give it, with long names, missing
  pictures and missing authors, at 100, 150 and 200 %;
- opening asks for one page of Browse (the server's pages 1 and 2), whatever the window's height, and scrolling
  asks for nothing more.

Only the local fake of sharever.app's mods/search answers; nothing reaches the network."""

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QEventLoop, QPoint, QRect, QTimer
from PySide6.QtWidgets import QLabel

from sharever_connect import workshop_search as ws
from sharever_connect.components import apply_theme
from sharever_connect.views import workshop_results as wr
from tests.test_mods_browse import APP, BrowseBase, pump

ROOT = Path(__file__).resolve().parent.parent
CHILD = "SHAREVER_SCALED_CHILD"   # set in the runs at 150 and 200 %: they don't start runs of their own
CARD_WIDTHS = (440, 671, 735, 894)   # two a row at 1280x800, one a row at 1024x700 (with and without a scroll bar), wide


def other_sort(results):
    """A sort tab that isn't the chosen one, from the sort table (its names are the data's, not this test's)."""
    return next(key for key, _words in ws.SORTS if key != results.sort and key in results.sort_tabs.tabs)


class SwapBase(BrowseBase):
    height = 800

    def open(self):
        super().open()
        self.rest()

    def rest(self, longest=3.0):
        """Everything done: no reads, no batches, no scroll check waiting, no still over the results."""
        results = self.results
        self.assertTrue(pump(lambda: self.settled() and not results.settle.isActive()
                             and results.swap.phase == "idle", longest))

    def window_picture(self):
        """What the window shows now: its own pixels."""
        for _ in range(3):
            APP.processEvents()
        return self.scroll.window().backingStore().paintDevice().copy()

    def watch(self, change, longest=3.0):
        """Make ``change``, then follow every turn of the event loop until the swap is over: what was seen at
        each (phase, cards, cards still to make, the still's opacity, the scroll bar, the grid's top and height,
        the page's height)."""
        results, bar = self.results, self.scroll.verticalScrollBar()
        seen = []

        def look():
            swap = results.swap
            seen.append({"phase": swap.phase, "cards": len(results.cards), "queue": len(results.queue),
                         "loading": results.loading, "level": swap.level, "shown": swap.isVisible(),
                         "bar": bar.value(), "top": results.grid_host.mapTo(self.scroll, QPoint(0, 0)).y(),
                         "grid": results.grid_host.height(), "page": self.scroll.widget().height(),
                         "area": QRect(self.scroll.geometry()), "view": self.scroll.viewport().height(),
                         "covers": swap.geometry().contains(results.swap_rect()) if swap.isVisible() else False})

        change()
        look()
        end = time.monotonic() + longest
        from tests.test_ui import settle_reads
        while time.monotonic() < end:
            settle_reads(APP, 0.01)
            APP.processEvents()
            look()
            if results.swap.phase == "idle" and self.settled():
                break
        return seen


class OneCrossfade(SwapBase):
    def one_transition(self, change):
        results = self.results
        before = {"bar": self.scroll.verticalScrollBar().value(), "grid": results.grid_host.height(),
                  "top": results.grid_host.mapTo(self.scroll, QPoint(0, 0)).y(),
                  "area": QRect(self.scroll.geometry())}
        old = [card.item.id for card in results.cards]
        seen = self.watch(change)
        self.assertEqual(results.swap.phases, ["hold", "fade", "idle"], "one hold, one fade, then gone")
        self.assertEqual(seen[0]["phase"], "hold", "the still is up within the click")
        holding = [look for look in seen if look["phase"] == "hold"]
        fading = [look for look in seen if look["phase"] == "fade"]
        self.assertTrue(holding and fading)
        for look in holding:
            self.assertTrue(look["shown"] and look["level"] == 1.0, "whole while the next results are made")
            self.assertTrue(look["covers"], "over everything the next results show in")
            self.assertGreaterEqual(look["grid"], before["grid"], "the grid keeps its height under the still")
        # Nothing half made is ever seen: the still only starts to go once the cards are all there
        whole = fading[0]["cards"]
        self.assertGreater(whole, 0)
        self.assertEqual((fading[0]["queue"], fading[0]["loading"]), (0, False))
        self.assertTrue(all(look["cards"] < whole or look["queue"] or look["loading"] or look is holding[-1]
                            for look in holding[:-1]) or len(holding) == 1)
        levels = [look["level"] for look in fading]
        self.assertEqual(levels, sorted(levels, reverse=True), "it only fades out, in one go")
        for look in seen:
            self.assertEqual(look["bar"], before["bar"], "the page doesn't scroll by itself")
            self.assertEqual(look["top"], before["top"], "the results stay where they were")
            self.assertEqual(look["area"], before["area"], "the scroll area doesn't move or resize")
            self.assertGreaterEqual(look["page"], look["view"] + look["bar"], "the page never ends above the window")
        self.assertFalse(results.swap.isVisible())
        self.assertEqual(results.grid_host.minimumHeight(), 0, "the held height is let go")
        self.assertNotEqual([card.item.id for card in results.cards], old)
        return seen

    def test_a_filter_change_is_one_crossfade(self):
        self.open()
        self.assertTrue(self.results.chips, "the fake's first pages carry tags")
        tag, chip = next(iter(self.results.chips.items()))
        self.one_transition(chip.click)
        self.assertEqual(self.results.tags, (tag,))
        self.assertTrue(all(tag in card.item.tags for card in self.results.cards))
        self.rest()
        self.one_transition(self.results.all_chip.click)   # and back, from the kept page
        self.assertEqual(self.results.tags, ())

    def test_a_sort_change_is_one_crossfade(self):
        self.open()
        key = other_sort(self.results)
        self.one_transition(self.results.sort_tabs.tabs[key].click)
        self.assertEqual(self.results.sort, key)

    def test_the_still_is_what_was_on_screen_pixel_for_pixel(self):
        """No ghost and no flicker on the click: while the next results are made, the window shows the last ones
        exactly as it drew them."""
        self.open()
        results = self.results
        before = self.window_picture()
        chip = next(iter(results.chips.values()))
        chip.click()
        self.assertEqual(results.swap.phase, "hold")
        results.swap.repaint()
        for _ in range(2):   # cards are being made under it now
            APP.processEvents()
        self.assertEqual(results.swap.phase, "hold")
        held = self.window_picture()
        ratio = held.devicePixelRatio()
        corner = results.mapTo(self.scroll.window(), results.swap.geometry().topLeft())
        area = QRect(round(corner.x() * ratio) + 2, round(corner.y() * ratio) + 2,
                     round(results.swap.width() * ratio) - 4, round(results.swap.height() * ratio) - 4)
        area = area.intersected(held.rect())
        self.assertGreater(area.height(), 200)
        self.assertEqual(before.copy(area), held.copy(area), "the results look untouched until the next are whole")
        self.rest()

    def test_fewer_results_never_pull_a_scrolled_page_up(self):
        self.open()
        results, bar = self.results, self.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 120)
        bar.setValue(120)
        self.rest()
        results.field.setText("primal")   # one mod: far shorter than the window
        seen = self.watch(results.start)
        self.assertEqual(len(results.cards), 1)
        self.assertEqual({look["bar"] for look in seen}, {120}, "the page stays where it was scrolled to")
        self.assertEqual(bar.value(), 120)
        for value in (80, 30, 0):   # scrolling up lets the held length go with it, never under the window
            bar.setValue(value)
            for _ in range(4):
                APP.processEvents()
            self.assertEqual(bar.value(), value)
        self.assertEqual(results.minimumHeight(), 0, "nothing is held once the page is back at its top")

    def test_reduced_motion_swaps_at_once_still_whole(self):
        self.open()
        APP.setProperty("reduceMotion", True)
        self.addCleanup(APP.setProperty, "reduceMotion", False)
        seen = self.watch(next(iter(self.results.chips.values())).click)
        self.assertEqual(self.results.swap.phases, ["hold", "idle"], "no fade, and nothing half made either")
        self.assertTrue(all(look["level"] == 1.0 for look in seen if look["phase"] == "hold"))

    def test_results_that_take_long_dim_and_say_loading(self):
        self.open()
        results = self.results
        results.swap.wait.setInterval(20)
        real = self.workshop.browse

        def slow(*args, **kwargs):
            time.sleep(0.35)
            return real(*args, **kwargs)

        with mock.patch.object(self.workshop, "browse", slow):
            self.results.sort_tabs.tabs[other_sort(results)].click()
            self.assertTrue(pump(lambda: results.swap.veil >= 1.0, 1.0), "the still dims while it waits")
            self.assertEqual(results.swap.phase, "hold")
            self.assertEqual(results.swap.level, 1.0)
            self.rest()
        self.assertEqual(results.swap.phases, ["hold", "fade", "idle"])

    def test_an_answer_that_fails_ends_the_swap_too(self):
        self.open()
        results = self.results

        def down(*args, **kwargs):
            raise ws.SearchUnavailable("")

        with mock.patch.object(self.workshop, "browse", down):
            results.sort_tabs.tabs[other_sort(results)].click()
            self.rest()
        self.assertEqual(results.cards, [])
        self.assertFalse(results.status.isHidden(), "the words say it couldn't load")
        self.assertFalse(results.swap.isVisible())

    def test_changing_again_before_the_first_is_whole_is_still_one_fade(self):
        self.open()
        results = self.results
        keys = [key for key, _words in ws.SORTS if key != results.sort and key in results.sort_tabs.tabs]
        results.sort_tabs.tabs[keys[0]].click()
        self.assertEqual(results.swap.phase, "hold")
        seen = self.watch(results.sort_tabs.tabs[keys[1]].click)
        self.assertEqual(results.sort, keys[1])
        self.assertEqual(results.swap.phases, ["hold", "fade", "idle"])
        self.assertTrue(all(look["level"] == 1.0 for look in seen if look["phase"] == "hold"))

    def test_hiding_the_page_takes_the_still_away(self):
        self.open()
        results = self.results
        next(iter(results.chips.values())).click()
        self.assertEqual(results.swap.phase, "hold")
        self.scroll.hide()
        self.assertEqual(results.swap.phase, "idle")
        self.assertEqual(results.grid_host.minimumHeight(), 0)

    def test_the_swap_holds_no_frame_longer_than_8_ms(self):
        from sharever_connect.frame_watchdog import FrameWatchdog
        self.open()
        results = self.results
        chips = list(results.chips.values())
        chips[0].click()   # once, to warm: icons drawn, the kept pages read
        self.rest()
        results.all_chip.click()
        self.rest()
        import gc
        gc.collect()
        dog = FrameWatchdog(APP, lambda: True, sample=True)
        self.addCleanup(dog.close)
        loop = QEventLoop()   # a real event loop, as in the app
        began = time.perf_counter()
        state = {"clicked": False}

        def click():
            state["clicked"] = True
            chips[0].click()

        poll = QTimer()
        poll.setInterval(5)
        poll.timeout.connect(lambda: (state["clicked"] and results.swap.phase == "idle" and self.settled()
                                      or time.perf_counter() - began > 3) and loop.quit())
        poll.start()
        QTimer.singleShot(0, click)
        loop.exec()
        poll.stop()
        dog.close()
        self.assertEqual(results.swap.phases, ["hold", "fade", "idle"])
        self.assertEqual(dog.stalls, [], f"a frame was held: {[(s.ms, s.what, s.where) for s in dog.stalls]}")


class OpeningAsksOnePage(SwapBase):
    """23 Dec: pages are numbered now. Opening asks for the first one (the server's pages 1 and 2, once each),
    whether the window is short or tall, and scrolling never asks for more."""

    def pages(self):
        return [body["page"] for body in self.searches()]

    def grid_end(self):
        """The grid's bottom edge in the window (the scroll area's viewport)."""
        host = self.results.grid_host
        return host.mapTo(self.scroll.viewport(), QPoint(0, host.height())).y()

    def test_a_window_the_page_overfills_asks_for_that_page_only(self):
        self.open()
        pump(lambda: False, 0.4)   # every scroll check there could be
        self.assertGreater(self.grid_end(), self.scroll.viewport().height(), "the page reaches past the window")
        self.assertEqual(self.pages(), [1, 2], "one page of Browse, each of its halves once")
        self.assertEqual(len(self.results.cards), 24)

    def test_scrolling_then_asks_for_nothing_more(self):
        self.open()
        bar = self.scroll.verticalScrollBar()
        for value in (40, bar.maximum() // 2, bar.maximum()):
            bar.setValue(value)
            pump(lambda: False, 0.2)
        self.assertTrue(self.settled())
        self.assertEqual(self.pages(), [1, 2])
        self.assertEqual(len(self.results.cards), 24)
        self.assertEqual(len({card.item.id for card in self.results.cards}), 24)

    def test_a_tall_window_asks_for_the_same_page_and_no_further(self):
        self.scroll.resize(1000, 4000)
        self.open()
        pump(lambda: False, 0.4)
        results = self.results
        self.assertLess(self.grid_end(), self.scroll.viewport().height(), "the page ends inside a 4000 px window")
        self.assertEqual(len(results.cards), 24)
        self.assertEqual(self.pages(), [1, 2], "each page once, and none to fill the window")
        self.assertTrue(results.has_next)
        self.assertTrue(results.pager.isVisibleTo(results), "the next page is in the pager")


# The card ------------------------------------------------------------------------------------------------------
LONG = "Primal Fear Extinction Expansion With Every Boss Tier And A Very Long Workshop Name That Never Ends"


def item(title="Snap Builder Plus", author="Maker", **more):
    values = dict(votes_up=99, votes_down=1, vote_score=0.99,
                  summary="Better building: snap points, pull to place, and a lot more structures.")
    values.update(more)
    return ws.WorkshopItem("731604991", title, author, values.pop("subscribers", 1_000_000), 977 * 1024,
                           1_700_000_000, "", **values)


class CardLayout(unittest.TestCase):
    """The card at the widths the grid gives it. Runs again at 150 and 200 % (AtEveryScale)."""

    def setUp(self):
        apply_theme(APP)

    def card(self, width, mod=None, **kwargs):
        card = wr.BrowseCard(mod or item(), **kwargs)
        self.addCleanup(card.deleteLater)
        card.resize(width, 300)
        card.show()
        for _ in range(3):
            APP.processEvents()
        card.resize(width, card.layout().totalHeightForWidth(width))
        for _ in range(3):
            APP.processEvents()
        return card

    @staticmethod
    def box(card, widget):
        return QRect(widget.mapTo(card, QPoint(0, 0)), widget.size())

    @staticmethod
    def inside(card):
        """The card inside its border and margins."""
        return card.contentsRect().adjusted(card.MARGIN, card.MARGIN, -card.MARGIN, -card.MARGIN)

    def no_problems(self, card, where):
        from tests.layout_fit import problems
        from tests.test_no_clipping import clipped
        self.assertEqual(problems(card), [], where)
        self.assertEqual(clipped(card), [], where)

    def test_picture_left_then_name_author_facts_and_buttons(self):
        for width in CARD_WIDTHS:
            with self.subTest(width=width):
                card = self.card(width, installed=True)
                box = lambda widget: self.box(card, widget)   # noqa: E731
                picture = box(card.picture)
                inside = self.inside(card)
                self.assertEqual(picture.topLeft(), inside.topLeft(), "the picture in the card's left corner")
                self.assertEqual((picture.width(), picture.height()), (wr.BROWSE_PICTURE, wr.BROWSE_PICTURE))
                self.assertGreater(wr.BROWSE_PICTURE, wr.PICTURE, "bigger than a search result's")
                self.assertEqual(picture.height(), inside.height(), "as high as the card's inside")
                self.assertLessEqual(inside.height() - picture.height(), 2)
                rows = [box(card.title), box(card.by), box(card.facts), box(card.button)]
                for above, below in zip(rows, rows[1:]):
                    self.assertLessEqual(above.bottom(), below.top(), "name, author, facts, buttons: top to bottom")
                for row in rows:
                    self.assertGreaterEqual(row.left(), picture.right() + card.GAP, "to the picture's right")
                self.assertEqual(card.by.text(), "by Maker")
                buttons = [box(card.button), box(card.world_button), box(card.more)]
                self.assertEqual(len({row.top() for row in buttons}), 1, "the three buttons on one row")
                self.assertEqual([made.text() for made in (card.button, card.world_button, card.more)],
                                 ["Add to list", "Add to world", "Details"])
                self.assertLess(buttons[0].right(), buttons[1].left())
                self.assertLess(buttons[1].right(), buttons[2].left())
                self.assertLessEqual(buttons[2].right(), inside.right())
                self.assertEqual(buttons[0].bottom(), inside.bottom(), "the buttons end with the picture")
                pill = box(card.installed_pill)
                self.assertEqual(pill.right(), inside.right(), "Installed in the top right corner")
                self.assertEqual(pill.top(), inside.top())
                self.assertFalse(hasattr(card, "summary"), "no white description line")
                shown = [child.text() for child in card.findChildren(QLabel) if child.isVisibleTo(card)]
                self.assertNotIn(card.item.summary, shown)
                for made in (card.button, card.world_button, card.more):
                    self.assertEqual(made.focusPolicy().value, 0, "NoFocus")
                self.no_problems(card, f"at {width}")

    def test_the_buttons_keep_their_icons_where_they_fit_and_their_words_everywhere(self):
        narrow, wide = self.card(440), self.card(735)
        self.assertTrue(narrow.compact, "two a row at 1280x800: words alone, on one row")
        self.assertFalse(wide.compact)
        self.assertTrue(all(made.icon().isNull() for made, _name in narrow.icons))
        self.assertTrue(all(not made.icon().isNull() and made.text() for made, _name in wide.icons),
                        "an icon always has its word")
        wide.resize(440, wide.height())
        APP.processEvents()
        self.assertTrue(wide.compact, "a card follows its width")
        wide.resize(735, wide.height())
        APP.processEvents()
        self.assertFalse(wide.compact)

    def test_cards_are_one_height_with_or_without_installed_a_long_name_or_a_picture(self):
        from PySide6.QtGui import QPixmap
        for width in CARD_WIDTHS:
            with self.subTest(width=width):
                plain = self.card(width)
                heights = {plain.height(), self.card(width, installed=True).height(),
                           self.card(width, item(LONG)).height()}
                pictured = self.card(width)
                picture = QPixmap(wr.BROWSE_PICTURE, wr.BROWSE_PICTURE)
                picture.fill()
                pictured.show_picture(picture)
                APP.processEvents()
                heights.add(pictured.layout().totalHeightForWidth(width))
                heights.add(self.card(width, item(author="")).height())
                heights.add(self.card(width, item(subscribers=12_345_678, votes_up=100, votes_down=0)).height())
                border = plain.height() - plain.contentsRect().height()
                self.assertEqual(heights, {wr.BROWSE_PICTURE + 2 * plain.MARGIN + border},
                                 "the picture sets the height: facts on one line or two, an author or none")

    def test_a_long_name_ends_in_dots_with_the_whole_on_hover(self):
        from sharever_connect.components import tip_words
        for width in CARD_WIDTHS:
            with self.subTest(width=width):
                card = self.card(width, item(LONG), installed=True)
                self.assertEqual(card.title.text(), LONG, "the name itself is whole")
                self.assertTrue(card.title.shown_text().endswith("…"))
                self.assertEqual(tip_words(card.title.toolTip()), LONG)
                self.assertEqual(card.title.height(), wr.PILL_HEIGHT, "still one line")
                pill, name = self.box(card, card.installed_pill), self.box(card, card.title)
                self.assertFalse(pill.intersects(name), "never under Installed")
                self.assertEqual(pill.right(), self.inside(card).right(), "Installed keeps its corner")
                self.no_problems(card, f"a long name at {width}")
        short = self.card(440, installed=True)
        self.assertEqual(short.title.shown_text(), short.item.title)
        self.assertEqual(short.title.toolTip(), "", "a name that fits has no tooltip")

    def test_a_name_with_markup_shows_as_written_on_hover(self):
        name = "<b>Bold</b> " + LONG
        card = self.card(440, item(name))
        self.assertIn("&lt;b&gt;", card.title.toolTip(), "escaped: Qt would draw it as HTML")

    def test_a_missing_picture_keeps_the_placeholder_and_a_missing_author_shows_nothing(self):
        card = self.card(440, item(author=""))
        self.assertIsNone(card.by, "no author: no line, and no made-up one")
        self.assertFalse(any(child.text().startswith("by") for child in card.findChildren(QLabel)))
        self.assertTrue(card.placeholder.isVisibleTo(card), "the puzzle tile until a picture comes")
        self.assertTrue(card.picture.pixmap().isNull())
        self.assertTrue(self.box(card, card.picture).contains(self.box(card, card.placeholder)))
        self.assertLess(self.box(card, card.title).bottom(), self.box(card, card.facts).top())
        self.no_problems(card, "no author, no picture")

    def test_in_a_list_sits_on_the_authors_line_under_the_name(self):
        for width in CARD_WIDTHS:
            with self.subTest(width=width):
                card = self.card(width, in_list="In Ragnarok Feral Tiers", installed=True)
                name, pill = self.box(card, card.title), self.box(card, card.in_list)
                self.assertFalse(pill.intersects(name))
                self.assertGreater(pill.top(), name.bottom(), "under the name")
                by = self.box(card, card.by)
                self.assertTrue(pill.top() <= by.center().y() <= pill.bottom() and pill.left() > by.right(),
                                "after the author, on one line")
                self.assertLessEqual(card.height() - self.card(width, installed=True).height(), 8,
                                     "it adds no line of its own")
                self.assertGreaterEqual(name.width(), card.title.fontMetrics().horizontalAdvance(card.item.title))
                self.assertLessEqual(pill.right(), self.inside(card).right())
                self.assertEqual(self.box(card, card.installed_pill).topRight(), self.inside(card).topRight())
                self.no_problems(card, f"both pills at {width}")

    def test_the_grid_is_one_column_at_1024_and_two_at_1280(self):
        """The page is about 735 px wide in a 1024x700 window and 894 px in a 1280x800 one."""
        card = self.card(440)
        least = card.least_width()
        self.assertEqual(card.minimumSizeHint().width(), least)
        self.assertLessEqual(12 + 2 * least, 894, "two cards fit a row at 1280x800")
        self.assertGreater(12 + 2 * least, 735, "and not at 1024x700: one a row there")
        self.assertGreaterEqual(card.words_room(least), card.row_width(False), "at its least, the buttons are one row")


class AtEveryScale(unittest.TestCase):
    """Qt reads its scale once per process: the card and the Details facts box again at 150 and 200 %."""

    @unittest.skipIf(os.environ.get(CHILD), "this is one of those runs")
    def test_the_card_and_the_facts_box_at_150_and_200_percent(self):
        runs = {}
        for scale in ("1.5", "2"):
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_SCALE_FACTOR": scale, CHILD: "1",
                   "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
            runs[scale] = subprocess.Popen(
                [sys.executable, "-m", "unittest", "tests.test_mods_browse_cards.CardLayout",
                 "tests.test_mods_browse_cards.OneCrossfade.test_the_still_is_what_was_on_screen_pixel_for_pixel",
                 "tests.test_mods_browse_cards.OneCrossfade.test_a_filter_change_is_one_crossfade",
                 "tests.test_mods_sheet_facts"],
                cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace")
        for scale, run in runs.items():
            out, _ = run.communicate(timeout=240)
            self.assertEqual(run.returncode, 0, f"at {float(scale):.0%}:\n{out[-3000:]}")


if __name__ == "__main__":
    unittest.main()
