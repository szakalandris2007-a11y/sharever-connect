"""The Builder's own source lookups (research26, website b814270), against the local fake of sharever.app.

mods/build never starts research any more. With research: true it attaches the research it has stored and lists
every other picked id in research.notResearched, now a list of ids. The Builder shows its answer right away and
then asks mods/research for each of those ids itself: one call per id, at most 2 at a time, core first, each
result on its pick's row as it arrives, with a line above the picks saying how far it is. It stops with a plain
line when today's lookups run out or AI is paused, a failed id gets Try again on its row, and a new message, a
cleared conversation or a closed screen cancels the rest: a late answer never lands. An older server
(notResearched: true, or nothing) is shown as before. A slow answer says Still working… after 15 s. Nothing real
is called."""

import unittest
from unittest import mock

from PySide6.QtWidgets import QAbstractButton, QDialog, QLabel

from sharever_connect import mods_api
from sharever_connect.views import mods_builder
from tests.fake_mods_server import LIMITS, FakeModsServer
from tests.test_mods_builder import BuilderFakeServer, BuilderTestCase, pick

PRIMAL, ETERNAL, S_PLUS, SUPER = "839162288", "893735676", "731604991", "1999447172"
SPYGLASS, STORAGE = "1404697612", "1609138312"
CORE, OPTIONAL = (PRIMAL, ETERNAL, S_PLUS, SUPER), (SPYGLASS, STORAGE)
ALL = CORE + OPTIONAL
NAMES = {PRIMAL: "Primal Fear", ETERNAL: "ARK Eternal", S_PLUS: "Structures Plus (S+)", SUPER: "Super Structures",
         SPYGLASS: "Awesome Spyglass!", STORAGE: "Dino Storage v2"}
MISSING = object()


class ResearchServer(BuilderFakeServer):
    """A pack of six picks. ``not_researched`` is what research.notResearched carries: a list of ids (shuffled
    here, so the app's own order shows), True (an older server) or MISSING (no research part at all).
    ``no_sources``: ids mods/research finds nothing about; ``broken``: ids it answers with a 500."""

    def __init__(self):
        super().__init__()
        self.not_researched = [STORAGE, S_PLUS, SPYGLASS, PRIMAL, SUPER, ETERNAL]
        self.no_sources, self.broken = set(), set()

    def do_mods_build(self, body):
        refusal = self.start_build(body)
        if refusal:
            return refusal
        doc = {"reply": "A pack of six.", "questions": [], "warnings": [],
               "pack": {"name": "Six", "core": [pick(mod_id, NAMES[mod_id], "A reason", 1024 ** 2, 0) for mod_id in CORE],
                        "optional": [pick(mod_id, NAMES[mod_id], "A reason", 1024 ** 2, 0) for mod_id in OPTIONAL]},
               "left": LIMITS["build"] - self.used["build"]}
        if self.not_researched is not MISSING:
            doc["research"] = {"done": [], "notResearched": self.not_researched}
        return doc

    def do_mods_research(self, body):
        if set(body.get("modIds") or ()) & self.broken:
            return self.err(500, "server_error")
        reply = super().do_mods_research(body)
        if isinstance(reply, dict) and set(body["modIds"]) & self.no_sources:
            reply.update(noSources=True, claims=[])
        return reply


class Later:
    """read_later for a test: a lookup (and, with ``hold_build``, a Builder message) waits until the test lets it
    answer; anything else answers at once. ``most``: the most lookups ever waiting at the same time."""

    def __init__(self):
        self.jobs, self.most, self.hold_build = [], 0, False

    def __call__(self, owner, key, work, done, failed=None):
        if key.startswith("research ") or (key == "build" and self.hold_build):
            self.jobs.append((key, work, done))
            self.most = max(self.most, len(self.waiting()))
            return True
        done(work())
        return True

    def waiting(self):
        return [key.split(" ", 1)[1] for key, _work, _done in self.jobs if key.startswith("research ")]

    def answer(self, key=None):
        """The oldest waiting call answers (or the one named ``key``)."""
        index = 0 if key is None else [job[0] for job in self.jobs].index(key)
        _key, work, done = self.jobs.pop(index)
        done(work())

    def answer_all(self):
        while self.jobs:
            self.answer()


