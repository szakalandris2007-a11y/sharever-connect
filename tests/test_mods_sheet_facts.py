"""A mod's Details, the facts box (23 Dec, the owner: "Size, Updated, Subscribers… isn't even: Favorites is sometimes
on a second row, the columns jump, words run over").

Always one row of five cells of one width and one height (Size, Updated, Subscribers, Rating, Favorites), for a
mod with short values, with very long ones and with facts missing, at every sheet width. Numbers are short
(12.3K), words that still don't fit end in "…" with the whole on hover, and a fact Steam didn't give leaves its
cell empty in its place. tests/test_mods_browse_cards.py runs this again at 150 and 200 %."""

import unittest

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import workshop_search as ws
from sharever_connect.components import apply_theme, tip_words
from sharever_connect.views import mod_sheet

APP = QApplication.instance() or QApplication([])
NOW = 1_766_500_000.0   # 23 Dec 2025
DAY = 86400
HOSTS = (368, 420, 480, 528, 760, 1000)   # the page the sheet covers: sheets 320, 372, 432 and 480 px wide


def mod(mod_id, **values):
    return ws.WorkshopItem(mod_id, "A mod", "Maker", values.pop("subscribers", None), values.pop("size", 0),
                           values.pop("updated", 0), "", **values)


SHORT = mod("3000000001", size=5 * 1024, updated=int(NOW - DAY), subscribers=3, votes_up=4, votes_down=1,
            vote_score=0.8, favorites=1)
USUAL = mod("3000000002", size=380 * 1024 ** 2, updated=int(NOW - 10 * DAY), subscribers=250_000, votes_up=900,
            votes_down=100, vote_score=0.9, favorites=12_345)
LONGEST = mod("3000000003", size=1023 * 1024 ** 3, updated=int(NOW - 900 * DAY), subscribers=123_456_789,
              votes_up=9_999_999, votes_down=1_234_567, vote_score=0.89, favorites=99_999_999)
PARTLY = mod("3000000004", size=7 * 1024 ** 2, updated=int(NOW - 45 * DAY), favorites=3)   # no subscribers, no votes
MODS = {"short": SHORT, "usual": USUAL, "longest": LONGEST, "partly": PARTLY}


class Lookup:
    def __init__(self, item):
        self.item = item

    def items(self, ids):
        return {self.item.id: self.item} if self.item.id in ids else {}


