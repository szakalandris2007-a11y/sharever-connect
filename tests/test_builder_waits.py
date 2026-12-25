"""The Builder never tells the player to slow down for what Connect did itself (24 Dec, the owner met it): source
lookups refused with 429 rate_limited wait together and go on, a refused message is sent once more by itself with a
countdown and Cancel, and nothing is ever sent twice. Also the server's new optional keys: "unavailable" on a
list's mod, "source": "comment" on what a player said, and a source with an empty quote. The fake server and a fake
clock: nothing real is called, nothing really waits."""

import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QDialog, QLabel, QVBoxLayout, QWidget

from sharever_connect import mods_ai, mods_api, mods_follow
from sharever_connect.mods_api import ModEntry, ModsError
from sharever_connect.views import builder_waits, mods_board, mods_builder, mods_doctor, mods_list
from tests import test_mods_page
from tests.fake_mods_server import LIMITS
from tests.test_builder_research import (ALL, ETERNAL, PRIMAL, S_PLUS, SPYGLASS, STORAGE, SUPER, ResearchCase,
                                         ResearchServer)

FAST = object()   # a refusal without retryAfterSec
ODD = (FAST, None, "60", "soon", -5, 0, 40.5, True, [], {}, 10 ** 12)


class CalmServer(ResearchServer):
    """``slow``/``slow_build``: how many of the next lookups/messages get a 429 rate_limited; ``after``: what it
    says in retryAfterSec."""
    slow = slow_build = 0
    after = 60

    def too_fast(self):
        return self.err(429, "rate_limited", **({} if self.after is FAST else {"retryAfterSec": self.after}))

    def do_mods_research(self, body):
        if self.slow:
            self.slow -= 1
            return self.too_fast()
        return super().do_mods_research(body)

    def do_mods_build(self, body):
        if self.slow_build:
            self.slow_build -= 1
            return self.too_fast()
        return super().do_mods_build(body)


class CalmCase(ResearchCase):
    def setUp(self):
        super().setUp()
        self.server = CalmServer()
        self.api = mods_api.ModsApi(self.server.post)
        self.who = "me"

    def panel(self, research=True):
        panel = super().panel(research)
        panel.account_fn = lambda: self.who
        return panel

    def pass_(self, panel, seconds):
        """The clock goes on, a tick of every running countdown each second."""
        for _ in range(seconds):
            self.time[0] += 1
            for countdown in (panel.lookups.hold, panel.resend.countdown):
                if countdown.timer.isActive():
                    countdown.check()

    def said(self, panel):
        return [bubble.words.text() for bubble in panel.findChildren(mods_builder.Bubble, "bubbleMine")
                if not bubble.isHidden()]

    def nothing_waits(self, panel):
        self.assertFalse(panel.lookups.hold.timer.isActive())
        self.assertFalse(panel.resend.countdown.timer.isActive())

    def messages(self):
        return [body["message"] for body in self.builds()]


