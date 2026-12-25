"""Browse's filters, sort tabs and typed search (23 Dec, the owner: the Map chip never loaded; "Rebalancing I don't
even understand"; "what is Mods, isn't everything a mod?"; "Most popular: popular because of what?"; "Auto
Engrams" found in a list's Add search but not in Browse).

One chip per Steam tag with plain words (mod_tags), each sending its exact tag; four sort tabs, each sending its
key, Most subscribed first; one label map for every tag shown; and one search path, so the same words find the
same best match everywhere, whatever filter is on. Only the local fake of sharever.app answers."""

import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import Qt as QtGui
from PySide6.QtWidgets import QLabel

from sharever_connect import mod_tags, mods_api, workshop_search as ws
from sharever_connect.views import mod_sheet, mods_community
from sharever_connect.views import workshop_results as wr
from tests.fake_mods_server import search_catalog
from tests.test_mods_browse import APP, BrowseBase, NoPage, pump

CHIPS = (("Maps", "Map"), ("Building", "Structures"), ("Creatures", "Creatures"),
         ("Balance tweaks", "Rebalancing"), ("Weapons", "Weapons"), ("Big overhauls", "Total Conversion"),
         ("Looks & sound", "Visuals/Sounds"), ("Outfits", "Outfits"), ("Game modes", "Game Modes"))
SORTS = (("Most subscribed", "subscribed"), ("Trending this week", "trend"), ("Recently updated", "updated"),
         ("New", "newest"))


class Chips(BrowseBase):
    def test_the_table_is_the_approved_set(self):
        self.assertEqual(tuple((words, tag) for words, tag, _tip in mod_tags.STEAM_FILTERS), CHIPS)
        self.assertEqual(mod_tags.FILTER_TAGS, tuple(tag for _words, tag in CHIPS))
        for words, _tag, tip in mod_tags.STEAM_FILTERS:
            self.assertTrue(tip.startswith(words + ": "), tip)
            self.assertNotIn("\n", tip)

    def test_each_chip_sends_its_exact_steam_tag_and_the_reply_renders(self):
        self.open()
        for words, tag in CHIPS:
            with self.subTest(chip=words):
                chip = self.results.chips[tag]
                self.assertEqual(chip.text(), words.replace("&", "&&"), "\"&&\" draws one \"&\"")
                self.assertEqual(chip.toolTip(), mod_tags.tag_tip(tag))
                self.assertFalse(QtGui.mightBeRichText(chip.toolTip()))
                chip.click()
                self.assertTrue(pump(self.settled))
                sent = self.searches()[-1]
                self.assertEqual(sent, {"gameId": "ark_se", "text": "", "sort": "subscribed", "page": 1,
                                        "tags": [tag]})
                self.assertTrue(mods_api_tags_ok(sent["tags"]))
                self.assertTrue(self.results.cards, f"{words}: the fake's mods with that tag show")
                self.assertTrue(all(tag in card.item.tags for card in self.results.cards))
                self.assertEqual(self.results.status.text(), "")
                self.assertTrue(self.results.retry.isHidden(), "nothing failed")
                self.assertEqual(chip.property("kind"), "primary")
                chip.click()   # off again
                self.assertTrue(pump(self.settled))
        self.assertEqual(self.results.tags, ())

    def test_there_is_no_mod_chip_and_all_sends_no_tag(self):
        self.open()
        words = [self.results.filters.itemAt(i).widget().text() for i in range(self.results.filters.count())]
        self.assertEqual(words, ["All"] + [chip.replace("&", "&&") for chip, _tag in CHIPS])
        self.assertNotIn("Mod", self.results.chips)
        self.assertNotIn("Mods", words)
        self.results.chips["Map"].click()
        pump(self.settled)
        self.results.all_chip.click()
        pump(self.settled)
        self.assertEqual(self.results.query, ("", "subscribed", ()))
        self.assertNotIn("tags", self.searches()[0])

    def test_the_chips_are_one_line_more_shows_the_rest_and_none_is_cut(self):
        self.open()
        row = self.results.filter_row
        chips = [self.results.all_chip] + list(self.results.chips.values())
        lines, held = {}, {}
        # 1000 px holds them all; 640 and 520 are about what it has at 150% and 200%
        # (the page itself is never narrower than its search row)
        for width in (1000, 800, 640, 520):
            with self.subTest(width=width):
                self.scroll.resize(width + 18, 900)
                for _ in range(4):
                    APP.processEvents()
                self.assertLessEqual(row.width(), self.scroll.viewport().width())
                seen = [chip for chip in chips if not chip.isHidden()]
                held[width] = len(chips) - len(seen)
                self.assertEqual(row.more.isHidden(), not held[width])
                lines[width] = len({chip.y() for chip in seen})
                if held[width]:
                    seen.append(row.more)
                    row.more.click()   # all of them, on as many lines as they need
                    for _ in range(4):
                        APP.processEvents()
                    self.assertEqual((row.more.text(), [chip for chip in chips if chip.isHidden()]), ("Less", []))
                    self.look_at(row, [*chips, row.more])
                    row.more.click()
                    for _ in range(4):
                        APP.processEvents()
                self.look_at(row, seen)
        self.assertEqual(lines, dict.fromkeys(lines, 1))
        self.assertEqual(held[1000], 0)
        self.assertGreater(held[520], 0)
        last = chips[-1]
        last.click()   # a chosen one is always in sight
        pump(self.settled)
        self.scroll.resize(538, 900)
        for _ in range(4):
            APP.processEvents()
        self.assertFalse(last.isHidden())

    def look_at(self, row, seen):
        for chip in seen:
            self.assertGreaterEqual(chip.width(), chip.sizeHint().width(), chip.text())
            self.assertGreaterEqual(chip.x(), 0)
            self.assertLessEqual(chip.geometry().right(), row.width(), chip.text())
            self.assertLessEqual(chip.geometry().bottom(), row.height(), chip.text())
        for index, chip in enumerate(seen):
            for other in seen[index + 1:]:
                self.assertFalse(chip.geometry().intersects(other.geometry()),
                                 f"{chip.text()} over {other.text()}")