class ResearchCase(BuilderTestCase):
    def setUp(self):
        super().setUp()
        self.server = ResearchServer()
        self.api = mods_api.ModsApi(self.server.post)
        self.later = Later()
        patcher = mock.patch.object(mods_builder, "read_later", self.later)
        patcher.start()
        self.addCleanup(patcher.stop)
        # the queue never asks: Look up sources on the brief already agreed to one lookup per mod
        asked = mock.patch.object(mods_builder.ResearchDialog, "exec", side_effect=AssertionError("a confirm"))
        asked.start()
        self.addCleanup(asked.stop)
        self.time = [1000.0]

    def panel(self, research=True):
        panel = mods_builder.BuilderPanel(self.api, lambda t, b="": self.toasts.append((t, b)),
                                          allowance=self.allowance, clock=lambda: self.time[0])
        panel.resize(1180, 900)
        self.addCleanup(panel.deleteLater)
        panel.brief.research.setChecked(research)
        return panel

    def started(self, research=True):
        panel = self.panel(research)
        panel.start_button.click()
        return panel

    def lookups(self):
        return [body["modIds"] for path, body in self.server.calls if path == "mods/research"]

    @staticmethod
    def row(panel, mod_id):
        return panel.row_of(mod_id)


class QueueTests(ResearchCase):
    def test_the_answer_shows_first_then_each_pick_is_looked_up_two_at_a_time(self):
        self.server.no_sources = {SUPER}
        panel = self.started()
        self.assertIs(self.builds()[0]["research"], True)
        self.assertIsNotNone(panel.pack, "the answer and the pack are there before any lookup answers")
        self.assertFalse(panel.busy)
        self.assertEqual(self.lookups(), [])
        self.assertEqual(self.later.waiting(), [PRIMAL, ETERNAL], "pack order, core first, two at a time")
        self.assertEqual(panel.research_line.text(), "Researching 2 of 6…")
        self.assertFalse(panel.research_line.isHidden())
        self.assertTrue(panel.pack_note.isHidden(), "one line says it, not two")
        self.assertEqual(self.row(panel, PRIMAL).status.text(), "Looking up sources…")
        self.assertFalse(self.row(panel, PRIMAL).status_row.isHidden())
        self.assertTrue(self.row(panel, PRIMAL).look_up.isHidden())
        self.assertTrue(self.row(panel, S_PLUS).status_row.isHidden(), "not its turn yet")
        self.assertFalse(self.row(panel, S_PLUS).look_up.isHidden())

        self.later.answer()
        self.assertEqual(self.row(panel, PRIMAL).claims.count(), 2, "its result is on its row as it arrives")
        self.assertTrue(self.row(panel, PRIMAL).status_row.isHidden())
        self.assertEqual(self.row(panel, ETERNAL).claims.count(), 0)
        self.assertEqual(self.later.waiting(), [ETERNAL, S_PLUS])
        self.assertEqual(panel.research_line.text(), "Researching 3 of 6…")
        self.later.answer_all()
        self.assertEqual(self.lookups(), [[mod_id] for mod_id in ALL], "one call per id")
        self.assertEqual(self.later.most, 2, "never more than two at a time")
        self.assertEqual(panel.research_line.text(), "Sources found for 5 of 6 mods")
        self.assertEqual(set(panel.research_results), set(ALL))
        for mod_id in ALL:
            self.assertTrue(self.row(panel, mod_id).status_row.isHidden(), mod_id)
            self.assertTrue(self.row(panel, mod_id).look_up.isHidden(), mod_id)
        self.assertEqual(self.allowance.line("research", 0), "No source lookups left today")

    def test_one_mod_is_one_mod(self):
        self.server.not_researched = [SPYGLASS]
        panel = self.started()
        self.assertEqual(panel.research_line.text(), "Researching 1 of 1…")
        self.later.answer_all()
        self.assertEqual(panel.research_line.text(), "Sources found for 1 of 1 mod")

    def test_ids_that_are_no_picks_or_no_ids_are_left_out(self):
        self.server.not_researched = ["12345", SPYGLASS, 7, None, "x", SPYGLASS, {"id": S_PLUS}]
        panel = self.started()
        self.later.answer_all()
        self.assertEqual(self.lookups(), [[SPYGLASS]])
        self.assertEqual(panel.research_line.text(), "Sources found for 1 of 1 mod")

    def test_without_look_up_sources_nothing_is_looked_up_by_itself(self):
        panel = self.started(research=False)
        self.assertIs(self.builds()[0]["research"], False)
        self.assertEqual(self.later.jobs, [])
        self.assertTrue(panel.research_line.isHidden())
        self.assertFalse(panel.pack_note.isHidden(), "as before: Not researched")
        self.assertFalse(self.row(panel, SPYGLASS).look_up.isHidden())

    def test_an_older_servers_true_is_shown_as_before(self):
        self.server.not_researched = True
        panel = self.started()
        self.assertEqual(self.later.jobs, [])
        self.assertTrue(panel.research_line.isHidden())
        self.assertFalse(panel.pack_note.isHidden())
        self.assertEqual(panel.pack_note.text(), "Not researched")
        self.assertFalse(self.row(panel, SPYGLASS).look_up.isHidden(), "each pick's own Look up, as before")

    def test_no_research_part_or_an_odd_one_starts_nothing(self):
        for value in (MISSING, [], None, False, "all", 3, {}, {"ids": [SPYGLASS]}):
            with self.subTest(value=value):
                self.server.not_researched = value
                self.server.conversations.clear()
                panel = self.started()
                self.assertIsNotNone(panel.pack)
                self.assertEqual(self.later.jobs, [])
                self.assertTrue(panel.research_line.isHidden())
                self.assertTrue(panel.pack_note.isHidden())

    def test_a_pick_with_its_research_already_is_not_asked_about_again(self):
        self.server.not_researched = []
        panel = self.started()
        self.assertEqual(self.later.jobs, [])
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.row(panel, SPYGLASS).look_up.click()   # the player's own Look up keeps its confirm
        self.later.answer_all()
        self.assertEqual(self.lookups(), [[SPYGLASS]])
        self.server.not_researched = [SPYGLASS, STORAGE]
        self.assertTrue(panel.send("Easier"))
        self.later.answer_all()
        self.assertEqual(self.lookups(), [[SPYGLASS], [STORAGE]])
        self.assertEqual(panel.research_line.text(), "Sources found for 1 of 1 mod")
        self.assertEqual(self.row(panel, SPYGLASS).claims.count(), 2, "what was found stays on the new rows")

    def test_the_switch_says_what_it_costs(self):
        panel = self.panel()
        words = [label.text() for label in panel.brief.findChildren(QLabel)]
        self.assertIn(mods_builder.RESEARCH_COST, words)
        self.assertIn("each picked mod", mods_builder.RESEARCH_COST)
        self.assertIn("1 source lookup per mod", mods_builder.RESEARCH_COST)


