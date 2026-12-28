"""Help page and its engine backend. Fakes only: nothing here touches the network.

The redaction and context rules are tested on the engine, in tests/test_assistant.py."""

import json
import time
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect.ark_hosting import Evidence, Phase
from sharever_connect.components import apply_theme
from sharever_connect.device_session import ConnectionState
from sharever_connect.views import help as help_view, help_api
from sharever_connect.views.common import DIAGNOSTICS, HELP, HOME, HOSTING
from sharever_connect.views.help_api import (
    BROWSE_URL, EngineHelpBackend, HelpBackend, parse_answer, parse_error, parse_search, text_blocks, until_text)

CONVERSATION = "3f2a8c1e-1111-4222-8333-444455556666"
USER = "Alex"


def answer_doc(**changes):
    doc = {"answer": "Check the firewall first.\n\n- Open Hosting\n- Press Set up", "source": "ai",
           "links": [{"title": "Firewall help", "url": "https://sharever.app/help/firewall"},
                     {"title": "Evil", "url": "https://evil.example/x"},
                     {"title": "Discord", "url": "https://discord.gg/sharever"}],
           "conversationId": CONVERSATION, "quota": {"dailyLeft": 7, "monthlyLeftPercent": 55}}
    doc.update(changes)
    return doc


def help_module():
    from sharever_connect.views import help as module
    return module


# Parsing and errors -------------------------------------------------------------------------
class ParsingTests(unittest.TestCase):
    def test_search_results_are_plain_and_checked(self):
        doc = {"results": [
            {"id": "join", "title": "Friends can’t join", "snippet": "x" * 400, "url": "https://sharever.app/help/join"},
            {"id": "bad", "title": "Bad link", "snippet": "", "url": "http://sharever.app/help"},
            {"id": "notitle", "title": "", "url": "https://sharever.app/help"},
            "junk"] + [{"id": str(i), "title": f"T{i}", "url": "https://sharever.app/h"} for i in range(9)]}
        results = parse_search(200, doc)
        self.assertEqual(results[0].title, "Friends can’t join")
        self.assertEqual(len(results[0].snippet), help_api.SNIPPET_MAX)
        self.assertNotIn("Bad link", [item.title for item in results])
        self.assertLessEqual(len(results), 5)
        self.assertEqual(parse_search(200, {"results": []}), [])
        for status, body in ((404, None), (429, {"error": "rate_limited"}), (500, {}), (0, None), (200, {"x": 1})):
            self.assertIsNone(parse_search(status, body))

    def test_answer_keeps_safe_links_quota_and_conversation(self):
        answer = parse_answer("Why?", answer_doc())
        self.assertEqual(answer.links, (("Firewall help", "https://sharever.app/help/firewall"),))   # no Discord links
        self.assertEqual(answer.conversation_id, CONVERSATION)
        self.assertEqual(answer.source_line, "AI answer · can be wrong")
        self.assertEqual(answer.quota_line, "7 questions left today")
        self.assertFalse(answer.budget_low)
        faq = parse_answer("Why?", answer_doc(source="faq", quota={"dailyLeft": 1, "monthlyLeftPercent": 4},
                                              conversationId="not-a-uuid", answer="<b>x</b>" + "y" * 2000))
        self.assertEqual(faq.source_line, "Ready answer · no AI")
        self.assertEqual(faq.quota_line, "1 question left today")
        self.assertTrue(faq.budget_low)
        self.assertIsNone(faq.conversation_id)
        self.assertEqual(len(faq.text), help_api.ANSWER_MAX)
        self.assertIsNone(parse_answer("Why?", {"answer": ""}))
        self.assertEqual(text_blocks("One\ntwo\n\n- a\n- b\nAfter"),
                         [("p", "One two"), ("li", "a"), ("li", "b"), ("p", "After")])

    def test_an_answer_logs_only_its_kind_and_status(self):
        backend = HelpBackend()
        with self.assertLogs("sharever_connect.help", "INFO") as logs:
            backend._answered("My secret question", 200, answer_doc(source="faq", answer="Secret words"))
            backend._answered("My secret question", 200, answer_doc())
            backend._answered("My secret question", 429, {"error": "daily_limit"})
        self.assertEqual([r.getMessage() for r in logs.records],
                         ["help/ask 200 (ready answer)", "help/ask 200 (ai)", "help/ask 429 (none)"])

    def test_numbered_steps_become_a_list_even_on_one_line(self):
        # build18: "1. Friends can … 2. Crew members … 3. Create …" ran on as one paragraph.
        self.assertEqual(text_blocks("How:\n1. Open Friends\n2) Add them\n3. Invite"),
                         [("p", "How:"), ("ol", "Open Friends"), ("ol", "Add them"), ("ol", "Invite")])
        self.assertEqual(text_blocks("1. Friends can join. 2. Crew members host. 3. Create a world."),
                         [("ol", "Friends can join."), ("ol", "Crew members host."), ("ol", "Create a world.")])
        # Not a counted run: the line stays whole.
        self.assertEqual(text_blocks("Use version 2. Then restart 5. times"),
                         [("p", "Use version 2. Then restart 5. times")])
        self.assertEqual(text_blocks("1. One 3. Three"), [("ol", "One 3. Three")])

    def test_errors_use_the_server_message_else_friendly_fallbacks(self):
        now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
        reset = (now + timedelta(hours=5)).isoformat()
        daily = parse_error(429, {"error": "daily_limit", "resetsAt": reset}, now)
        self.assertEqual(daily.message,
                         "You’ve used today’s questions. They reset in 5 h. The articles still work.")
        self.assertIn("used up", parse_error(503, {"error": "monthly_limit"}).message)
        self.assertEqual(parse_error(503, None).kind, "monthly_limit")
        self.assertTrue(parse_error(401, {"error": "unauthorized"}).relink)
        self.assertIn("untick world info", parse_error(413, {"error": "too_large"}).message)
        self.assertIn("untick world info", parse_error(400, None).message)
        self.assertIn("isn’t available right now", parse_error(502, {"error": "ai_unavailable"}).message)
        self.assertTrue(parse_error(404, {"error": "whatever", "message": "Not here"}).dark)
        self.assertEqual(parse_error(0, None).message, help_api.OFFLINE)
        self.assertEqual(parse_error(429, {"error": "daily_limit", "message": "Back at midnight."}).message,
                         "Back at midnight.")
        self.assertEqual(until_text("garbage"), "tomorrow")
        self.assertEqual(until_text((now + timedelta(minutes=20)).isoformat(), now), "in 20 min")