def mods_api_tags_ok(tags):
    """What sharever.app's mods/search takes as "tags" (website 38f8a06): at most 5 strings of 1-40 letters."""
    return isinstance(tags, list) and len(tags) <= 5 and all(isinstance(tag, str) and 1 <= len(tag) <= 40
                                                             for tag in tags)


class Sorts(BrowseBase):
    def test_the_table_and_the_default(self):
        self.assertEqual(tuple((words, key) for key, words, _tip in ws.SORT_TABLE), SORTS)
        self.assertEqual(ws.DEFAULT_SORT, "subscribed")
        self.assertEqual(ws.SORT_TIPS, {
            "subscribed": "Most subscribed: the mods the most people use, all time",
            "trend": "Trending this week: mods many people subscribed to in the last 7 days",
            "updated": "Recently updated: mods their makers changed most recently",
            "newest": "New: the newest mods on the Workshop"})

    def test_most_subscribed_is_the_default_on_open_and_after_a_reset(self):
        self.open()
        self.assertEqual(self.results.sort, "subscribed")
        self.assertEqual(self.results.sort_tabs.current, "subscribed")
        self.assertEqual(self.searches()[0]["sort"], "subscribed")
        self.results.sort = None   # a reset: the tab the provider lists first
        self.results.query = None
        self.results.restart()
        self.assertEqual(self.results.sort, "subscribed")
        fresh = wr.WorkshopResults(lambda _id: False, self.workshop, self.pictures, browse=True)
        self.addCleanup(fresh.deleteLater)
        fresh.restart()
        self.assertEqual(fresh.sort, "subscribed")

    def test_each_label_sends_its_value(self):
        self.open()
        tabs = self.results.sort_tabs.tabs
        self.assertEqual([tab.text() for tab in tabs.values()], [words for words, _key in SORTS])
        for words, key in reversed(SORTS):
            with self.subTest(sort=words):
                tab = next(tab for tab in tabs.values() if tab.text() == words)
                self.assertEqual(tab.toolTip(), ws.SORT_TIPS[key])
                tab.click()
                self.assertTrue(pump(self.settled))
                self.assertEqual(self.results.query, ("", key, ()))
                first = [body for body in self.searches() if body["sort"] == key and body["page"] == 1]
                self.assertEqual(first[0], {"gameId": "ark_se", "text": "", "sort": key, "page": 1})
                self.assertTrue(self.results.cards)
        sent = {body["sort"] for body in self.searches()}
        self.assertEqual(sent, {"subscribed", "trend", "updated", "newest"}, "never popular, never top rated")

    def test_an_old_server_never_shows_popular(self):
        self.server.search_old = True
        self.open()
        shown = [tab.text() for tab in self.results.sort_tabs.tabs.values() if not tab.isHidden()]
        self.assertEqual(shown, ["Most subscribed", "Recently updated", "New"])
        self.assertEqual(self.results.sort, "subscribed")
        self.assertEqual(self.searches()[-1]["sort"], "popular", "the old server's word for most subscribed")