class StopTests(ResearchCase):
    def test_when_todays_lookups_run_out_the_queue_stops_and_says_so(self):
        self.server.used["research"] = LIMITS["research"] - 2
        panel = self.started()
        self.later.answer_all()
        self.assertEqual(self.lookups(), [[PRIMAL], [ETERNAL], [S_PLUS]], "the third was refused; no more were asked")
        self.assertEqual(set(panel.research_results), {PRIMAL, ETERNAL})
        self.assertEqual(panel.research_line.text(), "No lookups left today · 4 not researched")
        self.assertEqual(self.toasts, [], "said once, on the line")
        row = self.row(panel, S_PLUS)
        self.assertTrue(row.status_row.isHidden(), "refused is not failed: no Try again")
        self.assertEqual(self.later.jobs, [])
        self.assertFalse(panel.look_up(row.pick), "none left today: nothing more is asked")
        self.assertFalse(panel.retry_research(row.pick))
        self.assertEqual(len(self.lookups()), 3)

    def test_none_left_before_it_starts_asks_nothing(self):
        panel = self.panel()
        self.allowance.note("research", 0)
        panel.start_button.click()
        self.assertEqual(self.later.jobs, [])
        self.assertEqual(panel.research_line.text(), "No lookups left today · 6 not researched")

    def test_ai_paused_stops_the_queue_with_the_paused_line(self):
        panel = self.started()
        self.server.monthly_cap, self.server.resumes_at = True, "2027-01-01"
        self.later.answer_all()
        self.assertEqual(self.lookups(), [[PRIMAL], [ETERNAL]], "the two on their way were refused; no more asked")
        self.assertEqual(self.server.used["research"], 0)
        self.assertEqual(panel.research_line.text(),
                         "6 not researched. AI is paused until 1 January. Everything else works.")
        self.assertEqual(self.later.jobs, [])
        self.assertTrue(self.allowance.paused)
        self.assertEqual(self.toasts, [])

    def test_a_failed_lookup_says_so_on_its_row_and_try_again_asks_for_it_alone(self):
        self.server.broken = {ETERNAL}
        panel = self.started()
        self.later.answer_all()
        row = self.row(panel, ETERNAL)
        self.assertEqual(row.status.text(), "Couldn’t look it up")
        self.assertFalse(row.status_row.isHidden())
        self.assertFalse(row.retry.isHidden())
        self.assertEqual(row.retry.text(), "Try again")
        self.assertEqual(row.retry.focusPolicy(), mods_builder.Qt.FocusPolicy.NoFocus)
        self.assertTrue(row.look_up.isHidden())
        self.assertEqual(len(panel.research_results), 5, "the others went on")
        self.assertEqual(panel.research_line.text(), "Sources found for 5 of 6 mods")
        self.assertEqual(self.toasts, [])
        for other in ALL:
            if other != ETERNAL:
                self.assertTrue(self.row(panel, other).retry.isHidden(), other)
        self.server.broken = set()
        before = len(self.lookups())
        row.retry.click()
        self.assertEqual(self.later.waiting(), [ETERNAL])
        self.assertEqual(row.status.text(), "Looking up sources…")
        self.assertTrue(row.retry.isHidden())
        self.later.answer_all()
        self.assertEqual(self.lookups()[before:], [[ETERNAL]], "only that id")
        self.assertEqual(row.claims.count(), 2)
        self.assertTrue(row.status_row.isHidden())
        self.assertEqual(panel.research_line.text(), "Sources found for 6 of 6 mods")

    def test_a_crash_in_a_lookup_is_a_failed_row_too(self):
        panel = self.started()
        with mock.patch.object(self.api, "research", side_effect=RuntimeError("odd")):
            self.later.answer()
        self.assertEqual(self.row(panel, PRIMAL).status.text(), "Couldn’t look it up")
        self.assertEqual(self.later.waiting(), [ETERNAL, S_PLUS], "the queue goes on")


