"""mod_warnings (23 Dec, the owner: Browse lists mods named "Discontinued", "[BROKEN]" or "Testing" beside the rest):
the one rule list, what it hits and what it leaves alone, the calm amber "May not work" on a Browse card, and
the one hint line in Details. Nothing reaches the network."""

import unittest

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication

from sharever_connect import mod_warnings
from sharever_connect import workshop_search as ws
from sharever_connect.components import apply_theme
from sharever_connect.views import workshop_results as wr

APP = QApplication.instance() or QApplication([])

HITS = ("Discontinued", "Super Structures (DISCONTINUED)", "[BROKEN] Dino Colours", "Broken Tames Fix",
        "Old Stacks - deprecated", "Outdated: Better Beacons", "DO NOT USE - Old Version", "do not use this one",
        "Do-Not-Use build", "do_not_use", "My Map (Testing)", "[TEST] New Dinos", "test", "Test_build",
        "Mod Test 2", "Dino Storage v2 [Outdated]", "Raft mod - TESTING ONLY", "Discontinued!", "Árvíz (broken)")
MISSES = ("", "Structures Plus (S+)", "Testament of the Ancients", "Contest Winners Pack", "Latest Dinos",
          "Greatest Hits", "Protest Signs", "Tested and Stable", "Tests of Strength", "Unbroken Bonds",
          "Heartbroken Wyvern", "Do Not Disturb Signs", "Use Not Do", "Attestation", "Outdatedness",
          "Detest", "Fastest Tames", "Playtest", "Retesting", "Discontinuedx")


class Rules(unittest.TestCase):
    def test_the_words_are_the_approved_list(self):
        self.assertEqual(mod_warnings.WORDS, ("discontinued", "broken", "deprecated", "outdated", "do not use",
                                              "test", "testing"))
        self.assertEqual(mod_warnings.LABEL, "May not work")
        self.assertEqual(mod_warnings.HINT, "The title says this mod may be discontinued or still in testing.")

    def test_whole_words_hit_in_any_case_and_in_brackets(self):
        for title in HITS:
            with self.subTest(title=title):
                self.assertTrue(mod_warnings.title_warning(title))
        for word in mod_warnings.WORDS:
            for shape in ("{}", "[{}]", "({})", "Mod - {}", "{}: Mod", "mod {} mod"):
                for cased in (word, word.upper(), word.title()):
                    self.assertTrue(mod_warnings.title_warning(shape.format(cased)), shape.format(cased))

    def test_words_that_only_contain_one_do_not_hit(self):
        for title in MISSES:
            with self.subTest(title=title):
                self.assertFalse(mod_warnings.title_warning(title))
        for odd in (None, 5, ["test"], b"test"):
            self.assertFalse(mod_warnings.title_warning(odd), "a title that isn't text is no warning")


def item(title):
    return ws.WorkshopItem("731604991", title, "Maker", 1_000_000, 977 * 1024, 1_700_000_000, "",
                           votes_up=99, votes_down=1, vote_score=0.99)


class OnACard(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)

    def card(self, title, width, **kwargs):
        card = wr.BrowseCard(item(title), **kwargs)
        self.addCleanup(card.deleteLater)
        card.resize(width, 300)
        card.show()
        for _ in range(3):
            APP.processEvents()
        card.resize(width, card.layout().totalHeightForWidth(width))
        for _ in range(3):
            APP.processEvents()
        return card

    def test_a_warned_title_has_the_amber_label_and_others_have_none(self):
        from sharever_connect.components import Pill, tip_words
        from tests.layout_fit import problems
        from tests.test_no_clipping import clipped
        for width in (440, 671, 735, 894):
            with self.subTest(width=width):
                plain = self.card("Snap Builder Plus", width, installed=True, in_list="In Ragnarok Feral Tiers")
                self.assertIsNone(plain.warning)
                self.assertEqual([pill.text.text() for pill in plain.findChildren(Pill)],
                                 ["Installed", "In Ragnarok Feral Tiers"])
                card = self.card("[BROKEN] Snap Builder Plus", width, installed=True,
                                 in_list="In Ragnarok Feral Tiers")
                pill = card.warning
                self.assertIsInstance(pill, Pill)
                self.assertEqual(pill.text.text(), "May not work")
                self.assertEqual(pill.property("tone"), "warning", "amber, never the error red")
                self.assertEqual(pill.text.textFormat(), Qt.TextFormat.PlainText)
                self.assertEqual(tip_words(pill.toolTip()), mod_warnings.HINT)
                self.assertTrue(pill.isVisibleTo(card))
                box = QRect(pill.mapTo(card, QPoint(0, 0)), pill.size())
                picture = QRect(card.picture.mapTo(card, QPoint(0, 0)), card.picture.size())
                self.assertTrue(picture.contains(box), "at the picture's foot, whole")
                self.assertGreaterEqual(pill.width(), pill.sizeHint().width(), "its words are never cut")
                self.assertEqual(card.height(), plain.height(), "it adds no line and no height")
                self.assertEqual(card.title.width(), plain.title.width(), "the name keeps its whole line")
                self.assertFalse(box.intersects(QRect(card.placeholder.mapTo(card, QPoint(0, 0)),
                                                      card.placeholder.size())))
                self.assertEqual(problems(card), [])
                self.assertEqual(clipped(card), [])

    def test_it_stays_over_a_picture_that_arrives(self):
        from PySide6.QtGui import QPixmap
        card = self.card("Old Mod (Discontinued)", 440)
        picture = QPixmap(wr.BROWSE_PICTURE, wr.BROWSE_PICTURE)
        picture.fill()
        card.show_picture(picture)
        APP.processEvents()
        self.assertTrue(card.warning.isVisibleTo(card))
        self.assertTrue(card.placeholder.isHidden())


class InDetails(unittest.TestCase):
    def sheet(self, title):
        from sharever_connect.views import mod_sheet
        from PySide6.QtWidgets import QWidget
        apply_theme(APP)
        host = QWidget()
        host.resize(1100, 760)
        self.addCleanup(host.deleteLater)
        mod = item(title)

        class Lookup:   # the sheet's one read answers here: nothing reaches Steam
            def items(self, ids):
                return {mod.id: mod} if mod.id in ids else {}

        sheet = mod_sheet.ModSheet(host, mod, mod_sheet.SheetActions(workshop=Lookup()))
        self.addCleanup(sheet.deleteLater)
        return sheet

    def test_one_hint_line_only_for_a_warned_title(self):
        from sharever_connect.views.mods_parts import NoteLine
        warned = self.sheet("Dino Colours (Testing)")
        self.assertIsInstance(warned.title_hint, NoteLine)
        self.assertEqual(warned.title_hint.text.text(), mod_warnings.HINT)
        self.assertEqual(sum(line.text.text() == mod_warnings.HINT for line in warned.body.findChildren(NoteLine)),
                         1, "one line")
        self.assertNotRegex(mod_warnings.HINT + mod_warnings.LABEL, r"(?i)\b(we|us|our)\b")
        plain = self.sheet("Contest Winners Pack")
        self.assertIsNone(plain.title_hint)
        self.assertNotIn(mod_warnings.HINT, [line.text.text() for line in plain.body.findChildren(NoteLine)])


if __name__ == "__main__":
    unittest.main()
