"""Round 2, step 7: Help. "How can I help?", search, six compact popular topics three a line, three guides,
the answers in folding groups, and the "Still stuck? Ask me." card."""
from unittest.mock import patch

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel

from sharever_connect.components import FoldCard
from sharever_connect.views import help as help_view
from sharever_connect.views.common import HELP, SETTINGS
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

    def test_search_rows_get_their_height_when_the_answers_change(self):
        # build18: the results card kept the height of its first rows, and the help site's answers showed as
        # empty boxes (the section reorder left a stale size cache). Every row must show its words.
        from sharever_connect.views.help_api import SearchResult
        _, page = self.page()
        page.search.setText("how do I invite")
        page.run_search()
        for _ in range(4):
            self.app.processEvents()
        backend = page.backend
        backend.results = [SearchResult(str(i), f"Invite a friend {i}", "Open Friends and add them by username.",
                                        "https://sharever.app/help/x") for i in range(3)]
        backend.search_state, backend.query = "done", "how do I invite"
        page.update_from_backend()
        for _ in range(10):
            self.app.processEvents()
        self.assertGreaterEqual(len(page.result_rows), 3)
        for row in page.result_rows:
            self.assertGreaterEqual(row.height(), row.minimumSizeHint().height())
            for part in row.findChildren(QLabel):
                if part.isVisibleTo(row):
                    self.assertGreaterEqual(part.height(), part.fontMetrics().height(), part.text())
        self.assertGreaterEqual(page.results_card.height(), sum(r.height() for r in page.result_rows))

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

    def test_the_guides_walk_the_steps_left_on_this_pc(self):
        # 21 Dec: made for this PC (tests/test_help_guides.py): steps, not minutes; done ones last.
        from sharever_connect.views import guides
        window, page = self.page(2560, 1440)
        self.assertEqual(page.guides.columns, 3, "three guides, three a line: none alone on a row")
        found = guides.guides(window.ctx, window.ui)
        self.assertEqual([g.tag.text() for g in page.guide_cards], [x.tag for x in found])
        self.assertEqual([g.picture.emblem for g in page.guide_cards], [x.emblem for x in found])
        self.assertEqual(sorted(x.emblem for x in found), ["icon:play", "icon:rocket", "icon:userplus"])
        self.assertLessEqual(page.guides.height(), 110 + 2, "no empty band around the guides")
        for guide in page.guide_cards:
            self.assertEqual(guide.height(), 110)
            self.assertEqual(guide.picture.size().toTuple(), (88, 68))
            self.assertEqual(guide.picture.art_size, 60)
            self.assertLess(guide.picture.x(), guide.title.mapTo(guide, guide.title.rect().topLeft()).x(),
                            "the picture sits on the left")
            self.assertEqual(guide.tag.property("role"), "guide-tag")
            self.assertEqual(guide.title.property("role"), "support-title")
            self.assertEqual(guide.caption.text(), guide.caption.full, "the caption fits on its one line")
        with patch.object(type(window.tour), "open_walk") as walked:
            for guide in page.guide_cards:   # the tour has its own card at the top (tests/test_welcome_tour.py)
                guide.click()
        self.assertEqual([c.args[0] for c in walked.call_args_list], [x.title for x in found])

    def test_a_topic_goes_to_its_exact_place(self):
        # the owner (20 Dec): popular topics open the exact control, like Take me there, not only the page.
        window, page = self.page()
        with patch.object(type(window), "take_me_there") as went:
            page.topics.items[0].click()
            page.topics.items[2].click()
        self.assertEqual([c.args for c in went.call_args_list],
                         [(SETTINGS, "check-updates"), (help_view.WORLDS, "world-action")])
        self.assertEqual(help_view.TARGETS[help_view.TOPIC_ANSWERS["Continue a crew world here"]], "world-action")
        for title, _caption, _page, _glyph in help_view.TOPICS:
            self.assertIn(help_view.TOPIC_ANSWERS.get(title, title), help_view.TARGETS, title)

    def test_one_field_and_the_ai_warning_only_on_ai_answers(self):
        # build18 (the owner, card "Egy mező mindenre"): one field searches and asks; "can be wrong" sits on the
        # AI answer's chip only, never on the page before (the old AI tags and lines confused him).
        from sharever_connect.views.help_api import Answer
        _window, page = self.page()
        self.assertEqual(page.search.placeholderText(), "Search or ask, like “friends can’t join”")
        self.assertTrue(page.ask_top.isVisibleTo(page))
        self.assertEqual(page.ask_top.text(), "Ask")
        self.assertFalse(page.ask_box.isVisibleTo(page), "no second field before an answer")
        shown = " ".join(w.text() for w in page.findChildren(QLabel) if w.isVisibleTo(page))
        self.assertNotIn("can be wrong", shown)
        self.assertNotIn(" AI", f" {shown} ".replace("no AI", ""))
        page.add_answer(Answer("Why?", "1. One\n2. Two", "ai"))
        page.add_answer(Answer("How?", "Ready.", "faq"))
        self.assertEqual([c.source.text() for c in page.cards], ["AI answer · can be wrong", "Ready answer · no AI"])
        self.assertEqual([c.chip.property("tone") for c in page.cards], ["warning", "success"])

    def test_less_text_still_stuck_and_common_problems(self):
        # 21 Dec: Still stuck is its title and three buttons (Discord shows the name); a problem's sentence
        # opens on a click of its row, and is its tooltip.
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        _window, page = self.page()
        texts = [w.text() for w in page.stuck.findChildren(QLabel)]
        self.assertNotIn(help_view.STUCK_TEXT, texts)
        self.assertEqual(page.discord.text(), "uborka.a")
        group = page.answer_groups[0]
        group.set_expanded(True, animate=False)
        for _ in range(4):
            self.app.processEvents()
        row = next(r for r in group.findChildren(help_view.AnswerRow))
        self.assertTrue(row.detail.isHidden(), "the sentence waits for a click")
        self.assertTrue(row.toolTip())
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=QPoint(40, 10))
        for _ in range(40):
            self.app.processEvents()
            QTest.qWait(10)
        self.assertFalse(row.detail.isHidden())

    def test_the_search_answers_at_once_with_connects_own_places(self):
        _window, page = self.page()
        page.backend.search = lambda query: setattr(page.backend, "search_state", "busy") or setattr(
            page.backend, "query", query)
        page.search.setText("mods")
        page.run_search()
        self.assertTrue(page.results_card.isVisibleTo(page), "no wait for the help site")
        self.assertEqual(page.result_rows[0].title.text(), "Add mods to a world")

    def test_the_pages_own_search_works_without_the_help_site(self):
        # Coordinator: typing "friend" in Help's own box showed empty bars. An engine with no help search must
        # still show Connect's own answer, with its words, at once.
        _window, page = self.page()
        page.backend.hosting = object()
        page.search.setText("friend")
        page.run_search()
        self.assertEqual(page.backend.search_state, "failed")
        self.assertTrue(page.results_card.isVisibleTo(page))
        self.assertEqual([row.title.text() for row in page.result_rows], ["Friends and invites"])
        self.assertTrue(all(row.title.text() and row.height() > 0 for row in page.result_rows))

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
        self.assertEqual(len(texts), 17)   # + mods, map, report, remove (20 Dec), the tour on Home, what Connect sends, open source (21 Dec)
        # build13 plan: every answer says Take me there; its accessible name says where it goes.
        self.assertEqual(set(texts), {"Take me there"})
        names = [b.accessibleName() for g in page.answer_groups for row in g.rows for b in row.findChildren(QPushButton)]
        for place in ("Worlds", "Settings", "Home"):
            self.assertTrue(any(name.endswith(f"on {place}") for name in names), place)