class CancelTests(ResearchCase):
    def test_a_new_message_cancels_the_queue_and_a_late_answer_lands_nowhere(self):
        panel = self.started()
        self.assertEqual(self.later.waiting(), [PRIMAL, ETERNAL])
        self.server.not_researched = []
        self.assertTrue(panel.send("Fewer mods"))
        self.assertTrue(panel.research_line.isHidden())
        self.assertEqual(panel.research_queue, [])
        self.later.answer_all()   # the two that were on their way answer now
        self.assertEqual(self.lookups(), [[PRIMAL], [ETERNAL]], "nothing more was started")
        self.assertEqual(panel.research_results, {})
        for mod_id in ALL:
            self.assertEqual(self.row(panel, mod_id).claims.count(), 0, mod_id)
            self.assertTrue(self.row(panel, mod_id).status_row.isHidden(), mod_id)
        self.assertTrue(panel.research_line.isHidden())
        self.assertEqual(self.allowance.line("research", 0), "4 source lookups left today",
                         "what they cost is still counted")

    def test_the_next_answers_queue_is_its_own(self):
        panel = self.started()
        self.server.not_researched = [SPYGLASS]
        self.later.hold_build = True
        self.assertTrue(panel.send("Fewer mods"))
        self.later.answer("build")
        self.assertEqual(self.later.waiting(), [PRIMAL, ETERNAL, SPYGLASS])
        self.assertEqual(panel.research_line.text(), "Researching 1 of 1…")
        self.later.answer_all()
        self.assertEqual(set(panel.research_results), {SPYGLASS})
        self.assertEqual(panel.research_line.text(), "Sources found for 1 of 1 mod")

    def test_start_over_cancels_it_and_nothing_lands_in_the_new_conversation(self):
        panel = self.started()
        panel.start_over()
        self.assertTrue(panel.research_line.isHidden())
        self.server.not_researched = []
        panel.start_button.click()
        self.later.answer_all()
        self.assertEqual(len(self.lookups()), 2)
        self.assertEqual(panel.research_results, {})
        self.assertEqual(panel.research_running, {})
        self.assertTrue(all(self.row(panel, mod_id).claims.count() == 0 for mod_id in ALL))

    def test_the_players_own_lookup_is_dropped_by_a_new_conversation_only(self):
        self.server.not_researched = []
        panel = self.started()
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.row(panel, SPYGLASS).look_up.click()
            self.assertTrue(panel.send("Fewer mods"))
            self.assertEqual(self.row(panel, SPYGLASS).status.text(), "Looking up sources…")
            self.later.answer_all()
            self.assertEqual(set(panel.research_results), {SPYGLASS}, "paid for and still this conversation's")
            self.row(panel, STORAGE).look_up.click()
        panel.start_over()
        panel.start_button.click()
        self.later.answer_all()
        self.assertEqual(panel.research_results, {})

    def test_closing_the_screen_cancels_it(self):
        panel = self.started()
        panel.close_research()
        self.assertFalse(panel.slow_timer.isActive())
        self.later.answer_all()
        self.assertEqual(len(self.lookups()), 2)
        self.assertEqual(panel.research_results, {})
        self.assertEqual(self.toasts, [])

    def test_the_mods_page_closes_the_builders_lookups_with_its_screen(self):
        panel = self.started()
        screen = mods_builder.QWidget()
        screen.panel, screen.under = panel, None
        holder = mods_builder.QWidget()
        self.addCleanup(holder.deleteLater)
        mods_builder.QVBoxLayout(holder).addWidget(screen)
        screens = mods_builder.AiScreens.__new__(mods_builder.AiScreens)
        screens.view = holder
        screens.drop(screen)
        self.assertTrue(panel.closed)
        self.later.answer_all()
        self.assertEqual(panel.research_results, {})