class LookupTests(CalmCase):
    def test_a_refused_lookup_waits_and_the_queue_goes_on_by_itself(self):
        panel = self.started()
        self.server.slow = 2
        self.later.answer()
        self.later.answer()
        self.assertEqual(self.later.jobs, [], "one wait for all: nothing else is asked meanwhile")
        self.assertEqual(panel.lookups.hold.left, 60)
        self.assertEqual(panel.lookups.refusals, 1, "two refused together are one refusal")
        for mod_id in (PRIMAL, ETERNAL):
            row = self.row(panel, mod_id)
            self.assertEqual(row.status.text(), "Waiting its turn…")
            self.assertTrue(row.retry.isHidden(), "no failed mark")
        self.assertFalse(self.row(panel, S_PLUS).look_up.isHidden(), "not its turn yet: as before")
        self.assertEqual(panel.research_line.text(), "Researched 0 of 6. The rest follows by itself.")
        self.assertEqual(self.toasts, [])
        self.assertFalse(panel.busy)
        panel.input.setText("Fewer mods")
        self.assertTrue(panel.send_button.isEnabled(), "the chat stays usable")
        self.pass_(panel, 59)
        self.assertEqual(self.later.jobs, [])
        self.pass_(panel, 1)
        self.assertEqual(self.later.waiting(), [PRIMAL, ETERNAL])
        self.later.answer_all()
        self.assertEqual(set(panel.research_results), set(ALL))
        self.assertEqual(self.later.most, 2)
        self.assertEqual(panel.research_line.text(), "Sources found for 6 of 6 mods")
        self.assertEqual(panel.lookups.refusals, 0)
        self.nothing_waits(panel)

    def test_a_lookup_that_answers_during_the_wait_starts_nothing(self):
        panel = self.started()
        self.server.slow = 1
        self.later.answer()
        self.later.answer()
        self.assertEqual(set(panel.research_results), {ETERNAL})
        self.assertEqual(self.later.jobs, [])
        self.assertEqual(panel.research_line.text(), "Researched 1 of 6. The rest follows by itself.")
        self.pass_(panel, 60)
        self.assertEqual(self.later.waiting(), [PRIMAL, S_PLUS])

    def test_a_missing_or_odd_time_waits_a_minute_and_a_long_one_ten(self):
        for after, seconds in [(odd, 60) for odd in ODD] + [(1, 5), (5, 5), (61, 61), (86400, 600)]:
            with self.subTest(after=after):
                self.server.conversations.clear()
                self.server.after = after
                panel = self.started()
                self.server.slow = 1
                self.later.answer(f"research {PRIMAL}")
                self.assertEqual(panel.lookups.hold.left, seconds)
                panel.close_research()
                self.later.jobs.clear()

    def test_a_longer_wait_wins_and_a_shorter_one_never_cuts_it(self):
        panel = self.started()
        self.server.slow, self.server.after = 1, 100
        self.later.answer()
        self.server.slow, self.server.after = 1, 20
        self.later.answer()
        self.assertEqual(panel.lookups.hold.left, 100)

    def test_a_clock_set_back_never_makes_the_wait_longer(self):
        panel = self.started()
        self.server.slow = 2
        self.later.answer()
        self.later.answer()
        self.time[0] -= 7200
        self.pass_(panel, 61)
        self.assertEqual(self.later.waiting(), [PRIMAL, ETERNAL])

    def test_after_many_refusals_in_a_row_it_stops_quietly(self):
        self.server.not_researched = [SPYGLASS, STORAGE]
        self.server.slow = 1000
        panel = self.started()
        for turn in range(30):
            while self.later.jobs:
                self.later.answer()
            if not panel.lookups.hold.active:
                break
            self.pass_(panel, 60)
        self.assertEqual(turn + 1, builder_waits.REFUSALS_MOST)
        self.assertEqual(self.later.jobs, [])
        self.assertEqual(panel.research_queue, [])
        self.nothing_waits(panel)
        self.assertEqual(self.toasts, [])
        for mod_id in (SPYGLASS, STORAGE):
            row = self.row(panel, mod_id)
            self.assertTrue(row.status_row.isHidden())
            self.assertTrue(row.retry.isHidden())
            self.assertFalse(row.look_up.isHidden(), "Look up sources is back")
        self.assertEqual(panel.research_line.text(), "Sources found for 0 of 2 mods · 2 not researched")
        self.server.slow = 0
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.row(panel, SPYGLASS).look_up.click()
        self.later.answer_all()
        self.assertEqual(set(panel.research_results), {SPYGLASS})

    def test_one_mod_alone_gives_up_too(self):
        self.server.not_researched = [SPYGLASS]
        self.server.slow = 1000
        panel = self.started()
        for _ in range(30):
            while self.later.jobs:
                self.later.answer()
            self.pass_(panel, 60)
        self.assertEqual(len(self.lookups()), builder_waits.REFUSALS_MOST)
        self.nothing_waits(panel)

    def test_a_new_message_start_over_and_closing_leave_no_timer_and_no_late_answer(self):
        def message(panel):
            self.server.not_researched = []
            self.assertTrue(panel.send("Fewer mods"))
        for name, leave in (("message", message), ("start over", lambda panel: panel.start_over()),
                            ("close", lambda panel: panel.close_research())):
            with self.subTest(name):
                self.server.conversations.clear()
                self.server.not_researched = list(ALL)
                self.later.jobs.clear()
                panel = self.started()
                self.server.slow = 1
                self.later.answer()
                self.assertTrue(panel.lookups.hold.timer.isActive())
                asked = len(self.lookups())
                leave(panel)
                self.nothing_waits(panel)
                self.assertEqual(panel.lookups.put_off, set())
                self.server.slow = 1
                self.later.answer_all()   # the other one is refused late
                self.server.slow = 0
                self.nothing_waits(panel)
                self.pass_(panel, 700)
                self.assertEqual(len(self.lookups()), asked + 1)
                self.assertEqual(panel.research_results, {})
                for row in panel.row_widgets:
                    if isinstance(row, mods_builder.PickRow):
                        self.assertTrue(row.status_row.isHidden())

    def test_signing_out_stops_the_wait(self):
        panel = self.started()
        self.server.slow = 2
        self.later.answer()
        self.later.answer()
        self.who = None
        self.pass_(panel, 1)
        self.nothing_waits(panel)
        self.assertEqual(panel.research_queue, [])
        self.pass_(panel, 700)
        self.assertEqual(self.later.jobs, [])

    @mock.patch.dict(LIMITS, research=60)
    def test_never_more_than_three_under_way_with_a_cancelled_queues_late_ones(self):
        panel = self.started()
        panel.send("Fewer mods")
        panel.send("Easier")
        self.assertEqual(len(self.later.waiting()), 3)
        self.assertEqual(self.later.waiting()[:2], [PRIMAL, ETERNAL], "still on their way from before")
        self.assertEqual(len(set(self.later.waiting())), 3, "no mod is asked about twice at once")
        self.later.answer_all()
        self.assertEqual(self.later.most, 3)
        self.assertEqual(set(panel.research_results), set(ALL))

    def test_the_players_own_lookup_waits_with_the_others_and_goes_first(self):
        panel = self.started()
        self.server.slow = 2
        self.later.answer()
        self.later.answer()
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.row(panel, STORAGE).look_up.click()
        self.assertEqual(self.later.jobs, [], "one wait for all")
        self.assertEqual(self.row(panel, STORAGE).status.text(), "Waiting its turn…")
        self.pass_(panel, 60)
        self.assertEqual(self.later.waiting(), [STORAGE, PRIMAL])
        self.later.answer_all()
        self.assertEqual(set(panel.research_results), set(ALL))

    def test_the_players_own_lookup_refused_without_a_queue_goes_on_by_itself(self):
        self.server.not_researched = []
        panel = self.started()
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.row(panel, STORAGE).look_up.click()
        self.server.slow = 1
        self.later.answer()
        self.assertEqual(self.toasts, [])
        self.pass_(panel, 60)
        self.later.answer_all()
        self.assertEqual(set(panel.research_results), {STORAGE})

    def test_a_day_with_none_left_still_says_so(self):
        panel = self.started()
        self.server.slow = 1
        self.later.answer()
        self.server.used["research"] = LIMITS["research"]
        self.later.answer()
        self.assertEqual(panel.research_line.text(), "No lookups left today · 6 not researched")
        self.nothing_waits(panel)
        self.assertTrue(self.row(panel, PRIMAL).status_row.isHidden())

    def test_a_day_with_none_left_wins_over_a_refusal_that_comes_after(self):
        panel = self.started()
        self.server.used["research"] = LIMITS["research"]
        self.later.answer()
        self.server.slow = 1
        self.later.answer()
        self.assertEqual(panel.research_line.text(), "No lookups left today · 6 not researched")
        self.nothing_waits(panel)

    def test_opened_rows_come_first_then_the_ones_on_screen(self):
        rows = {mod_id: mock.Mock(expanded=mod_id == STORAGE) for mod_id in ALL}
        for mod_id, row in rows.items():
            row.isVisible.return_value = True
            row.visibleRegion.return_value.isEmpty.return_value = mod_id != SUPER
        lookups = builder_waits.Lookups(None, lambda: 0, None, None)
        queue, order = list(ALL), []
        while queue:
            order.append(lookups.next_of(queue, ALL, rows.get))
            queue.remove(order[-1])
        self.assertEqual(order, [STORAGE, SUPER, PRIMAL, ETERNAL, S_PLUS, SPYGLASS])
        lookups.started(PRIMAL)
        self.assertIsNone(lookups.next_of([PRIMAL], ALL, rows.get), "still under way from before")
        self.assertIsNone(lookups.next_of([], ALL, rows.get))
        self.assertEqual(lookups.next_of([S_PLUS, "99999"], ALL, lambda _id: None), S_PLUS)