# The engine backend, with a fake HostingJobs ---------------------------------------------------
class FakeJobs:
    """HostingJobs' Ask Sharever API: jobs return True and keep the callback, or False and never call back."""

    def __init__(self, runs=True, linked=True):
        self.runs, self.linked = runs, linked
        self.searches, self.asks, self.feedbacks = [], [], []

    def can_ask(self):
        return self.linked

    def search(self, query, callback):
        self.searches.append((query, callback))
        return self.runs

    def ask(self, question, context, conversation_id, callback):
        self.asks.append((question, context, conversation_id, callback))
        return self.runs

    def help_feedback(self, conversation_id, helpful):
        self.feedbacks.append((conversation_id, helpful))
        return self.runs


class EngineBackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def backend(self, **jobs):
        self.jobs = FakeJobs(**jobs)
        backend = EngineHelpBackend(self.jobs)
        self.addCleanup(backend.deleteLater)
        return backend

    def test_backend_for_is_the_engine(self):
        from types import SimpleNamespace
        jobs = FakeJobs()
        backend = help_api.backend_for(SimpleNamespace(hosting=jobs, device=None))
        self.addCleanup(backend.deleteLater)
        self.assertIsInstance(backend, EngineHelpBackend)
        self.assertIs(backend.hosting, jobs)
        self.assertFalse(hasattr(help_api, "HttpHelpBackend"))

    def test_search_reads_results_and_ignores_older_searches(self):
        backend = self.backend()
        backend.search("  friends can't join  ")
        query, first = self.jobs.searches[0]
        self.assertEqual((query, backend.search_state), ("friends can't join", "busy"))
        backend.search("saves")
        first(200, {"results": [{"id": "a", "title": "A", "url": "https://sharever.app/help/a"}]})
        self.assertEqual(backend.search_state, "busy")  # an older search finishing changes nothing
        self.jobs.searches[1][1](200, {"results": [{"id": "s", "title": "Saves", "url": "https://sharever.app/s"}]})
        self.assertEqual((backend.search_state, [item.title for item in backend.results]), ("done", ["Saves"]))
        backend.search("other")
        self.jobs.searches[2][1](0, None)  # offline: the page offers the help site
        self.assertEqual((backend.search_state, backend.results), ("failed", None))

    def test_search_that_cannot_run_falls_back_to_the_help_site(self):
        backend = self.backend(runs=False)
        seen = []
        backend.changed.connect(lambda: seen.append(backend.search_state))
        backend.search("join")
        self.assertEqual((backend.search_state, backend.results, seen), ("failed", None, ["failed"]))

    def test_ask_passes_context_and_conversation_and_reads_the_answer(self):
        backend = self.backend()
        seen = []
        backend.changed.connect(lambda: seen.append(backend.ask_state))
        backend.ask("Why?", {"page": "help"}, CONVERSATION)
        question, context, conversation, done = self.jobs.asks[0]
        self.assertEqual((question, context, conversation), ("Why?", {"page": "help"}, CONVERSATION))
        done(200, answer_doc())
        self.assertEqual(seen, ["busy", "done"])
        self.assertEqual(backend.answer.conversation_id, CONVERSATION)
        self.assertEqual(backend.answer.text.splitlines()[0], "Check the firewall first.")

    def test_status_zero_is_offline(self):
        backend = self.backend()
        backend.ask("Why?")
        self.jobs.asks[0][3](0, None)
        self.assertEqual((backend.ask_state, backend.error.kind, backend.error.message),
                         ("failed", "offline", help_api.OFFLINE))
        self.assertFalse(backend.error.dark)

    def test_ask_that_cannot_run_shows_coming_soon(self):
        backend = self.backend(runs=False)
        seen = []
        backend.changed.connect(lambda: seen.append(backend.ask_state))
        backend.ask("Why?")
        self.assertEqual(seen, ["busy", "failed"])
        self.assertEqual((backend.error.kind, backend.error.message), ("unavailable", help_api.COMING_SOON))
        self.assertTrue(backend.error.dark)
        self.assertFalse(parse_error(500, {"error": "unavailable"}).dark)  # only the engine can say this

    def test_cancel_drops_a_late_answer(self):
        backend = self.backend()
        backend.ask("Why?")
        backend.cancel()
        self.assertEqual(backend.ask_state, "idle")
        self.jobs.asks[0][3](200, answer_doc())
        self.assertEqual((backend.ask_state, backend.answer), ("idle", None))

    def test_can_ask_follows_the_engine(self):
        self.assertTrue(self.backend().can_ask)
        self.assertFalse(self.backend(linked=False).can_ask)
        no_jobs = EngineHelpBackend(None)
        self.addCleanup(no_jobs.deleteLater)
        self.assertFalse(no_jobs.can_ask)
        no_jobs.search("join")
        self.assertEqual(no_jobs.search_state, "failed")
        no_jobs.ask("Why?")
        self.assertTrue(no_jobs.error.dark)
        no_jobs.feedback(CONVERSATION, True)  # nothing to send it to: no error

    def test_feedback_goes_to_help_feedback(self):
        backend = self.backend()
        backend.feedback(CONVERSATION, False)
        self.assertEqual(self.jobs.feedbacks, [(CONVERSATION, False)])


