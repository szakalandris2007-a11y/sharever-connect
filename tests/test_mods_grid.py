"""The Mods page's cards (0.5.6): one Add a mod, the world's name once it is in, Undo, one category at a time, and up to
three cards a row. The world's site and the Workshop are fakes."""

from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea

from sharever_connect import workshop_search as ws
from sharever_connect.views import mods_browse, mods_grid
from sharever_connect.workshop_search import WorkshopItem
from tests.test_mods_browse import NoPage, pump
from tests.test_mods_page import WORLD, Base

SPYGLASS = WorkshopItem("1404697612", "Awesome Spyglass!", size=4 * 1024 ** 2, tags=("Mod", "Creatures"),
                        summary="Look at a creature\nand see its level.")
NEEDY = WorkshopItem("839162288", "Primal Fear", requires=("893735676",))


class Cards(Base):
    def card(self, item=SPYGLASS):
        card = self.view.search.make_card(item)
        self.view.search.cards.append(card)
        self.addCleanup(card.deleteLater)
        return card

    def two_worlds(self):
        self.view.model._worlds = lambda: [(WORLD, "Primal Sunday"), ("22222222-2222-4222-8222-222222222222", "Ragnarok")]

    def test_a_card_is_its_picture_name_facts_and_details(self):
        card = self.card()
        self.assertEqual((card.title.text(), card.by.text(), card.line.text()),
                         ("Awesome Spyglass!", "Creatures", "4 MB"))
        self.assertNotIn(SPYGLASS.summary.split("\n")[0], " ".join(
            words.text() for words in card.findChildren(QLabel)), "no description")
        self.assertEqual([control.text() for control in card.findChildren(QPushButton)], ["Details"], "and Add is the picture itself")
    def test_a_tall_window_keeps_the_page_together(self):
        self.view.resize(1180, 3000)
        self.view.show()
        self.addCleanup(self.view.hide)
        for _ in range(5):
            QApplication.processEvents()
        self.assertTrue(self.view.intro.isVisible())
        self.assertLessEqual(self.view.intro.y() - self.view.search.field.height(), 40)

    def test_a_press_under_the_picture_and_details_open_it_and_the_picture_adds(self):
        card, opened, added = self.card(), [], []
        card.opened.connect(opened.append)
        card.add.connect(added.append)
        card.more.click()
        QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=card.rect().bottomLeft() + QPoint(20, -20))
        self.assertEqual((opened, added), ([SPYGLASS] * 2, []))
        card.picture.click()
        self.assertEqual((len(opened), added), (2, [SPYGLASS]))
    def test_with_one_world_add_puts_it_in_at_once_and_undo_takes_it_out(self):
        actions = []
        self.ctx.toast = lambda title, body="", tone="", action=None: (self.toasts.append((title, body)),
                                                                      actions.append(action))
        card = self.card()
        self.site.mods = [{"id": "1", "label": "One", "enabled": True}]
        card.button.click()
        self.assertEqual([mod["id"] for mod in self.site.mods], ["1", SPYGLASS.id], "after the world's own")
        self.assertEqual(self.toasts[-1][0], "Added to Primal Sunday")
        self.assertEqual((card.button.text(), card.button.accessibleName()),
                         ("Added", "Awesome Spyglass!: In Primal Sunday"))
        words, undo = actions[-1]
        self.assertEqual(words, "Undo")
        undo()
        self.assertEqual([mod["id"] for mod in self.site.mods], ["1"])
        self.assertEqual(card.button.text(), "Add")

    def test_a_refused_add_says_why_and_the_card_stays(self):
        self.site.stale = 9
        card = self.card()
        card.button.click()
        self.assertEqual(self.toasts[-1][0], "Awesome Spyglass! wasn’t added")
        self.assertEqual(card.button.text(), "Add")

    def test_with_more_worlds_a_short_list_asks_where(self):
        self.two_worlds()
        card = self.card()
        card.button.click()
        words = [action.text() for action in self.view.adding.actions() if not action.isSeparator()]
        self.assertEqual(words, ["Primal Sunday", "Ragnarok", "One of my lists"])
        self.view.adding.trigger_text("Primal Sunday")
        self.assertEqual([mod["id"] for mod in self.site.mods], [SPYGLASS.id])
        self.assertEqual((card.button.text(), card.button.toolTip()), ("Added", "In Primal Sunday"))
        menu = self.view.add_menu(SPYGLASS, self.view.model.worlds(), self.view.worlds_with(SPYGLASS.id))
        inside, other = menu.actions()[:2]
        self.assertFalse(inside.isEnabled(), "it is there already")
        self.assertTrue(other.isEnabled())

    def test_mods_it_needs_are_named_before_anything_is_added(self):
        self.card(NEEDY).button.click()
        dialog = self.last(mods_browse.AddToWorld)
        self.assertEqual(self.site.mods, [], "nothing yet")
        self.assertEqual([need.id for need in dialog.needs], ["893735676"])
        dialog.confirm_button.click()
        self.assertEqual([mod["id"] for mod in self.site.mods], ["893735676", NEEDY.id], "what it needs first")
        self.assertIn("with 1 mod it needs", self.toasts[-1][1])

    def test_a_world_read_by_this_pc_names_its_mods(self):
        self.ctx.client_mods = SimpleNamespace(lists={WORLD.replace("-", ""): ((SPYGLASS.id,), 0.0)}, details={})
        card = self.card()
        self.view.show_worlds()
        self.assertEqual((card.button.text(), card.button.toolTip()), ("Added", "In Primal Sunday"))

    def test_more_worlds_are_counted(self):
        self.assertEqual(mods_grid.in_worlds(("A", "B")), "In 2 of your worlds")
        self.assertEqual(mods_grid.in_worlds(("A name far too long for a button",)), "In A name far too long for…")


