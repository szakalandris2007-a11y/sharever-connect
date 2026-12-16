"""Round 2, step 7: Help. "How can I help?", search, six compact popular topics three a line, three guides,
the answers in folding groups, and the "Still stuck? Ask me." card."""
from unittest.mock import patch

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel

from sharever_connect.components import FoldCard
from sharever_connect.views import help as help_view
from sharever_connect.views.common import HELP
from tests import test_ui


class HelpPageTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def page(self, width=1360, height=900):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.resize(width, height)
        window.show()
        self.addCleanup(window.hide)
        window.open_view(HELP)
        window.page_enter.tween.finish()
        for _ in range(6):
            self.app.processEvents()
        return window, window.views[HELP]

    def test_the_header_asks_how_i_can_help(self):
        _, page = self.page()
        self.assertEqual(page.heading.text(), "How can I help?")
        self.assertEqual(page.subtitle.text(), "Quick answers first. Ask me if you’re stuck.")
        eyebrows = [w.text().upper() for w in page.findChildren(QLabel) if w.property("role") == "eyebrow"]
        self.assertEqual(eyebrows[0], "HELP")
        self.assertTrue(page.search.isVisible())

    def test_six_compact_topics_three_a_line_with_icons(self):
        _, page = self.page()
        self.assertEqual(page.topics.columns, 3)
        cards = page.topics.items
        self.assertEqual(len(cards), 6)
        self.assertTrue(all(card.tile is not None for card in cards))
        self.assertEqual([c.accessibleName() for c in cards], [t[0] for t in help_view.TOPICS])
        for card in cards:
            self.assertEqual(card.height(), 78)
            self.assertEqual(card.tile.width(), 44)
            title, caption = card.words
            self.assertEqual(title.text(), title.full, "the title never wraps or cuts off")
            self.assertEqual(title.height(), title.sizeHint().height(), "one line")
            self.assertNotIn("→", caption.full)
            self.assertLessEqual(caption.mapTo(card, caption.rect().bottomLeft()).y(), card.height())
        self.assertEqual(cards[2].words[1].full, "Start here gets the latest save.")

    def test_the_guides_open_the_setup_guide_at_their_step(self):
        from sharever_connect.views.guide import STEPS
        window, page = self.page(2560, 1440)
        self.assertEqual(page.guides.columns, 2, "four guides, two a line: none alone on a row")
        self.assertEqual([g.tag.text() for g in page.guide_cards], ["Guide · 2 min"] * 4)
        self.assertEqual([g.picture.emblem for g in page.guide_cards],
                         ["icon:compass", "icon:rocket", "icon:swap", "icon:puzzle"])
        self.assertLessEqual(page.guides.height(), 2 * 110 + 16 + 2, "no empty band around the guides")
        for guide in page.guide_cards:
            self.assertEqual(guide.height(), 110)
            self.assertEqual(guide.picture.size().toTuple(), (88, 68))
            self.assertEqual(guide.picture.art_size, 60)
            self.assertLess(guide.picture.x(), guide.title.mapTo(guide, guide.title.rect().topLeft()).x(),
                            "the picture sits on the left")
            self.assertEqual(guide.tag.property("role"), "guide-tag")
            self.assertEqual(guide.title.property("role"), "support-title")
            self.assertEqual(guide.caption.text(), guide.caption.full, "the caption fits on its one line")
        with patch.object(type(window), "open_guide") as opened:
            for guide in page.guide_cards[1:]:   # the first is the welcome tour (tests/test_welcome_tour.py)
                guide.click()
        self.assertEqual([c.args[0] for c in opened.call_args_list],
                         [STEPS.index("link"), STEPS.index("world"), STEPS.index("invite")])

    def test_answers_are_folding_groups_with_one_line_summaries(self):
        window, page = self.page()
        self.assertEqual(len(page.answer_groups), 3)
        for group in page.answer_groups:
            self.assertIsInstance(group, FoldCard)
            self.assertFalse(group.expanded)
            self.assertRegex(group.summary.text(), r" · \d answers$")
        titles = [group.title.text() for group in page.answer_groups]
        self.assertEqual(titles, ["Playing and hosting", "Friends and saves", "The app and problems"])
        every = {answer for *_, answers in help_view.ANSWER_GROUPS for answer in answers}
        self.assertEqual(every, {title for _, title, _, _ in help_view.IN_APP}, "every answer has a group")

    def test_still_stuck_card_offers_discord_report_and_ask(self):
        window, page = self.page()
        texts = [w.text() for w in page.stuck.findChildren(QLabel)]
        self.assertIn("Still stuck? Ask me.", texts)
        self.assertEqual(page.report.property("kind"), "primary")
        page.discord.click()
        self.assertEqual(QGuiApplication.clipboard().text(), "uborka.a")
        with patch.object(type(window), "report_problem") as report:
            page.report.click()
        report.assert_called_once()
        self.assertTrue(page.stuck.isAncestorOf(page.ask_open))
        self.assertEqual(page.ask_open.text(), "Ask a question")
        order = [page.discord, page.ask_open, page.report]
        xs = [b.mapTo(page, b.rect().topLeft()).x() for b in order]
        self.assertEqual(xs, sorted(xs), "Copy Discord name, Ask a question, then Report a problem last")
        self.assertLess(page.guides.y(), page.stuck.y())
        self.assertLess(page.answer_groups[-1].mapTo(page, page.answer_groups[-1].rect().topLeft()).y(),
                        page.stuck.mapTo(page, page.stuck.rect().topLeft()).y())

    def test_an_unlinked_pc_gets_one_quiet_line_in_the_same_card(self):
        from sharever_connect.device_session import ConnectionState
        window, page = self.page()
        page.linked_override = None
        with patch.object(type(page), "linked", new=property(lambda self: False)):
            page.refresh()
            self.app.processEvents()
            self.assertFalse(page.ask_open.isEnabled())
            self.assertTrue(page.unlinked.isVisible())
            self.assertTrue(page.stuck.isAncestorOf(page.unlinked), "inside the Still stuck card, not a yellow box")
            words = [w.text() for w in page.unlinked.findChildren(QLabel)]
            self.assertIn("Sign in to ask a question here.", words)
            self.assertEqual(page.link.property("kind"), "link")
        with patch.object(type(page), "linked", new=property(lambda self: True)):
            page.refresh()
            self.assertFalse(page.unlinked.isVisibleTo(page))
            self.assertTrue(page.ask_open.isEnabled())

    def test_each_answer_button_names_where_it_goes(self):
        from PySide6.QtWidgets import QPushButton
        _, page = self.page()
        texts = [b.text() for g in page.answer_groups for row in g.rows for b in row.findChildren(QPushButton)]
        self.assertEqual(len(texts), 10)
        self.assertNotIn("Open", texts)
        self.assertIn("Open Worlds", texts)
        self.assertIn("Open Settings", texts)
        self.assertIn("Open Home", texts)