class MessageTests(CalmCase):
    def setUp(self):
        super().setUp()
        self.server.not_researched = []

    def refused(self, text="Fewer mods", after=40):
        panel = self.started()
        self.server.slow_build, self.server.after = 1, after
        panel.input.setText(text)
        panel.send_typed()
        return panel

    def test_it_counts_down_and_is_sent_once_by_itself(self):
        panel = self.refused()
        self.assertFalse(panel.resend.isHidden())
        self.assertEqual(panel.resend.line.text(), "Sending again in 40 seconds")
        self.assertFalse(panel.resend.cancel_button.isHidden())
        self.assertEqual(panel.resend.cancel_button.focusPolicy(), mods_builder.Qt.FocusPolicy.NoFocus)
        self.assertEqual(self.said(panel)[-1], "Fewer mods", "the typed text is kept")
        self.assertFalse(panel.busy)
        self.assertTrue(panel.failed_row.isHidden())
        self.assertFalse(any("slow down" in line.text() for line in panel.findChildren(QLabel)))
        self.pass_(panel, 1)
        self.assertEqual(panel.resend.line.text(), "Sending again in 39 seconds")
        self.pass_(panel, 38)
        self.assertEqual(panel.resend.line.text(), "Sending again in 1 second")
        self.assertEqual(self.messages().count("Fewer mods"), 1)
        self.pass_(panel, 1)
        self.assertEqual(self.messages().count("Fewer mods"), 2)
        self.assertTrue(panel.resend.isHidden())
        self.assertEqual(self.said(panel).count("Fewer mods"), 1, "once in the chat")
        self.assertEqual(panel.messages, 2)
        self.pass_(panel, 700)
        self.assertEqual(self.messages().count("Fewer mods"), 2)
        self.nothing_waits(panel)

    def test_the_first_message_waits_too(self):
        self.server.slow_build = 1
        panel = self.started()
        self.assertEqual(panel.resend.line.text(), "Sending again in 60 seconds")
        self.pass_(panel, 60)
        self.assertIsNotNone(panel.pack)

    def test_refused_again_it_is_back_in_the_box_with_the_time(self):
        panel = self.refused()
        self.server.slow_build = 1
        self.pass_(panel, 40)
        self.assertEqual(panel.input.text(), "Fewer mods")
        self.assertNotIn("Fewer mods", self.said(panel))
        due = builder_waits.time.strftime("%H:%M", builder_waits.time.localtime(-(-(self.time[0] + 40) // 60) * 60))
        self.assertEqual(panel.resend.line.text(), f"Your message is back in the box. Send it again after {due}.")
        self.assertTrue(panel.resend.cancel_button.isHidden())
        self.assertFalse(panel.resend.isHidden())
        self.nothing_waits(panel)
        self.pass_(panel, 700)
        self.assertEqual(self.messages().count("Fewer mods"), 2)
        panel.send_typed()
        self.assertTrue(panel.resend.isHidden())
        self.assertEqual(self.said(panel)[-1], "Fewer mods")
        self.assertEqual(panel.input.text(), "")

    def test_refused_again_with_no_room_in_the_box_loses_neither_text(self):
        panel = self.refused("x" * 900)
        self.server.slow_build = 1
        panel.input.setText("y" * 200)
        self.pass_(panel, 40)
        self.assertEqual(panel.input.text(), "y" * 200)
        self.assertEqual(self.said(panel)[-1], "x" * 900)
        self.assertIn("Your message wasn’t sent. Send it again after", panel.resend.line.text())

    def test_cancel_puts_it_back_and_sends_nothing(self):
        panel = self.refused()
        panel.resend.cancel_button.click()
        self.assertEqual(panel.input.text(), "Fewer mods")
        self.assertNotIn("Fewer mods", self.said(panel))
        self.assertTrue(panel.resend.isHidden())
        self.nothing_waits(panel)
        self.pass_(panel, 700)
        self.assertEqual(self.messages().count("Fewer mods"), 1)

    def test_cancel_keeps_what_was_typed_meanwhile(self):
        panel = self.refused()
        panel.input.setText("and easier")
        panel.resend.cancel_button.click()
        self.assertEqual(panel.input.text(), "Fewer mods and easier")
        panel = self.refused("x" * 900)
        panel.input.setText("y" * 200)
        panel.resend.cancel_button.click()
        self.assertEqual(panel.input.text(), "y" * 200)
        self.assertEqual(self.said(panel)[-1], "x" * 900, "no room for both: nothing is lost")

    def test_sent_by_hand_during_the_wait_nothing_goes_twice(self):
        panel = self.refused()
        panel.input.setText("Fewer mods")
        panel.send_typed()
        self.assertEqual(self.said(panel).count("Fewer mods"), 1)
        self.assertEqual(panel.input.text(), "")
        self.pass_(panel, 700)
        self.assertEqual(self.messages().count("Fewer mods"), 2, "the refused one and his own")
        self.nothing_waits(panel)

    def test_another_message_by_hand_goes_and_the_waiting_one_is_in_the_box(self):
        panel = self.refused()
        panel.input.setText("Easier")
        panel.send_typed()
        self.assertEqual(self.messages()[-1], "Easier")
        self.assertEqual(self.said(panel)[-1], "Easier")
        self.assertNotIn("Fewer mods", self.said(panel))
        self.assertEqual(panel.input.text(), "Fewer mods")
        self.pass_(panel, 700)
        self.assertEqual(self.messages().count("Fewer mods"), 1)

    def test_start_over_closing_and_signing_out_send_nothing(self):
        def signed_out(panel):
            self.who = "someone else"
        for name, leave in (("start over", lambda panel: panel.start_over()),
                            ("close", lambda panel: panel.close_research()), ("sign out", signed_out)):
            with self.subTest(name):
                self.who = "me"
                self.server.conversations.clear()
                panel = self.refused()
                sent = len(self.builds())
                leave(panel)
                self.pass_(panel, 700)
                self.assertEqual(len(self.builds()), sent)
                self.nothing_waits(panel)
                self.assertTrue(panel.resend.isHidden())

    def test_a_refusal_that_comes_after_leaving_starts_no_wait(self):
        panel = self.started()
        self.later.hold_build = True
        self.server.slow_build = 1
        panel.send("Fewer mods")
        self.who = None
        self.later.answer("build")
        self.nothing_waits(panel)
        self.assertEqual(panel.input.text(), "Fewer mods")
        self.who = "me"
        self.server.slow_build = 1
        panel.send("Easier")
        panel.close_research()
        self.later.answer("build")
        self.nothing_waits(panel)

    def test_it_holds_on_while_a_save_or_a_dialog_is_open(self):
        panel = self.refused()
        sent = len(self.builds())
        panel.busy = True
        self.pass_(panel, 45)
        self.assertEqual(len(self.builds()), sent)
        self.assertEqual(panel.resend.line.text(), "Sending again in a moment")
        panel.busy = False
        with mock.patch.object(QApplication, "activeModalWidget", return_value=object()):
            self.pass_(panel, 5)
        self.assertEqual(len(self.builds()), sent)
        self.pass_(panel, 3)
        self.assertEqual(len(self.builds()), sent + 1)
        self.nothing_waits(panel)

    def test_odd_and_long_times(self):
        for after, words in [(odd, "Sending again in 60 seconds") for odd in ODD] + [
                (1, "Sending again in 5 seconds"), (300, "Sending again in 5 minutes"),
                (600, "Sending again in 10 minutes")]:
            with self.subTest(after=after):
                self.server.conversations.clear()
                self.server.used["build"] = 0
                self.allowance.note("build", 20)
                panel = self.refused(after=after)
                self.assertEqual(panel.resend.line.text(), words)
        for after, words in ((601, "Send it again after "), (86400, "Send it again in about 24 hours.")):
            with self.subTest(after=after):
                self.server.conversations.clear()
                self.server.used["build"] = 0
                panel = self.refused(after=after)
                self.assertIn(words, panel.resend.line.text())
                self.assertEqual(panel.input.text(), "Fewer mods")
                self.nothing_waits(panel)

    def test_the_days_limit_is_said_as_before(self):
        panel = self.started()
        self.server.used["build"] = LIMITS["build"]
        panel.send("Fewer mods")
        self.assertTrue(panel.resend.isHidden())
        self.nothing_waits(panel)
        note = panel.findChildren(mods_builder.Bubble, "bubbleNote")[-1].words.text()
        self.assertEqual(note, "No Builder messages left today · more in about 4 h. The pack so far stays here.")

    def test_none_left_when_its_time_comes_puts_it_back(self):
        panel = self.refused()
        self.allowance.note("build", 0)
        self.pass_(panel, 40)
        self.assertEqual(panel.input.text(), "Fewer mods")
        self.assertEqual(self.messages().count("Fewer mods"), 1)
        self.nothing_waits(panel)


class NewKeys(CalmCase):
    LIST = {"id": "0" * 8 + "-0000-4000-8000-" + "0" * 12, "kind": "mods", "name": "Mine", "revision": 1,
            "gameId": "ark_se", "visibility": "private", "mine": True}

    def test_unavailable_is_read_kept_and_never_sent(self):
        for value, wanted in ((True, True), (False, False), (MISSING := object(), False), (None, False), ("true", False),
                              (1, False), ({}, False)):
            doc = {"id": PRIMAL, "label": "Primal Fear", "enabled": True}
            if value is not MISSING:
                doc["unavailable"] = value
            with self.subTest(value=value):
                entry = ModEntry.read(doc)
                self.assertIs(entry.unavailable, wanted)
                self.assertNotIn("unavailable", entry.to_json())
                self.assertEqual(entry, ModEntry(PRIMAL, "Primal Fear"), "never a change of the list")

    def test_the_kept_copy_of_a_followed_list_keeps_it(self):
        found = mods_api.ModList.read({**self.LIST, "mine": False, "following": True,
                                       "mods": [{"id": PRIMAL, "label": "P", "unavailable": True},
                                                {"id": S_PLUS, "label": "S"}]})
        self.assertIsNotNone(found)
        cache = mods_follow.FollowCache()
        cache.remember(found)
        self.assertEqual([entry.unavailable for entry in cache.whole(found.id).mods], [True, False])

    def test_the_lists_card_says_it_in_words(self):
        for editable in (True, False):
            card = mods_board.MemberCard(PRIMAL, "Primal Fear", {"move": None, "remove": None} if editable else {})
            self.addCleanup(card.deleteLater)
            card.set_on(True)
            card.set_facts("2 GB", newer=True, gone=True)
            self.assertEqual(card.tag, (mods_board.GONE, "warning"), "never both")
            self.assertEqual(card.picture.tag, card.tag)
            card.set_facts("2 GB", newer=True)
            self.assertEqual(card.tag, (mods_board.NEWER, "warning"))
    def claim_line(self, **extra):
        doc = {"scope": "mod", "claims": [{"text": "It crashes on <b>Ragnarok</b>.", **extra}]}
        found = mods_api.ModsApi(lambda path, body, limit: doc).research([PRIMAL])
        line = mods_builder.ClaimLine(found.claims[0])
        self.addCleanup(line.deleteLater)
        return found.claims[0], line

    SOURCE = {"title": "Comments", "url": "https://steamcommunity.com/x", "tier": 5}

    def test_what_a_player_said_is_introduced_as_that(self):
        _claim, line = self.claim_line(source="comment", sources=[{**self.SOURCE, "quote": "it crashes"}])
        self.assertEqual(line.words.text(), "A player says: It crashes on <b>Ragnarok</b>.")
        self.assertEqual(line.words.textFormat(), mods_builder.Qt.TextFormat.PlainText)
        for odd in (None, "", "Comment", 5, ["comment"], {"comment": 1}, "wiki"):
            with self.subTest(odd=odd):
                _claim, line = self.claim_line(source=odd, sources=[{**self.SOURCE, "quote": "it crashes"}])
                self.assertEqual(line.words.text(), "It crashes on <b>Ragnarok</b>.")

    def test_a_doctors_finding_never_comes_from_a_comment(self):
        """sharever.app marks only research claims with "comment"; on a finding it is a source this build doesn't
        know, so the title stays as it came."""
        finding = mods_api.Finding.read({"label": "possible_issue", "origin": "ai", "title": "Crashes a lot",
                                         "detail": "", "modIds": [PRIMAL], "source": "comment", "sources": []})
        self.assertEqual(finding.source, "")
        self.assertEqual(mods_ai.source_words(finding), "")
        card = mods_doctor.FindingCard(finding, {})
        self.addCleanup(card.deleteLater)
        self.assertEqual(card.title.text(), "Crashes a lot")
        self.assertTrue(card.accessibleName().endswith(": Crashes a lot"))

    def test_an_empty_quote_shows_only_the_link(self):
        for quote in ("", "   ", None, 7, "\n\u200b", "\"\"", "“”", "…", object):
            with self.subTest(quote=quote):
                source = dict(self.SOURCE)
                if quote is not object:
                    source["quote"] = quote
                claim, line = self.claim_line(source="comment", sources=[source])
                self.assertFalse(claim.quoted)
                self.assertIsNotNone(line.chip, "without a quote never more than a possible issue")
                sources = mods_doctor.Sources(claim.sources)
                self.addCleanup(sources.deleteLater)
                self.assertEqual((len(sources.links), sources.quotes), (1, []))
                self.assertFalse(any("“" in part.text() for part in sources.findChildren(QLabel)))

    def test_only_a_429_that_is_no_daily_limit_is_too_fast(self):
        self.assertTrue(builder_waits.too_fast(ModsError.from_answer(429, {})))
        self.assertTrue(builder_waits.too_fast(ModsError.from_answer(429, {"error": "odd"})))
        self.assertFalse(builder_waits.too_fast(ModsError.from_answer(429, {"error": "daily_limit"})))
        self.assertFalse(builder_waits.too_fast(ModsError.from_answer(500, None)))
        self.assertFalse(builder_waits.too_fast(None))


class ListScreenTests(test_mods_page.Base):
    def test_the_list_keeps_the_mark_through_a_switch_and_a_save(self):
        made = self.api.save(name="Starter", mods=[test_mods_page.PRIMAL, test_mods_page.S_PLUS])
        self.server.lists[made.id]["mods"][0]["unavailable"] = True
        self.view.show_tab("mine")
        self.cards("mine")[0].more("Open")
        screen = self.view.screen
        primal, other = screen.rows[PRIMAL], screen.rows[S_PLUS]
        self.assertTrue(primal.gone)
        self.assertFalse(other.gone)
        self.assertFalse(screen.dirty(), "the mark is no change of yours")
        primal.switch.setChecked(False)
        self.assertTrue(primal.gone)
        screen.save.click()
        self.assertFalse(screen.dirty())
        self.assertTrue(screen.rows[PRIMAL].gone, "the save's answer didn't say: as it was")
        sent = [body for path, body in self.server.calls if path == "modlists/save"][-1]
        self.assertFalse(any("unavailable" in mod for mod in sent["mods"]))


class OnScreen(CalmCase):
    def test_a_row_scrolled_out_of_sight_is_not_on_screen(self):
        window = mods_builder.QScrollArea()
        self.addCleanup(window.deleteLater)
        inner = QWidget()
        column = QVBoxLayout(inner)
        rows = [QLabel(str(number)) for number in range(3)]
        for row in rows:
            row.setFixedHeight(200)
            column.addWidget(row)
        window.setWidget(inner)
        window.resize(200, 210)
        self.assertFalse(builder_waits.on_screen(rows[0]))
        window.show()
        QApplication.processEvents()
        self.assertEqual([builder_waits.on_screen(row) for row in rows], [True, False, False])
        window.close()


if __name__ == "__main__":
    unittest.main()