class StillWorking(ResearchCase):
    def test_a_slow_answer_says_still_working_after_fifteen_seconds(self):
        self.later.hold_build = True
        panel = self.started()
        self.assertTrue(panel.busy)
        self.assertTrue(panel.slow_timer.isActive())
        self.assertTrue(panel.still_working.isHidden())
        self.time[0] += 14
        panel.slow_timer.timeout.emit()
        self.assertTrue(panel.still_working.isHidden(), "not yet")
        self.time[0] += 1
        panel.slow_timer.timeout.emit()
        self.assertFalse(panel.still_working.isHidden())
        self.assertEqual(panel.still_working.text(), "Still working…")
        self.later.answer("build")
        self.assertTrue(panel.still_working.isHidden())
        self.assertIsNotNone(panel.pack)

    def test_a_slow_lookup_says_so_on_its_row(self):
        panel = self.started()
        first, second, third = (self.row(panel, mod_id) for mod_id in (PRIMAL, ETERNAL, S_PLUS))
        self.time[0] += 10
        self.later.answer()            # the first answers; the third starts 10 s after the second
        self.time[0] += 5
        panel.slow_timer.timeout.emit()
        self.assertEqual(second.status.text(), "Still working…")
        self.assertEqual(third.status.text(), "Looking up sources…")
        self.assertTrue(first.status_row.isHidden())
        self.assertTrue(panel.still_working.isHidden(), "the chat isn't waiting")
        self.time[0] += 10
        panel.slow_timer.timeout.emit()
        self.assertEqual(third.status.text(), "Still working…")
        self.later.answer_all()
        self.assertFalse(panel.slow_timer.isActive(), "it ticks only while something is waited for")
        self.assertTrue(all(self.row(panel, mod_id).status_row.isHidden() for mod_id in ALL))

    def test_the_players_own_lookup_shows_it_too(self):
        self.server.not_researched = []
        panel = self.started()
        row = self.row(panel, SPYGLASS)
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            row.look_up.click()
        self.assertEqual(row.status.text(), "Looking up sources…")
        self.time[0] += 15
        panel.slow_timer.timeout.emit()
        self.assertEqual(row.status.text(), "Still working…")
        self.server.broken = {SPYGLASS}
        self.later.answer_all()
        self.assertEqual(self.toasts[-1][0], "Couldn’t look it up")
        self.assertTrue(row.status_row.isHidden())
        self.assertFalse(row.look_up.isHidden(), "Look up sources… is back")

    def test_every_new_button_keeps_out_of_the_focus_order(self):
        panel = self.started()
        self.later.answer_all()
        for button in panel.findChildren(QAbstractButton):
            if button.text() == "Try again":
                self.assertEqual(button.focusPolicy(), mods_builder.Qt.FocusPolicy.NoFocus)