class TagWords(unittest.TestCase):
    def test_one_map_for_every_tag(self):
        for words, tag in CHIPS:
            self.assertEqual(mod_tags.tag_label(tag), words)
            self.assertEqual(mod_tags.tag_label(tag.upper()), words)
        self.assertEqual(mod_tags.tag_label("qol"), "Quality of life")
        self.assertEqual(mod_tags.tag_label("creatures"), "Dinos", "a shared list's own tag")
        self.assertEqual(mod_tags.tag_label("Brand <b>new</b>"), "Brand <b>new</b>", "unknown: as it came")
        self.assertEqual(mod_tags.tag_label(None), "")
        self.assertEqual(mod_tags.shown_tags(("Mod", "Rebalancing", "Visuals/Sounds", "Rebalancing", "Odd")),
                         ("Balance tweaks", "Looks & sound", "Odd"))

    def test_the_details_pills_use_it(self):
        from tests.test_mod_sheet import SheetBase, full_item
        case = SheetBase("setUp")
        case.setUp()
        self.addCleanup(case.doCleanups)
        item = full_item(tags=("Mod", "Rebalancing", "Visuals/Sounds", "Total Conversion", "Map", "<b>Odd</b>"),
                         requires=())
        sheet = case.sheet(item)
        pills = sheet.tags.findChildren(QLabel)
        self.assertEqual([pill.text() for pill in pills],
                         ["Balance tweaks", "Looks & sound", "Big overhauls", "Maps", "<b>Odd</b>"])
        for pill in pills:
            self.assertEqual(pill.textFormat(), Qt.TextFormat.PlainText)
        only_mod = case.sheet(full_item(tags=("Mod",), requires=()))
        self.assertIsNone(only_mod.tags, "Mod alone: no row of pills")

    def test_the_community_filters_and_cards_use_it(self):
        from tests.test_mods_community import CommunityBase
        self.assertIs(mods_community.TAG_WORDS, mod_tags.LIST_TAG_WORDS)
        case = CommunityBase("setUp")
        case.setUp()
        self.addCleanup(case.tearDown)
        self.addCleanup(case.doCleanups)
        buttons = case.panel.tag_buttons
        self.assertEqual(tuple(buttons), mods_api.TAGS)
        self.assertEqual([button.text() for button in buttons.values()],
                         [mod_tags.tag_label(tag) for tag in mods_api.TAGS])
        self.assertEqual(buttons["qol"].text(), "Quality of life")
        self.assertEqual(buttons["creatures"].text(), "Dinos")
        case.public_list("bence", "Tagged", tags=("pve", "creatures"))
        case.open()
        words = [label.text() for label in case.card("Tagged").findChildren(QLabel)]
        self.assertFalse({"PvE", "Dinos", "creatures"} & set(words), "its tags are under Details")


def engram(mod_id, title, author, subscribers, tags):
    row = dict(search_catalog(1)[0])
    row.update(id=mod_id, title=title, author=author, subscriptions=subscribers, tags=list(tags), requires=[],
               summary=f"{title}.", description=f"{title}.")
    return row


ENGRAMS = [
    engram("2000000001", "SS Free Auto Engrams Unlocker", "Sandi", 90_000, ("Mod", "Rebalancing")),
    engram("2000000002", "Monte's Auto Engrams Unlock", "Monte", 60_000, ("Mod", "Rebalancing")),
    engram("2000000003", "Advanced Engram Unlocker (auto engrams)", "Ana", 40_000, ("Mod", "Structures")),
    engram("2000000004", "Auto Engrams Lite", "Imre", 5_000, ("Mod", "Rebalancing")),
    engram("2000000005", "AUTO ENGRAMS", "Copycat", 300, ("Mod",)),
    engram("1428596566", "Auto Engrams!", "Chris", 1_500_000, ("Rebalancing",)),   # no "Mod" tag, listed last
]