class Browsing(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(ws, "_server", ws.ServerWorkshop(self.server.route, NoPage()))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.view)
        self.addCleanup(self.scroll.deleteLater)
        self.addCleanup(self.scroll.hide)
        self.scroll.resize(1144, 860)
        self.scroll.show()
        self.results = self.view.search
        self.assertTrue(pump(lambda: len(self.results.cards) == 24 and not self.results.queue))

    def settled(self):
        return not self.results.queue and not self.results.loading and self.results.cards

    def test_the_cards_a_row_follow_the_room(self):
        for width, columns in ((1144, 4), (1240, 5), (760, 3), (600, 2), (1144, 4)):
            with self.subTest(width=width):
                self.scroll.resize(width, 640)
                pump(lambda: False, 0.2)
                self.assertEqual(self.results.columns, columns)
                self.assertLessEqual(self.view.width(), self.scroll.viewport().width(), "nothing goes past the edge")
                tops = {card.y() for card in self.results.cards[:columns]}
                self.assertEqual(len(tops), 1)
                self.assertEqual(len({card.height() for card in self.results.cards[:columns]}), 1, "one height a row")

    def test_every_row_lines_up_also_the_last_one(self):
        """Cards lie in blocks of whole rows; a last block with less than one row kept no room for its empty columns."""
        for cards in (24, 21):
            while len(self.results.cards) > cards:
                card = self.results.cards.pop()
                self.results.block_of(card).removeWidget(card)
                card.hide()
                card.deleteLater()
            self.results.place_cards()
            for width, columns in ((1240, 5), (2400, 6), (1144, 4), (760, 3)):
                with self.subTest(cards=cards, columns=columns):
                    self.scroll.resize(width, 860)
                    pump(lambda: False, 0.2)
                    self.assertEqual((len(self.results.cards), self.results.columns), (cards, columns))
                    lefts = [card.mapTo(self.results, QPoint()).x() for card in self.results.cards]
                    self.assertEqual(lefts, [lefts[at % columns] for at in range(cards)])
                    widths = {card.width() for card in self.results.cards}
                    self.assertLessEqual(max(widths) - min(widths), 1, widths)

    def test_one_category_at_a_time(self):
        chips = self.results.chips
        chips["Structures"].click()
        self.assertTrue(pump(self.settled))
        chips["Creatures"].click()
        self.assertTrue(pump(self.settled))
        self.assertEqual(self.results.tags, ("Creatures",))
        self.assertEqual([tag for tag, chip in chips.items() if chip.on], ["Creatures"])
        self.assertFalse(self.results.all_chip.on)
        chips["Creatures"].click()
        self.assertEqual(self.results.tags, (), "the same one again: all of them")
        self.assertTrue(self.results.all_chip.on)

    def test_the_order_is_a_short_list_beside_the_search(self):
        order = self.results.order
        self.assertEqual([order.itemText(index) for index in range(order.count())],
                         ["Popular", "Trending", "Updated", "New"])
        self.assertEqual(order.shown_text(), "Popular", "not cut")
        self.assertTrue(self.results.sort_row.isHidden(), "the old tabs")
        order.choose(3)
        self.assertTrue(pump(self.settled))
        self.assertEqual(self.results.sort, "newest")
        self.results.field.setText("primal")
        self.results.start()
        self.assertEqual(order.currentIndex(), -1, "words come best match first")
        self.assertFalse(order.isEnabled())