class Wire(unittest.TestCase):
    """mods/build's research part and the fake's mods/research, as the contract has them."""

    @staticmethod
    def build(research):
        doc = {"reply": "Hello."}
        if research is not MISSING:
            doc["research"] = research
        return mods_api.ModsApi(lambda path, body, limit: doc).build(mods_api.Conversation(), "a pack", brief={})

    def test_a_list_of_ids_and_the_older_true_are_both_read(self):
        reply = self.build({"done": [PRIMAL], "notResearched": [S_PLUS, "x", 5, None, S_PLUS, SPYGLASS]})
        self.assertEqual((reply.researched, reply.not_researched, reply.none_researched),
                         ((PRIMAL,), (S_PLUS, SPYGLASS), False))
        old = self.build({"done": [], "notResearched": True})
        self.assertEqual((old.not_researched, old.none_researched), ((), True))
        for odd in (MISSING, None, [], {}, "x", {"notResearched": False}, {"notResearched": "all"},
                    {"notResearched": 1}, {"notResearched": {"a": 1}}, {"notResearched": None}):
            with self.subTest(odd=odd):
                reply = self.build(odd)
                self.assertEqual((reply.not_researched, reply.none_researched), ((), False))

    def test_the_fake_attaches_stored_research_and_lists_the_rest(self):
        server = FakeModsServer()
        api = mods_api.ModsApi(server.post)
        first = api.build(mods_api.Conversation(), "hi", brief={}, research=True)
        self.assertEqual((first.researched, first.not_researched), ((), (S_PLUS,)))
        api.research([S_PLUS])
        again = api.build(mods_api.Conversation(), "hi", brief={}, research=True)
        self.assertEqual((again.researched, again.not_researched), ((S_PLUS,), ()))
        self.assertEqual([path for path, _ in server.calls].count("mods/research"), 1, "build never researches")

    def test_the_fake_takes_one_or_two_ids_and_counts_one_lookup_each(self):
        server = FakeModsServer()
        for ids in ([], [S_PLUS, PRIMAL, ETERNAL], [S_PLUS, S_PLUS], ["x"], [5], "731604991", None):
            with self.subTest(ids=ids):
                self.assertEqual(server.do_mods_research({"gameId": "ark_se", "modIds": ids}),
                                 (400, {"error": "invalid_request", "field": "modIds"}))
        self.assertEqual(server.used["research"], 0, "a refused call costs nothing")
        self.assertEqual(server.do_mods_research({"modIds": [S_PLUS, PRIMAL]})["left"], LIMITS["research"] - 2)
        self.assertEqual(server.do_mods_research({"modIds": [ETERNAL]})["left"], LIMITS["research"] - 3)


if __name__ == "__main__":
    unittest.main()