# The page ------------------------------------------------------------------------------------
class FakeBackend(HelpBackend):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.searches, self.asks, self.feedbacks, self.cancels = [], [], [], 0
        self.linked = True

    @property
    def can_ask(self):
        return self.linked

    def search(self, query):
        self.query, self.search_state = query, "busy"
        self.searches.append(query)

    def ask(self, question, context=None, conversation_id=None):
        self.question, self.ask_state = question, "busy"
        self.asks.append((question, context, conversation_id))
        self.changed.emit()

    def feedback(self, conversation_id, helpful):
        self.feedbacks.append((conversation_id, helpful))

    def cancel(self):
        self.cancels += 1
        self.ask_state = "idle"
        self.changed.emit()


class HelpPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        # Sections open instantly here, whatever Windows' animation setting is, so nothing hangs on the
        # wall clock. The tests that are about motion turn it back on for themselves and drive it by hand.
        previous = self.app.property("reduceMotion")
        self.app.setProperty("reduceMotion", True)
        self.addCleanup(self.app.setProperty, "reduceMotion", previous)

    def make(self, evidence=None, state=ConnectionState.CONNECTED):
        from tests.test_ui import IDLE, ScreenTests
        self.screens = ScreenTests("run")
        self.screens.app = self.app
        self.addCleanup(self.screens.doCleanups)
        self.backend = FakeBackend()
        with patch("sharever_connect.views.help_api.backend_for", return_value=self.backend):
            window = self.screens.make(evidence or IDLE, state=state)
        window.guide.hide()
        self.page = window.views[HELP]
        window.open_view(HELP)
        self.app.processEvents()
        return window

    def visible(self, widget):
        return widget.isVisibleTo(self.page)

    def ask(self, text="Friends can’t join my world"):
        """A first question goes in the one field (Enter); after an answer, the follow-up box asks."""
        page = self.page
        if self.visible(page.ask_box):
            page.question.setPlainText(text)
            page.send.click()
            return
        page.search.setText(text)
        page.submit()

    def test_help_has_its_own_sidebar_item(self):
        window = self.make()
        texts = [action.text() for action in window.more_menu.actions() if action.text()]
        self.assertIn("Diagnostics", texts)   # the ☰ menu keeps diagnostics, reports and updates
        self.assertTrue(window.nav[HELP].isChecked())   # Help has its own sidebar item (redesign phase 10)

    def test_help_reads_this_pc_only_after_a_press_and_finds_the_real_cause(self):
        """26 Dec 2026: the screen said "check free space", the log said that the world's folder was gone."""
        import logging
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from sharever_connect.event_log import JsonLines
        from sharever_connect.preparation_io import PrepareError
        from sharever_connect.views.common import DIAGNOSTICS
        window = self.make()
        page = self.page
        with TemporaryDirectory() as folder:
            handler = JsonLines(Path(folder) / "events.jsonl")
            try:
                raise PrepareError("The world folder could not be verified. Start it again.")
            except PrepareError:
                import sys
                handler.emit(logging.LogRecord("sharever_connect.crew_hosting", logging.WARNING, "", 0,
                                               "A handover step failed for Nora’s Island (code S05)", (), sys.exc_info()))
            handler.close()
            self.ask("S05 hiba")
            self.assertEqual(self.backend.asks[-1], ("S05 hiba", None, None))   # nothing goes along by itself
            self.backend._answered("S05 hiba", 200, answer_doc())
            self.app.processEvents()
            card = page.cards[-1]
            self.assertTrue(self.visible(card.look))
            self.assertTrue(self.visible(card.report))
            with patch.object(window.views[DIAGNOSTICS], "log_path", return_value=Path(folder) / "connect.jsonl"), \
                    patch("sharever_connect.views.help.known_names", return_value={"Nora"}):
                card.look.click()
            question, context, conversation = self.backend.asks[-1]
            self.assertEqual((question, conversation), ("S05 hiba", CONVERSATION))
            self.assertIn("PrepareError: The world folder could not be verified", context["logTail"])
            self.assertIn("code S05", context["logTail"])
            self.assertIn("Windows:", context["logTail"])   # Diagnostics' checks
            self.assertNotIn("Nora", context["logTail"])
            self.assertTrue(page.include.isChecked())
            self.backend._answered("S05 hiba", 200, answer_doc(answer="The folder is gone."))
            card = page.cards[-1]
            self.assertIsNone(card.look, "it has looked already")
            with patch.object(window, "report_problem") as report:
                card.report.click()
            self.assertIn("S05 hiba", report.call_args.args[0])
            self.assertIn("The folder is gone.", report.call_args.args[0])

    def test_the_x_closes_an_answer_and_the_last_one_ends_the_conversation(self):
        self.make()
        page = self.page
        self.ask("one")
        self.backend._answered("one", 200, answer_doc())
        self.ask("two")
        self.backend._answered("two", 200, answer_doc())
        first, second = page.cards
        first.close_x.click()
        self.assertEqual((page.cards, page.conversation_id), ([second], CONVERSATION))
        second.close_x.click()
        self.assertEqual((page.cards, page.conversation_id), ([], None))
        self.app.processEvents()
        for gone in (page.ask_box, page.ask_open, page.restart, page.asking):
            self.assertFalse(self.visible(gone))
        self.assertEqual(page.search.text(), "one", "the words in the field stay")
        page.submit()   # the same question, the same answer: it shows again
        self.assertEqual(self.backend.asks[-1], ("one", None, None))
        self.backend._answered("one", 200, answer_doc())
        self.assertEqual(len(page.cards), 1)
        self.app.processEvents()
        self.assertTrue(self.visible(page.ask_box))
        page.cards[0].close_x.click()
        for _ in range(2):   # a notice closes too, and comes again when the site is still away
            page.submit()
            self.backend._answered("one", 503, {"error": "ai_unavailable"})
            self.assertEqual(len(page.cards), 1)
            page.cards[0].close_x.click()
            self.assertEqual(page.cards, [])

    def test_closing_the_answer_keeps_a_half_written_follow_up(self):
        self.make()
        page = self.page
        self.ask("one")
        self.backend._answered("one", 200, answer_doc())
        page.question.setPlainText("and on the lapt")
        page.cards[0].close_x.click()
        self.app.processEvents()
        self.assertEqual(page.question.toPlainText(), "and on the lapt")
        self.assertTrue(self.visible(page.ask_box))
        self.assertEqual(page.ask_title.text(), "Ask Sharever Help")
        page.send.click()
        self.assertEqual(self.backend.asks[-1], ("and on the lapt", None, None), "a question of its own")
        self.backend._answered("and on the lapt", 200, answer_doc())
        self.assertEqual(len(page.cards), 1)
        page.question.setPlainText("never mind")
        page.cards[0].close_x.click()
        self.assertTrue(page.close_ask())   # Back
        self.settle()
        self.assertFalse(self.visible(page.ask_box))

    def test_a_late_answer_does_not_open_a_closed_one_again(self):
        """With the backend the app has: its answer comes back whenever the site is done."""
        self.make()
        page = self.page
        waiting = []
        engine = SimpleNamespace(can_ask=lambda: True, closed=False,
                                 ask=lambda question, context, conversation, done: waiting.append(done) or True)
        real = help_api.EngineHelpBackend(engine, page)
        real.changed.connect(page.update_from_backend)
        page.backend = real
        real.ask("one")
        waiting.pop()(200, answer_doc())
        shown = page.cards[0]
        page.look_and_ask("one")   # Check this PC and answer again
        self.assertEqual(real.ask_state, "busy")
        shown.close_x.click()
        self.assertEqual((real.ask_state, page.cards), ("idle", []))
        waiting.pop()(200, answer_doc())
        self.assertEqual((page.cards, page.conversation_id), ([], None))
        # Another answer closed meanwhile leaves the one on its way alone.
        for words in ("two", "three"):
            real.ask(words)
            waiting.pop()(200, answer_doc())
        real.ask("four", None, page.conversation_id)
        page.cards[0].close_x.click()
        waiting.pop()(200, answer_doc())
        self.assertEqual([card.asked for card in page.cards], ["three", "four"])

    def test_start_over_takes_the_old_answers_along(self):
        self.make()
        page = self.page
        for words in ("one", "two"):
            self.ask(words)
            self.backend._answered(words, 200, answer_doc())
        page.question.setPlainText("half a though")
        page.restart.click()
        self.app.processEvents()
        self.assertEqual((page.cards, page.conversation_id, page.question.toPlainText()), ([], None, ""))
        for gone in (page.ask_box, page.ask_open, page.restart, page.asking):
            self.assertFalse(self.visible(gone))
        self.ask("three")
        self.assertEqual(self.backend.asks[-1], ("three", None, None), "a new conversation")
        self.backend._answered("three", 200, answer_doc())
        self.app.processEvents()
        self.assertEqual([card.asked for card in page.cards], ["three"])
        self.assertTrue(self.visible(page.ask_box), "and it can be followed up")

    def away(self, window, seconds):
        """To another page and back after ``seconds``."""
        page = self.page
        now = [page.clock()]
        page.clock = lambda: now[0]
        window.open_view(DIAGNOSTICS)
        now[0] += seconds
        window.open_view(HELP)
        self.app.processEvents()

    def test_help_opens_as_new_after_ten_minutes_elsewhere(self):
        window = self.make()
        window.show()
        self.addCleanup(window.hide)
        page = self.page
        self.ask("battleye kick")
        self.backend._answered("battleye kick", 200, answer_doc())
        self.away(window, help_view.CLEAN_AFTER_S - 1)
        self.assertEqual((len(page.cards), page.search.text()), (1, "battleye kick"), "a short look elsewhere")
        self.away(window, help_view.CLEAN_AFTER_S)
        self.assertEqual((page.cards, page.conversation_id, page.search.text()), ([], None, ""))
        self.assertTrue(self.visible(page.front))
        for gone in (page.results_card, page.ask_row, page.ask_box, page.ask_open):
            self.assertFalse(self.visible(gone))

    def test_nothing_the_player_still_needs_is_cleaned_away(self):
        window = self.make()
        window.show()
        self.addCleanup(window.hide)
        page = self.page
        self.ask("one")
        self.backend._answered("one", 200, answer_doc())
        page.question.setPlainText("and on the lapt")
        self.away(window, 3600)
        self.assertEqual((len(page.cards), page.question.toPlainText()), (1, "and on the lapt"), "half written")
        page.question.clear()
        with patch.object(self.backend, "ask_state", "busy"):
            self.away(window, 3600)
            self.assertEqual(len(page.cards), 1, "an answer on its way")
        window.open_view(HOME)
        page.clock = lambda: 0.0
        page.left = -3600.0
        self.backend.ask("two")
        self.backend._answered("two", 200, answer_doc())   # it came while another page was on screen
        window.open_view(HELP)
        self.assertEqual([card.asked for card in page.cards], ["one", "two"], "not read yet")
        page.clock = help_view.time.monotonic
        window.hide()
        window.show()
        self.app.processEvents()
        self.assertEqual(len(page.cards), 2)

    def test_a_problem_handed_to_help_finds_it_clean(self):
        """Get help from another page: its words are searched, last hour's answer isn't under them."""
        window = self.make()
        page = self.page
        self.ask("one")
        self.backend._answered("one", 200, answer_doc())
        window.open_view(HOME)
        page.clock = lambda: page.left + 3600
        window.open_help("Friends can’t join", None, "hosting")
        self.app.processEvents()
        self.assertEqual((page.cards, page.search.text()), ([], "Friends can’t join"))
        self.assertTrue(self.visible(page.results_card))

    def test_the_page_does_not_jump_when_an_answer_goes(self):
        """What the player reads stays in place in every frame when an answer above it is closed."""
        from sharever_connect.components import scroll_area_of
        from tests.steady import Watch
        window = self.make()
        window.resize(1360, 700)
        window.show()
        window.tour.hide()
        self.addCleanup(window.hide)
        page = self.page
        for words in ("one", "two", "three"):
            page.backend.ask(words)
            self.backend._answered(words, 200, answer_doc())
        self.settle()
        bar = scroll_area_of(page).verticalScrollBar()
        third = page.cards[2]
        bar.setValue(third.mapTo(scroll_area_of(page).widget(), QPoint(0, 0)).y())   # the first two are above the view
        self.settle()
        page.cards[0].close_x.setFocus()
        at = third.mapTo(window, QPoint(0, 0)).y()
        watch, seen = Watch(window), []
        watch.keep = lambda: seen.append(third.mapTo(window, QPoint(0, 0)).y())   # at each painted frame
        watch.during(page.cards[0].close_x.click)
        self.assertGreater(len(seen), 1)
        self.assertEqual(set(seen), {at})
        bar.setValue(0)
        self.settle()
        page.cards[0].close_x.click()
        self.settle()
        self.assertEqual(bar.value(), 0)

    def test_a_how_to_question_offers_no_check_until_the_answer_did_not_help(self):
        self.make()
        self.ask("How do I invite friends")
        self.backend._answered("How do I invite friends", 200, answer_doc())
        self.app.processEvents()
        card = self.page.cards[-1]
        self.assertFalse(self.visible(card.look))
        self.assertFalse(self.visible(card.report))
        card.down.click()
        self.assertTrue(self.visible(card.look))
        self.assertTrue(self.visible(card.report))

    def test_the_names_connect_knows_are_collected(self):
        from types import SimpleNamespace as N
        from sharever_connect.views.help import known_names
        from sharever_connect.views.common import WORLDS
        ctx = N(hosting=N(worlds=[N(title="Alpha")], web_worlds=[N(title="Beta")]),
                social=N(crews=(N(name="Raiders", worlds=(("id", "Gamma"),)),), friends=N(friends=(N(name="Nora", handle="nora_x"),))),
                window=N(views={WORLDS: N(web=N(worlds=[{"name": "Delta", "hostName": "Nora-PC", "map": "TheIsland"}]))}))
        self.assertEqual(known_names(ctx), {"Alpha", "Beta", "Raiders", "Gamma", "Nora", "nora_x", "Delta", "Nora-PC"})

    def test_search_waits_for_typing_to_pause(self):
        self.make()
        page = self.page
        for text in ("z", "zz", "zzz", "zzzqqq"):
            page.search.setText(text)
        self.assertTrue(page.debounce.isActive())
        self.assertEqual(page.debounce.interval(), 300)
        self.assertEqual(self.backend.searches, [])
        deadline = time.monotonic() + 2
        while not self.backend.searches and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertEqual(self.backend.searches, ["zzzqqq"])
        page.search.setText("z")
        page.run_search()
        self.assertEqual(self.backend.searches, ["zzzqqq"])  # too short to search

    def test_connects_own_places_come_first_even_offline(self):
        from sharever_connect.views.common import SETTINGS
        from sharever_connect.views.help import in_app

        self.assertEqual(in_app("check for updates")[0][2], SETTINGS)
        self.assertEqual(in_app("xyzzy"), [])
        window = self.make()
        page = self.page
        page.search.setText("update")
        page.run_search()
        self.assertEqual(self.backend.searches, [], "Connect knows it itself")
        self.assertTrue(self.visible(page.results_card))
        answer = page.result_rows[0]
        self.assertEqual(answer.article.slug, "update-connect")
        answer.there.click()
        self.assertEqual(window.stack.currentIndex(), SETTINGS)
        window.open_search()                                      # Ctrl+K: type into the top bar's search
        window.search_panel.field.setText("update")
        self.assertTrue(window.search_panel.isVisible())
        self.assertIn("Check for updates", [r.title_text for r in window.search_panel.results])
        help_row = next(r for r in window.search_panel.results if r.kind == "Help")
        self.assertEqual(help_row.kind, "Help")
        window.search_panel.choose(help_row)
        self.app.processEvents()
        self.assertEqual(window.stack.currentIndex(), HELP)

    def test_results_render_as_cards_and_fall_back_to_the_help_site(self):
        self.make()
        page = self.page
        page.search.setText("zzzqqq")
        page.run_search()
        self.backend._searched("zzzqqq", 200, {"results": [
            {"id": "a", "title": "Friends can’t join", "snippet": "Check the firewall.",
             "url": "https://sharever.app/help/join"},
            {"id": "b", "title": "Saves", "snippet": "", "url": "https://sharever.app/help/saves"}]})
        self.assertTrue(self.visible(page.results_card))
        self.assertEqual([row.title.text() for row in page.result_rows], ["Friends can’t join", "Saves"])
        self.assertFalse(hasattr(page, "browse"), "no Browse help on Sharever (build12)")
        with patch("sharever_connect.views.help.QDesktopServices.openUrl") as opened:
            page.result_rows[0].open.click()
        self.assertEqual(opened.call_args[0][0].toString(), "https://sharever.app/help/join")
        self.backend._searched("zzzqqq", 200, {"results": []})
        self.assertTrue(self.visible(page.empty))
        self.backend._searched("zzzqqq", 404, None)
        # the owner (20 Dec): the search seemed dead. With nothing found anywhere it says so, and offers to ask.
        self.assertTrue(self.visible(page.results_card))
        self.assertTrue(self.visible(page.empty))
        self.assertFalse([b for b in page.findChildren(QPushButton) if "sharever.app" in b.text()])

    def test_ask_flow_answer_card_and_follow_up(self):
        # One field (the owner, 21 Dec): Enter asks; the follow-up box only once there's an answer.
        self.make()
        page = self.page
        self.assertFalse(self.visible(page.ask_open), "nothing to follow up on yet")
        self.assertEqual(page.ask_top.text(), "Ask")
        self.assertFalse(self.visible(page.ask_box), "no second field before an answer")
        self.assertFalse(self.visible(page.include))
        page.search.setText("Friends can’t join my world")
        self.assertTrue(self.visible(page.include), "the info box comes with a question")
        self.assertFalse(page.include.isChecked())
        self.assertEqual(page.include.text(),
                         "Let it check this PC (no passwords, files, names or addresses)")
        page.search.returnPressed.emit()
        self.assertEqual(self.backend.asks[-1], ("Friends can’t join my world", None, None))  # unticked: no context
        self.assertTrue(self.visible(page.asking), "thinking, under the field")
        self.assertTrue(self.visible(page.asking_cancel))
        self.assertFalse(page.ask_top.isEnabled())
        self.assertFalse(self.visible(page.ask_box))
        self.backend._answered("Friends can’t join my world", 200, answer_doc())
        self.assertFalse(self.visible(page.asking))
        card = page.cards[-1]
        self.assertEqual([line.text() for line in card.blocks], ["Check the firewall first.", "Open Hosting", "Press Set up"])
        self.assertEqual([m.text() for m in card.markers], ["•", "•"])
        self.assertEqual([link.text() for link in card.links], ["Firewall help"])   # no Discord links (21 Dec)
        self.assertEqual(card.source.text(), "AI answer · can be wrong")
        for _ in range(3):
            self.app.processEvents()
        self.assertLess(card.chip.mapTo(card, card.chip.rect().topLeft()).y(),
                        card.question.mapTo(card, card.question.rect().topLeft()).y(), "the chip says it first")
        self.assertEqual(page.quota.text(), "7 questions left today")
        self.assertFalse(self.visible(page.budget))
        self.assertTrue(self.visible(page.ask_box))
        self.assertEqual(page.ask_title.text(), "Ask a follow-up")
        self.assertEqual(page.question.toPlainText(), "")
        page.question.setPlainText("x" * 1001)
        self.assertEqual(page.counter.text(), "1001 / 1000")
        self.assertFalse(page.send.isEnabled())
        card.up.click()
        self.assertEqual(self.backend.feedbacks, [(CONVERSATION, True)])
        self.assertEqual(card.helpful.text(), "Thanks, noted.")
        card.down.click()
        self.assertEqual(len(self.backend.feedbacks), 1)
        page.include.setChecked(True)
        self.ask("Still broken")
        question, context, conversation = self.backend.asks[-1]
        self.assertEqual((question, conversation), ("Still broken", CONVERSATION))
        self.assertEqual(context["page"], "help")
        self.assertEqual(context["hostingState"], "stopped")
        self.assertNotIn("username", json.dumps(context))
        self.backend._answered("Still broken", 200, answer_doc(source="faq",
                                                                quota={"dailyLeft": 0, "monthlyLeftPercent": 5}))
        self.assertEqual(len(page.cards), 2)  # the earlier Q&A stays
        self.assertEqual(page.cards[-1].source.text(), "Ready answer · no AI")
        self.assertTrue(self.visible(page.budget))
        self.assertEqual(page.budget.text(), "Sharever Help’s free monthly budget is running low. Answers may stop until next month.")
        page.restart.click()
        self.settle()
        self.assertFalse(self.visible(page.ask_box), "Start over: back to the one field")
        self.assertIs(page.window().focusWidget(), page.search)
        self.ask("New thing")
        self.assertIsNone(self.backend.asks[-1][2])

    def test_an_answer_shows_real_lists_and_ai_only_on_ai_answers(self):
        self.make()
        page = self.page
        self.ask("How do I invite?")
        self.backend._answered("How do I invite?", 200, answer_doc(
            source="faq", answer="1. Friends can join. 2. Crew members host. 3. Create a world.\n\n- One\n- Two"))
        card = page.cards[-1]
        self.assertEqual([m.text() for m in card.markers], ["1.", "2.", "3.", "•", "•"])
        self.assertEqual([b.text() for b in card.blocks],
                         ["Friends can join.", "Crew members host.", "Create a world.", "One", "Two"])
        for _ in range(3):
            self.app.processEvents()
        for marker, words in zip(card.markers, card.blocks):
            self.assertLess(marker.mapTo(card, marker.rect().topLeft()).x(),
                            words.mapTo(card, words.rect().topLeft()).x(), "the number in its own column")
        from PySide6.QtWidgets import QLabel
        texts = " ".join(w.text() for w in page.findChildren(QLabel) if w.isVisibleTo(page))
        self.assertNotIn("AI", texts.replace("no AI", ""), "a ready answer never says AI can be wrong")

    def answered_and_closed(self):
        """An answer on the page and the follow-up box shut again, so opening it can be watched."""
        self.ask()
        self.backend._answered("Friends can’t join my world", 200, answer_doc())
        self.settle()
        self.page.close_ask()
        self.settle()

    def test_ask_a_follow_up_is_offered_once_its_box_was_closed(self):
        self.make()
        self.answered_and_closed()
        self.assertTrue(self.visible(self.page.ask_open))
        self.assertEqual(self.page.ask_open.text(), "Ask a follow-up")
        self.page.ask_open.click()
        self.settle()
        self.assertTrue(self.visible(self.page.ask_box))
        self.assertFalse(self.visible(self.page.ask_open))

    def settle(self):
        from sharever_connect.components import Reveal
        self.app.processEvents()
        Reveal.of(self.page.ask_box).finish()  # the form's open animation, then the layout pass after it
        for _ in range(3):
            self.app.processEvents()

    def test_opening_the_ask_form_scrolls_it_into_view_and_focuses_the_question(self):
        # Regression (0.3.0 live test): the form opened below the fold and looked like nothing happened.
        window = self.make()
        page = self.page
        self.answered_and_closed()
        from PySide6.QtWidgets import QScrollArea
        with patch.object(QScrollArea, "ensureWidgetVisible") as shown:
            page.open_ask()
            self.assertFalse(shown.called)  # waits for the layout to settle
            self.settle()
        shown.assert_called_once_with(page.ask_box, 0, 24)
        self.assertIs(window.focusWidget(), page.question)

    def test_ask_form_scrolls_into_view_once_it_has_finished_opening(self):
        # The open animation is driven by hand (paused, then stepped), never by the wall clock: under a
        # loaded full-suite run a timed wait could overshoot the 220 ms animation and see it finished.
        from PySide6.QtCore import QAbstractAnimation
        from PySide6.QtWidgets import QScrollArea
        from sharever_connect.components import OPEN_MS, UNLIMITED
        window = self.make()
        page = self.page
        self.answered_and_closed()
        self.app.processEvents()
        with patch("sharever_connect.components.reduces_motion", return_value=False), \
                patch.object(QScrollArea, "ensureWidgetVisible") as shown:
            page.open_ask()
            reveal = page.ask_box._reveal
            self.assertTrue(reveal.running)
            animation = reveal.animation
            animation.pause()
            self.assertEqual(animation.duration(), OPEN_MS)
            animation.setCurrentTime(OPEN_MS // 2)
            for _ in range(3):
                self.app.processEvents()
            self.assertFalse(shown.called)  # measuring a half-open form would stop short
            self.assertLess(page.ask_box.maximumHeight(), UNLIMITED)
            animation.setCurrentTime(OPEN_MS)  # the end: it stops and says it has finished
            self.assertEqual(animation.state(), QAbstractAnimation.State.Stopped)
            self.assertFalse(shown.called)  # the scroll still waits for one more layout pass
            for _ in range(3):
                self.app.processEvents()
        shown.assert_called_once_with(page.ask_box, 0, 24)
        self.assertEqual(page.ask_box.maximumHeight(), UNLIMITED)
        self.assertIs(window.focusWidget(), page.question)

    def test_ask_form_scroll_is_animated_unless_motion_is_reduced(self):
        from sharever_connect.frame_clock import ClockAnimation

        class Held(ClockAnimation):
            """The page's scroll glide, held at its start so a slow event loop can't run it out under us."""

            def start(self):
                super().start()
                self.pause()

        for reduced in (False, True):
            with self.subTest(reduced=reduced):
                window = self.make()
                page = self.page
                self.answered_and_closed()
                for _ in range(90):  # push the form well below the fold (build13: it sits near the top now)
                    page.conversation.addWidget(help_module().label("Filler line", "body"))
                self.settle()
                bar = help_module().scroll_area_of(page).verticalScrollBar()
                self.assertEqual(bar.value(), 0)
                with patch("sharever_connect.views.help.reduces_motion", return_value=reduced), \
                        patch("sharever_connect.views.help.ClockAnimation", Held):
                    page.open_ask()
                    self.settle()
                animation = getattr(page, "scroll_animation", None)
                if reduced:
                    self.assertIsNone(animation)  # an instant jump
                    self.assertGreater(bar.value(), 0)
                else:
                    self.assertIsInstance(animation, Held)
                    self.assertEqual(animation.duration(), 150)
                    self.assertEqual(bar.value(), animation.startValue())
                    end = animation.endValue()
                    self.assertGreater(end, 0)
                    animation.setCurrentTime(animation.duration())  # glide to the end
                    self.assertEqual(bar.value(), end)
                    self.assertIsNone(getattr(page, "scroll_animation", None))

    def test_new_answers_and_notices_scroll_into_view(self):
        self.make()
        page = self.page
        from PySide6.QtWidgets import QScrollArea
        self.ask()
        self.settle()  # the form's own reveal
        with patch.object(QScrollArea, "ensureWidgetVisible") as shown:
            self.backend._answered("Friends can’t join my world", 200, answer_doc())
            self.settle()
        self.assertIn(unittest.mock.call(page.cards[-1], 0, 24), shown.call_args_list)  # the form may scroll too
        self.ask("Still broken")
        with patch.object(QScrollArea, "ensureWidgetVisible") as shown:
            self.backend._answered("Still broken", 429, {"error": "daily_limit", "resetsAt": "2000-01-01T00:00:00Z"})
            self.settle()
        # The reopened form may scroll itself in the same moment on a busy machine, before or after it.
        self.assertIn(unittest.mock.call(page.cards[-1], 0, 24), shown.call_args_list)

    def test_world_details_are_read_and_sent_only_when_ticked(self):
        self.make()
        hosting = self.screens.hosting
        hosting.world_details = MagicMock(return_value={
            "modIds": ["731604991", "not-a-mod"], "settings": {"XPMultiplier": 2, "ServerPassword": "x"}})
        self.ask("Unticked")
        self.assertIsNone(self.backend.asks[-1][1])
        hosting.world_details.assert_not_called()  # nothing is read for an unticked question
        self.backend._answered("Unticked", 200, answer_doc())
        self.page.include.setChecked(True)
        self.ask("Ticked")
        hosting.world_details.assert_called_once_with()
        world = self.backend.asks[-1][1]["world"]
        self.assertEqual(world, {"modIds": ["731604991"], "settings": {"XPMultiplier": 2}})
        hosting.world_details.side_effect = OSError("gone")
        self.backend._answered("Ticked", 200, answer_doc())
        self.ask("Broken files")
        self.assertNotIn("world", self.backend.asks[-1][1])  # still asks, without world info

    def test_cancel_while_thinking(self):
        self.make()
        self.ask()
        self.page.asking_cancel.click()
        self.assertEqual(self.backend.cancels, 1)
        self.assertFalse(self.visible(self.page.asking))
        self.assertTrue(self.page.ask_top.isEnabled())

    def test_limit_cards(self):
        self.make()
        page = self.page
        self.ask()
        self.backend._answered("Q", 429, {"error": "daily_limit", "resetsAt": "2000-01-01T00:00:00Z"})
        self.assertIn("You’ve used today’s questions", page.cards[-1].text.text())
        self.assertIn("The articles still work.", page.cards[-1].text.text())
        self.ask()
        self.backend._answered("Q", 503, {"error": "monthly_limit"})
        self.assertEqual(page.cards[-1].text.text(),
                         "Sharever Help is used up for this month. The articles still work, or ask on Discord: uborka.a.")
        self.assertTrue(page.cards[-1].relink.isHidden())

    def test_unauthorized_offers_to_link_again(self):
        window = self.make()
        self.ask()
        self.backend._answered("Q", 401, {"error": "unauthorized"})
        notice = self.page.cards[-1]
        self.assertFalse(notice.relink.isHidden())
        with patch.object(window, "open_guide") as guide:
            notice.relink.click()
        guide.assert_called_once_with(0)

    def test_not_found_ships_dark(self):
        self.make()
        page = self.page
        self.ask()
        self.backend._answered("Q", 404, None)
        self.assertTrue(self.visible(page.coming_soon))
        self.assertEqual(page.coming_soon.text(), "Sharever Help is coming soon.")
        self.assertFalse(self.visible(page.ask_box))
        self.assertFalse(self.visible(page.ask_open))
        self.assertTrue(self.visible(page.search))  # the help pages stay

    def test_offline(self):
        self.make()
        self.ask()
        self.backend._answered("Q", 0, None)
        self.assertEqual(self.page.cards[-1].text.text(),
                         "Can’t reach Sharever right now. Check your internet and try again.")

    def test_unlinked_pc_cannot_ask(self):
        window = self.make(state=ConnectionState.NOT_CONNECTED)
        page = self.page
        page.search.setText("friends")
        self.assertFalse(self.visible(page.ask_top))
        self.assertTrue(self.visible(page.unlinked))
        with patch.object(window, "open_guide") as guide:
            page.link.click()
        guide.assert_called_once_with(0)
        page.ask()
        self.assertEqual(self.backend.asks, [])

    def test_get_help_from_the_hosting_problem_banner(self):
        from tests.test_ui import LIVE
        window = self.make(LIVE)
        attention = Evidence(phase=Phase.ATTENTION, process_running=True, world="island", map="TheIsland",
                             message="The server stopped answering.")
        self.screens.observe(attention)
        hosting = window.views[HOSTING]
        self.assertTrue(hosting.get_help.isVisibleTo(hosting))
        hosting.get_help.click()
        self.app.processEvents()
        self.assertEqual(window.stack.currentIndex(), HELP)
        self.assertEqual(self.page.search.text(), "The server stopped answering.")
        self.page.include.setChecked(True)
        self.page.ask_top.click()
        context = self.backend.asks[-1][1]
        self.assertEqual((context["problemCode"], context["page"], context["hostingState"]),
                         ("hosting_needs_attention", "hosting", "needs_attention"))
        self.assertEqual(context["world"]["map"], "TheIsland")

    def test_get_help_from_diagnostics(self):
        window = self.make(state=ConnectionState.LOST)
        device = window.ctx.device
        device.lost_at = device.clock() - 3600   # past the grace period for a short drop
        diagnostics = window.views[DIAGNOSTICS]
        diagnostics.refresh()
        words, code = diagnostics.problem()
        self.assertTrue(words.startswith("Sharever connection"))
        diagnostics.get_help.click()
        self.app.processEvents()
        self.assertEqual(window.stack.currentIndex(), HELP)
        self.assertEqual(self.page.search.text(), words)
        self.assertEqual(self.page.problem_code, code)
        self.assertEqual(self.page.origin, "diagnostics")


if __name__ == "__main__":
    unittest.main()