class SameBestMatchEverywhere(BrowseBase):
    def setUp(self):
        super().setUp()
        self.server.catalog = search_catalog() + [dict(row) for row in ENGRAMS]

    def type(self, text):
        self.results.field.setText(text)
        self.results.start()
        self.assertTrue(pump(lambda: self.settled() and bool(self.results.cards)))

    def test_rank_matches_puts_the_name_typed_first(self):
        items = [ws.server_item(row) for row in ENGRAMS]
        for typed in ("Auto Engrams", "auto engrams", "AUTO ENGRAMS!!", " auto-engrams "):
            ranked = ws.rank_matches(typed, items)
            self.assertEqual([item.title for item in ranked[:2]], ["Auto Engrams!", "AUTO ENGRAMS"], typed)
            self.assertEqual([item.id for item in ranked[2:]], [row["id"] for row in ENGRAMS[:4]],
                             "the rest keep the server's order")
            self.assertEqual(len(ranked), len(items), "nothing is left out")
        boosted = ws.rank_matches("auto engrams", items, ("Structures",))
        self.assertEqual([item.title for item in boosted[:3]],
                         ["Auto Engrams!", "AUTO ENGRAMS", "Advanced Engram Unlocker (auto engrams)"])
        self.assertEqual(ws.rank_matches("", items), tuple(items))

    def test_a_lists_add_search_and_browse_find_it_first(self):
        added = self.workshop.search("Auto Engrams")
        self.assertEqual((added.items[0].title, added.items[0].author, added.items[0].subscribers),
                         ("Auto Engrams!", "Chris", 1_500_000))
        self.open()
        self.type("auto engrams")
        first = self.results.cards[0].item
        self.assertEqual((first.title, first.author), ("Auto Engrams!", "Chris"), "the author reaches the card")
        self.assertEqual([card.item.id for card in self.results.cards], [item.id for item in added.items],
                         "the same words, the same list, in both places")
        asked = [body for body in self.searches() if body["text"]]
        self.assertEqual(asked, [{"gameId": "ark_se", "text": "Auto Engrams", "sort": "popular", "page": 1}],
                         "one shared request: Browse shows the page the Add search read")

    def test_the_plain_search_view_shows_it_first(self):
        plain = wr.WorkshopResults(lambda _id: False, self.workshop, self.pictures, "Add")
        self.addCleanup(plain.deleteLater)
        plain.show()
        plain.field.setText("Auto Engrams")
        plain.start()
        self.assertTrue(pump(lambda: bool(plain.cards)))
        self.assertEqual(plain.cards[0].item.title, "Auto Engrams!")

    def test_a_chip_never_hides_the_best_match(self):
        self.open()
        for tag in ("Structures", "Map"):   # one it lacks, and one no engram mod has
            with self.subTest(chip=tag):
                self.results.field.setText("")
                self.results.pick_all()
                pump(self.settled)
                self.results.chips[tag].click()
                self.assertTrue(pump(self.settled))
                self.type("auto engrams")
                titles = [card.item.title for card in self.results.cards]
                self.assertEqual(titles[0], "Auto Engrams!")
                self.assertEqual(len(titles), len(ENGRAMS), "every match shows: the chip only lifts its mods")
                self.assertEqual(self.results.status.text(), "")
                self.assertEqual(self.results.tags, (tag,), "the chip stays on")
                self.assertEqual(self.results.chips[tag].property("kind"), "primary")
                self.assertTrue(all("tags" not in body for body in self.searches() if body["text"]),
                                "words search every category")
        self.results.field.setText("")
        self.results.pick_all()
        pump(self.settled)
        self.results.chips["Structures"].click()
        pump(self.settled)
        self.type("auto engrams")
        titles = [card.item.title for card in self.results.cards]
        self.assertEqual(titles[:3], ["Auto Engrams!", "AUTO ENGRAMS", "Advanced Engram Unlocker (auto engrams)"],
                         "the name typed, then the chip's own mods, then the rest")
        # without words the chip filters again
        self.results.field.setText("")
        self.assertTrue(pump(self.settled))
        self.assertEqual(self.results.query, ("", "subscribed", ("Structures",)))
        self.assertTrue(all("Structures" in card.item.tags for card in self.results.cards))

    def test_the_keyless_fallback_ranks_the_same_way(self):
        class Page:
            def search(self, text):
                return ws.SearchPage(text, tuple(ws.server_item(row) for row in ENGRAMS), len(ENGRAMS))

            def cached(self, text):
                return None
        steam = ws.SteamWorkshop(Page())
        self.assertEqual(steam.search("auto engrams").items[0].title, "Auto Engrams!")
        gone = ws.ServerWorkshop(self.server.route, steam)
        gone.gone = True
        self.assertEqual(gone.search("auto engrams").items[0].title, "Auto Engrams!")
        self.assertEqual(gone.browse("auto engrams", "subscribed", ("Map",), 1).items[0].title, "Auto Engrams!")


class NoDescribeFromBrowse(BrowseBase):
    def test_browsing_searching_and_filtering_never_ask_for_a_summary(self):
        self.server.describe_live = self.server.limits_live = True
        self.open()
        self.results.chips["Creatures"].click()
        pump(self.settled)
        self.results.field.setText("primal")
        self.results.start()
        pump(self.settled)
        self.assertTrue(self.results.cards)
        paths = {path for path, _body in self.server.calls}
        self.assertEqual(paths, {"mods/search"})
        _ = NoPage


if __name__ == "__main__":
    unittest.main()