class FactsBox(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)

    def sheet(self, item, host_width=1000, installed=False):
        from tests.test_mods_browse import pump
        host = QWidget()
        host.resize(host_width, 700)
        host.show()
        self.addCleanup(host.deleteLater)
        actions = mod_sheet.SheetActions(workshop=Lookup(item), installed=lambda _id: installed)
        sheet = mod_sheet.ModSheet(host, item, actions, clock=lambda: NOW)
        sheet.open()
        self.assertTrue(pump(lambda: sheet.full is not None and sheet.facts is not None, 3.0))
        pump(lambda: False, 0.35)   # the slide done
        return sheet

    @staticmethod
    def box(sheet, widget):
        return QRect(widget.mapTo(sheet.facts, QPoint(0, 0)), widget.size())

    def test_five_even_cells_in_one_row_and_one_height_for_every_mod_and_width(self):
        heights = set()
        for host_width in HOSTS:
            for name, item in MODS.items():
                with self.subTest(host=host_width, mod=name):
                    sheet = self.sheet(item, host_width)
                    self.assertEqual(list(sheet.fact_boxes), list(mod_sheet.FACTS))
                    cells = [self.box(sheet, parts[0]) for parts in sheet.fact_boxes.values()]
                    self.assertEqual(len(cells), 5)
                    self.assertEqual(len({cell.top() for cell in cells}), 1, "one row")
                    self.assertEqual(len({cell.height() for cell in cells}), 1)
                    widths = [cell.width() for cell in cells]
                    self.assertLessEqual(max(widths) - min(widths), 1, f"even cells: {widths}")
                    for left, right in zip(cells, cells[1:]):
                        self.assertLess(left.right(), right.left(), "side by side, never over each other")
                    inside = sheet.facts.rect()
                    self.assertTrue(all(inside.contains(cell) for cell in cells), "inside the box")
                    self.assertLessEqual(sheet.facts.width(), sheet.panel.width() - 48, "inside the sheet")
                    for box, label, value, under in sheet.fact_boxes.values():
                        rows = [self.box(sheet, line) for line in (label, value, under)]
                        self.assertTrue(rows[0].bottom() < rows[1].top() and rows[1].bottom() < rows[2].top(),
                                        "the grey label on top, the value under it")
                        for line in (label, value, under):
                            self.assertLessEqual(line.width(), box.width(), "nothing runs out of its cell")
                            self.assertFalse(line.wordWrap(), "never wraps")
                            self.assertEqual(line.height(), line.fontMetrics().height()
                                             + line.height() - line.contentsRect().height(), "one line high")
                        stars = box.findChild(mod_sheet.Stars)
                        if stars is not None:
                            self.assertLessEqual(stars.mapTo(box, QPoint(stars.width(), 0)).x(), box.width())
                            self.assertGreaterEqual(stars.side(), 1)
                    heights.add(sheet.facts.height())
                    from tests.layout_fit import problems
                    from tests.test_no_clipping import clipped
                    self.assertEqual(problems(sheet.facts), [])
                    self.assertEqual(clipped(sheet.facts), [])
                    sheet.close_sheet()
        self.assertEqual(len(heights), 1, f"the same height for every mod and width: {heights}")

    def test_on_the_sheet_the_app_shows_every_value_is_whole(self):
        """The window is never under 800 px wide, so the sheet is its full 480 px: nothing ends in dots there,
        even with the longest values Steam can send."""
        for name, item in MODS.items():
            with self.subTest(mod=name):
                sheet = self.sheet(item, 800 - 68)
                self.assertEqual(sheet.panel.width(), mod_sheet.WIDTH)
                for _box, *lines in sheet.fact_boxes.values():
                    for line in lines:
                        self.assertEqual(line.shown_text(), line.text())

    def test_values_are_short_and_the_whole_is_on_hover(self):
        sheet = self.sheet(LONGEST)
        shown = {caption: (value.text(), under.text()) for caption, (_box, _label, value, under)
                 in sheet.fact_boxes.items()}
        self.assertEqual(shown["Size"], ("1023 GB", ""))
        self.assertEqual(shown["Subscribers"], ("123M", ""))
        self.assertEqual(shown["Favorites"], ("100M", ""))
        self.assertEqual(shown["Rating"], ("", "11.2M votes"))
        self.assertRegex(shown["Updated"][0], r"^[A-Z][a-z]{2} 20\d\d$")
        self.assertEqual(shown["Updated"][1], "2 years ago")
        tips = {caption: tip_words(parts[0].toolTip()) for caption, parts in sheet.fact_boxes.items()}
        self.assertEqual(tips["Subscribers"], "123,456,789 subscribers")
        self.assertEqual(tips["Favorites"], "99,999,999 favorites")
        self.assertEqual(tips["Rating"], "11,234,566 votes")
        self.assertIn("Updated 900 days ago", tips["Updated"])
        self.assertEqual(sheet.fact_labels["Updated"][1], "Updated 900 days ago", "the whole words are kept")

    def test_a_line_that_cannot_fit_ends_in_dots_with_the_whole_on_hover(self):
        sheet = self.sheet(LONGEST, 368)   # a 320 px sheet: narrower than the app ever makes it
        cut = [line for _box, *lines in sheet.fact_boxes.values() for line in lines
               if line.shown_text() != line.text()]
        self.assertTrue(cut)
        for line in cut:
            self.assertTrue(line.shown_text().endswith("…"))
            self.assertEqual(tip_words(line.toolTip()), line.text())
            self.assertTrue(line.property("elides"))

    def test_a_fact_steam_did_not_give_leaves_its_cell_empty_in_its_place(self):
        whole, partly = self.sheet(USUAL), self.sheet(PARTLY)
        self.assertEqual(list(partly.fact_labels), ["Size", "Updated", "Favorites"], "only what is known")
        for caption in ("Subscribers", "Rating"):
            box, label, value, under = partly.fact_boxes[caption]
            self.assertEqual((label.text(), value.text(), under.text()), ("", "", ""), "no dash, no zero, no label")
            self.assertIsNone(box.findChild(mod_sheet.Stars))
            self.assertEqual(box.toolTip(), "")
            self.assertEqual(self.box(partly, box), self.box(whole, whole.fact_boxes[caption][0]),
                             "the cell keeps its place and size")
        for caption in mod_sheet.FACTS:
            self.assertEqual(self.box(partly, partly.fact_boxes[caption][0]).left(),
                             self.box(whole, whole.fact_boxes[caption][0]).left(), "no column ever moves")
        self.assertEqual(partly.fact_boxes["Favorites"][2].text(), "3")
        self.assertEqual(partly.fact_boxes["Favorites"][1].text(), "Favorites")

    def test_up_to_date_and_how_long_ago(self):
        installed = self.sheet(USUAL, installed=True)
        installed.here = (NOW, True)
        installed.redraw()
        self.assertEqual(installed.fact_boxes["Updated"][3].text(), "Up to date")
        self.assertEqual(installed.fact_labels["Updated"][1], "Up to date")
        elsewhere = self.sheet(USUAL)
        self.assertEqual(elsewhere.fact_boxes["Updated"][3].text(), "10 days ago")
        self.assertEqual(elsewhere.fact_boxes["Updated"][1].text(), "Updated")
        self.assertEqual(installed.facts.height(), elsewhere.facts.height())

    def test_short_words(self):
        self.assertEqual(mod_sheet.short_ago("Up to date"), "Up to date")
        self.assertEqual(mod_sheet.short_ago("Updated today"), "today")
        self.assertEqual(mod_sheet.short_ago("Updated yesterday"), "yesterday")
        self.assertEqual(mod_sheet.short_ago("Updated 59 days ago"), "59 days ago")
        self.assertEqual(mod_sheet.short_ago("Updated 60 days ago"), "2 months ago")
        self.assertEqual(mod_sheet.short_ago("Updated 729 days ago"), "24 months ago")
        self.assertEqual(mod_sheet.short_ago("Updated 730 days ago"), "2 years ago")
        self.assertEqual(mod_sheet.short_ago(""), "")
        self.assertEqual(mod_sheet.short_date(NOW, NOW), "Today")
        self.assertRegex(mod_sheet.short_date(NOW - 40 * DAY, NOW), r"^\d{1,2}\u00a0[A-Z][a-z]{2}$")
        self.assertRegex(mod_sheet.short_date(NOW - 900 * DAY, NOW), r"^[A-Z][a-z]{2} 2023$")
        self.assertEqual(mod_sheet.short_date(None, NOW), "")
        self.assertEqual(mod_sheet.shown_facts(mod("3000000009")), {}, "nothing known: nothing shown")
        today = mod_sheet.shown_facts(mod("3000000010", updated=int(NOW - 60)), now=NOW)
        self.assertEqual(today["Updated"][:2], ("Today", ""), "not \"Today\" over \"today\"")

    def test_a_mod_nothing_is_known_about_has_no_box(self):
        from tests.test_mods_browse import pump
        host = QWidget()
        host.resize(900, 700)
        host.show()
        self.addCleanup(host.deleteLater)
        sheet = mod_sheet.ModSheet(host, ws.WorkshopItem("3000000077", "Test mod"), mod_sheet.SheetActions())
        sheet.open()
        pump(lambda: False, 0.3)
        self.assertIsNone(sheet.facts)


if __name__ == "__main__":
    unittest.main()
