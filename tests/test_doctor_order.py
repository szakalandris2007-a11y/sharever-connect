"""Mod Doctor's order findings: sharever.app's new order (fix.order) is applied as it is and told by the mods that
really move; a finding whose order already fits is settled and counts nowhere; without an order that fits the list as
it is now there is Check again in place of the fix."""

import itertools
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from sharever_connect import mods_ai, mods_api
from sharever_connect.mods_api import Finding, Fix, ModEntry
from sharever_connect.views import mod_sheet, mods_doctor
from tests import layout_fit, test_mods_doctor as doctor_tests   # by its module: see tests/test_small_windows_mods.py
from tests.test_mods_doctor import ETERNAL, PRIMAL, S_PLUS, SPY, STORAGE

APP = QApplication.instance() or QApplication([])
FITS = "The order already fits."
BOTH_FIRST = "Two mods both ask to load first. Keep the one whose changes matter more to you on top."
BOTH_LAST = "Two mods both ask to load last. Keep the one whose changes matter more to you at the bottom."
AMP = ModEntry("1814953878", "Kraken’s Better Dinos & Friends")


def off(entry):
    return ModEntry(entry.id, entry.label, False)


def many(count):
    return tuple(ModEntry(str(100000 + index), f"Mod {index}") for index in range(1, count + 1))


def ids(mods):
    return [entry.id for entry in mods]


def wants(entry, mods, end="first", *, order=True, origin="rules"):
    """A mod that asks for an end of the list, as sharever.app sends it: with the whole new order (as the fix's mods
    too), or (``order`` False, an older answer) with only the mods."""
    rest = [mod_id for mod_id in ids(mods) if mod_id != entry.id]
    whole = tuple([entry.id] + rest if end == "first" else rest + [entry.id])
    fix = Fix("reorder", whole, (), whole if order else ())
    return Finding("likely_issue", origin, (entry.id,), f"{entry.label} wants to load {end}", "", fix, (),
                   "rules" if origin == "rules" else "quick")


def pair(above, below, order=(), origin="rules"):
    return Finding("possible_issue", origin, (above.id, below.id), f"{above.label} loads above {below.label}", "",
                   Fix("reorder", tuple(order) or (above.id, below.id), (), tuple(order)), ())


def state(finding, mods, *others, checked=None):
    return mods_ai.order_state(finding, mods, mods if checked is None else checked, (finding, *others))


def words_of(mods, after):
    return mods_ai.moves_words(mods_ai.order_moves(mods, after), mods_ai.names(mods)).split("\n")


class TheOrderSent(unittest.TestCase):
    def read(self, order, sent=("839162288", "731604991", "1404697612"), kind="reorder", mods=None):
        doc = {"label": "likely_issue", "origin": "rules", "modIds": [PRIMAL.id], "title": "Order", "detail": "",
               "fix": {"kind": kind, "modIds": order if mods is None else mods, "order": order}, "sources": []}
        return Finding.read(doc, sent)

    def test_an_order_and_mods_that_differ_are_no_order_at_all(self):
        order = [S_PLUS.id, SPY.id, PRIMAL.id]
        now = (PRIMAL, SPY, S_PLUS)
        for mods in ([PRIMAL.id], order[::-1], order[:2], [], ids(now)):
            found = self.read(order, mods=mods)
            self.assertEqual((found.fix.kind, found.fix.order), ("reorder", ()), mods)
            self.assertEqual(mods_ai.order_state(found, now, now), "missing", "Check again, whatever the mods say")

    def test_a_whole_order_of_the_mods_that_were_sent_is_kept(self):
        order = [S_PLUS.id, SPY.id, PRIMAL.id]
        self.assertEqual(self.read(order).fix.order, tuple(order))

    def test_an_odd_order_is_as_if_it_had_not_come_and_the_finding_stays(self):
        for odd in (None, "839162288", 5, {}, [], [PRIMAL.id, S_PLUS.id], [PRIMAL.id, S_PLUS.id, S_PLUS.id],
                    [PRIMAL.id, S_PLUS.id, "999999"], [PRIMAL.id, S_PLUS.id, SPY.id, "999999"],
                    [PRIMAL.id, S_PLUS.id, 1404697612], [PRIMAL.id, S_PLUS.id, None], [PRIMAL.id, [S_PLUS.id], {}],
                    [PRIMAL.id, S_PLUS.id, SPY.id, SPY.id]):
            found = self.read(odd)
            self.assertEqual((found.title, found.fix.kind, found.fix.order), ("Order", "reorder", ()), odd)

    def test_only_an_order_fix_has_one(self):
        self.assertEqual(self.read([PRIMAL.id, S_PLUS.id, SPY.id], kind="remove").fix.order, ())

    def test_it_reaches_the_app_through_a_check(self):
        mods = (S_PLUS, off(PRIMAL))
        post = lambda path, body, *_: {   # noqa: E731
            "ai": "skipped", "label": "likely_issue", "checkedAt": "", "findings": [
                {"label": "likely_issue", "origin": "rules", "modIds": [PRIMAL.id], "title": "Order", "detail": "",
                 "fix": {"kind": "reorder", "modIds": order, "order": order}, "sources": []}
                for order in ([PRIMAL.id, S_PLUS.id], [PRIMAL.id])]}
        found = mods_api.ModsApi(post).doctor(mods, ai=False).findings
        self.assertEqual([item.fix.order for item in found], [(PRIMAL.id, S_PLUS.id), ()])


class WhatMoves(unittest.TestCase):
    def test_only_the_mod_that_goes_up_is_named_not_the_ones_it_pushes_down(self):
        mods = (S_PLUS, SPY, STORAGE, PRIMAL)
        plan = mods_ai.plan(wants(PRIMAL, mods).fix, mods, about=(PRIMAL.id,))
        self.assertEqual(ids(plan.after), ids((PRIMAL, S_PLUS, SPY, STORAGE)))
        self.assertEqual(plan.rows[0], ("What changes", "Primal Fear moves from 4 to 1"))
        self.assertEqual(plan.moves, ((PRIMAL.id, 4, 1),))

    def test_of_two_that_change_places_it_is_the_one_the_finding_is_about(self):
        mods = (SPY, S_PLUS)
        for about, words in ((SPY, "Awesome Spyglass! moves from 1 to 2"), (S_PLUS, "Structures Plus (S+) moves from 2 to 1")):
            plan = mods_ai.plan(Fix("reorder", (about.id,), (), (S_PLUS.id, SPY.id)), mods, about=(about.id,))
            self.assertEqual(plan.rows[0][1], words)

    def test_the_order_is_applied_exactly_and_a_switched_off_mod_stays_off(self):
        mods = (S_PLUS, off(SPY), STORAGE, PRIMAL)
        order = (PRIMAL.id, STORAGE.id, SPY.id, S_PLUS.id)
        after = mods_ai.plan(Fix("reorder", (PRIMAL.id,), (), order), mods).after
        self.assertEqual(after, (PRIMAL, STORAGE, off(SPY), S_PLUS))

    def test_three_lines_then_how_many_more(self):
        mods = many(9)
        lines = words_of(mods, tuple(reversed(mods)))
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[3], "and 5 more", "eight move; the one in the middle keeps its place")
        self.assertEqual(len(words_of(mods, mods[2::-1] + mods[3:])), 2, "no empty rest line")

    def test_the_named_mods_are_the_fewest(self):
        mods = many(5)
        for after in itertools.permutations(mods):
            place = [after.index(entry) for entry in mods]
            stay = max(size for size in range(1, 6) for some in itertools.combinations(place, size)
                       if list(some) == sorted(some))
            moves = mods_ai.order_moves(mods, after)
            self.assertLessEqual(len(moves), 5 - stay)
            self.assertEqual(bool(moves), after != mods)
            for mod_id, start, end in moves:
                self.assertNotEqual(start, end)
                self.assertEqual((mods[start - 1].id, after[end - 1].id), (mod_id, mod_id))

    def test_the_words_are_plain(self):
        for text in (FITS, mods_ai.ORDER_CHANGED, mods_ai.ORDER_MISSING, mods_ai.both_ask("last", 3)):
            self.assertNotRegex(text, r"(?i)\b(we|us|our)\b")
        self.assertEqual((mods_ai.ORDER_FITS, mods_ai.both_ask("first"), mods_ai.both_ask("last")),
                         (FITS, BOTH_FIRST, BOTH_LAST))


class WhatItIsWorth(unittest.TestCase):
    def test_an_order_for_the_list_as_it_is_can_be_applied(self):
        mods = (S_PLUS, off(SPY), PRIMAL)
        self.assertEqual(state(wants(PRIMAL, mods), mods), "fix")
        self.assertEqual(state(pair(PRIMAL, S_PLUS, (SPY.id, PRIMAL.id, S_PLUS.id)), mods), "fix")

    def test_switched_off_mods_are_never_in_the_way(self):
        for mods in ((off(S_PLUS), PRIMAL, SPY), (S_PLUS, off(PRIMAL))):
            for order in (True, False):
                self.assertEqual(state(wants(PRIMAL, mods, order=order), mods), "fits", "off doesn't load at all")

    def test_a_list_changed_since_the_check_needs_a_new_check(self):
        checked = (S_PLUS, SPY, PRIMAL)
        finding = wants(PRIMAL, checked)
        for now in ((S_PLUS, SPY, STORAGE, PRIMAL), (S_PLUS, PRIMAL), (SPY, S_PLUS, PRIMAL)):
            self.assertEqual(state(finding, now, checked=checked), "changed", ids(now))
        self.assertEqual(state(finding, (S_PLUS, off(SPY), PRIMAL), checked=checked), "fix", "on or off moves nothing")

    def test_a_changed_list_where_the_place_holds_by_now_fits(self):
        checked = (S_PLUS, SPY, PRIMAL)
        finding = wants(PRIMAL, checked)
        for now in ((PRIMAL, S_PLUS, SPY), (PRIMAL, SPY, S_PLUS), (PRIMAL, STORAGE, S_PLUS, SPY), (S_PLUS, SPY)):
            self.assertEqual(state(finding, now, checked=checked), "fits", ids(now))
        self.assertEqual(state(finding, (STORAGE, PRIMAL, S_PLUS, SPY), checked=checked), "changed",
                         "a new mod stands above it")

    def test_an_older_answer_without_an_order_has_no_fix_unless_it_fits(self):
        mods = (S_PLUS, PRIMAL)
        self.assertEqual(state(wants(PRIMAL, mods, order=False), mods), "missing")
        self.assertEqual(state(wants(S_PLUS, mods, order=False), mods), "fits")
        self.assertEqual(state(pair(PRIMAL, S_PLUS), mods), "missing")
        self.assertEqual(state(pair(S_PLUS, PRIMAL), mods), "fits")
        bare = Finding("possible_issue", "rules", (PRIMAL.id,), "Check the order", "", Fix("reorder", (PRIMAL.id,)), ())
        self.assertEqual(state(bare, mods), "missing", "it names no order, so nothing says it fits")

    def test_an_order_from_the_ai_is_never_applied(self):
        mods = (S_PLUS, PRIMAL)
        for order in ((), (PRIMAL.id, S_PLUS.id)):
            finding = pair(PRIMAL, S_PLUS, order, "ai")
            self.assertTrue(mods_ai.only_says(finding))
            self.assertEqual(state(finding, mods), "")
            self.assertEqual(state(finding, mods[::-1]), "fits", "and one that is met is still settled")

    def test_a_mod_in_an_older_plan_that_is_not_in_the_list_is_no_matter(self):
        self.assertEqual(state(pair(ETERNAL, PRIMAL), (S_PLUS, PRIMAL)), "fits")
        self.assertIsNone(mods_ai.new_order((S_PLUS, PRIMAL), (ETERNAL.id, S_PLUS.id, PRIMAL.id)))

    def test_older_answers_two_mods_that_ask_for_the_same_end_are_left_to_the_player(self):
        mods = (S_PLUS, PRIMAL, ETERNAL)
        for end, one, other in (("first", PRIMAL, ETERNAL), ("last", S_PLUS, PRIMAL)):
            first, second = wants(one, mods, end, order=False), wants(other, mods, end, order=False)
            self.assertEqual((state(first, mods, second), state(second, mods, first)), (end, end))
        first, last = wants(PRIMAL, mods, order=False), wants(S_PLUS, mods, "last", order=False)
        self.assertEqual(state(first, mods, last), "missing", "one first and one last don't clash")
        rival = wants(ETERNAL, mods, order=False)
        self.assertEqual(state(first, (S_PLUS, PRIMAL, off(ETERNAL)), rival, checked=mods), "missing", "off is no rival")

    def test_other_fixes_and_none_have_no_order(self):
        for fix in (None, Fix("none", ()), Fix("disable", (PRIMAL.id,))):
            self.assertEqual(state(Finding("likely_issue", "rules", (PRIMAL.id,), "x", "", fix, ()), (PRIMAL,)), "")


class OrderServer(doctor_tests.AiFakeServer):
    """Every answer carries ``said(mods)``, whatever order the list is in."""

    said = staticmethod(lambda mods: ())
    summary_words = None

    def do_mods_doctor(self, body):
        reply = super().do_mods_doctor(body)
        if isinstance(reply, tuple):
            return reply
        mods = tuple(ModEntry(entry["id"], "", entry.get("enabled", True)) for entry in body["mods"])
        reply["findings"] = [{
            "label": item.label, "origin": item.origin, "source": item.source, "title": item.title,
            "modIds": list(item.mod_ids), "detail": item.detail, "sources": [],
            "fix": item.fix and {"kind": item.fix.kind, "modIds": list(item.fix.mod_ids),
                                 **({"order": list(item.fix.order)} if item.fix.order else {})}}
            for item in self.said(mods)]
        reply["summary"] = self.summary_words
        return reply


class OnTheScreen(doctor_tests.DoctorTestCase):
    def setUp(self):
        super().setUp()
        self.server = OrderServer(friends={"friend"})
        self.api = mods_api.ModsApi(self.server.post)
        self.addCleanup(mod_sheet._doctor.clear)
        self.shown = []

    def say(self, *entries, **more):
        self.server.said = lambda mods: [wants(entry, mods, **more) for entry in entries if entry.id in ids(mods)]

    def cards(self, panel):
        return [card for card in panel.cards if isinstance(card, mods_doctor.FindingCard)]

    def chips(self, panel):
        return [panel.chips.itemAt(index).widget().words for index in range(panel.chips.count())]

    def press(self, card, answer=QDialog.DialogCode.Accepted):
        with mock.patch.object(mods_doctor.FixDialog, "exec", lambda dialog: self.shown.append(dialog) or answer):
            card.fix.click()

    def saves(self):
        return [path for path, _body in self.server.calls].count("modlists/save")

    def test_an_order_that_fits_is_settled_without_a_button_and_counts_nowhere(self):
        self.say(PRIMAL)
        self.server.summary_words = "One order problem."
        panel = self.doctor(mods=(PRIMAL, S_PLUS))
        card, = self.cards(panel)
        self.assertTrue(card.settled)
        self.assertEqual((card.fix, card.again, card.show_row), (None, None, None))
        self.assertEqual(card.order_line.text(), FITS)
        self.assertEqual(card.chip.words, "Settled")
        self.assertTrue(card.accessibleName().startswith("Settled"))
        self.assertEqual(self.chips(panel), ["No known issues  2 of 2 mods"])
        self.assertFalse([part for part in panel.cards if part.objectName() == "doctorSummary"])
        self.assertEqual(mod_sheet.doctor_findings(PRIMAL.id)[1], (), "nor on the mod's own details sheet")

    def test_after_the_fix_the_same_finding_does_not_come_back(self):
        """Even from a server that never takes it back."""
        self.say(PRIMAL)
        panel = self.doctor(mods=(S_PLUS, SPY, STORAGE, PRIMAL))
        self.assertEqual(self.chips(panel)[0], "Likely issue  1")
        self.assertEqual(len(mod_sheet.doctor_findings(PRIMAL.id)[1]), 1)
        self.press(self.cards(panel)[0])
        self.assertEqual(dict(self.shown[0].plan.rows)["What changes"], "Primal Fear moves from 4 to 1")
        self.assertEqual(ids(panel.subject.mods), ids((PRIMAL, S_PLUS, SPY, STORAGE)))
        for _again in range(2):
            card, = self.cards(panel)
            self.assertEqual((card.settled, card.fix), (True, None))
            self.assertEqual(mod_sheet.doctor_findings(PRIMAL.id)[1], ())
            panel.check_rules()

    def test_the_fix_is_settled_also_when_the_next_check_gets_no_answer(self):
        self.say(PRIMAL)
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        with mock.patch.object(self.api, "doctor", side_effect=mods_api.ModsError("network")):
            self.press(self.cards(panel)[0])
        self.assertTrue(self.cards(panel)[0].settled)

    def test_an_older_answer_offers_a_free_check_again_in_place_of_the_fix(self):
        self.say(PRIMAL, order=False)
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        card, = self.cards(panel)
        self.assertIsNone(card.fix)
        self.assertEqual(card.order_line.text(), mods_ai.ORDER_MISSING)
        self.assertEqual(self.chips(panel)[0], "Likely issue  1")
        self.say(PRIMAL)
        card.again.click()
        self.assertIs(self.doctor_calls()[-1]["ai"], False)
        self.assertEqual(self.cards(panel)[0].fix.text(), "Fix the order…")

    def test_an_order_card_of_the_ai_shows_without_a_button(self):
        """An older server's AI still sent orders; the rules give them now."""
        for order in (True, False):
            self.say(PRIMAL, order=order, origin="ai")
            panel = self.doctor(mods=(S_PLUS, PRIMAL))
            panel.ai_button.click()
            card, = self.cards(panel)
            self.assertEqual((card.fix, card.again, card.order_line, card.settled), (None, None, None, False))
            panel.open_fix(card.finding)
            self.assertEqual((self.shown, ids(panel.subject.mods)), ([], ids((S_PLUS, PRIMAL))))

    def test_two_mods_that_ask_for_the_same_place_in_an_older_answer(self):
        for end, words, mods in (("first", BOTH_FIRST, (S_PLUS, PRIMAL, ETERNAL)),
                                 ("last", BOTH_LAST, (PRIMAL, ETERNAL, S_PLUS))):
            self.say(PRIMAL, ETERNAL, end=end, order=False)
            panel = self.doctor(mods=mods)
            self.assertEqual([card.order_line.text() for card in self.cards(panel)], [words, words])
            self.assertEqual([(card.fix, card.again) for card in self.cards(panel)], [(None, None)] * 2)
            self.assertEqual(self.chips(panel)[0], "Likely issue  2", "still a problem, so it still counts")

    def test_one_finding_for_both_without_a_fix_shows_as_it_is(self):
        for fix in (None, Fix("none", ())):
            self.server.said = lambda mods, fix=fix: [Finding(
                "possible_issue", "rules", (PRIMAL.id, ETERNAL.id), "Two mods want to load first", "You choose.", fix, (),
                "rules")]
            card, = self.cards(self.doctor(mods=(S_PLUS, PRIMAL, ETERNAL)))
            self.assertEqual((card.fix, card.again, card.order_line, card.settled), (None, None, None, False))
            self.assertEqual(card.title.text(), "Two mods want to load first")

    def test_a_list_changed_before_the_press_asks_for_a_new_check(self):
        self.say(PRIMAL)
        panel = self.doctor(mods=(S_PLUS, SPY, PRIMAL))
        panel.subject.item = self.api.save(name="Changed", mods=[STORAGE, SPY, S_PLUS, PRIMAL])
        saves = self.saves()
        self.press(self.cards(panel)[0])
        self.assertEqual((self.shown, self.saves()), ([], saves), "an order for another list is never applied")
        card, = self.cards(panel)
        self.assertEqual((card.fix, card.order_line.text()), (None, mods_ai.ORDER_CHANGED))
        self.assertIsNone(card.again, "said once, above the findings")
        self.assertEqual((panel.status.text(), panel.retry.text()), (mods_ai.ORDER_CHANGED, "Check again"))
        panel.retry.click()
        self.assertEqual([entry["id"] for entry in self.doctor_calls()[-1]["mods"]], ids(panel.subject.mods))
        self.assertTrue(panel.retry.isHidden())
        self.press(self.cards(panel)[0])
        self.assertEqual(self.shown[0].plan.rows[0][1], "Primal Fear moves from 4 to 1")
        self.assertEqual(ids(panel.subject.mods), ids((PRIMAL, STORAGE, SPY, S_PLUS)))

    def test_a_list_that_fits_by_the_press_says_so_and_changes_nothing(self):
        self.say(PRIMAL)
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        panel.subject.item = self.api.save(name="Changed", mods=[PRIMAL, S_PLUS])
        saves = self.saves()
        self.press(self.cards(panel)[0])
        self.assertEqual(self.shown, [], "no window with only Close")
        self.assertEqual(self.toasts, [("Nothing to fix", FITS)])
        self.assertEqual(self.saves(), saves)
        self.assertTrue(self.cards(panel)[0].settled)
        self.assertEqual(self.chips(panel), ["No known issues  2 of 2 mods"])

    def test_a_newer_version_that_already_fits_is_no_error(self):
        self.say(PRIMAL)
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        stored = self.server.lists[self.subject.item.id]
        stored["revision"] += 1
        stored["mods"] = list(reversed(stored["mods"]))
        stored["history"][stored["revision"]] = {"description": "", "mods": stored["mods"], "settings": None}
        self.press(self.cards(panel)[0])
        self.assertEqual(self.toasts, [("Nothing to fix", FITS)])
        self.assertTrue(self.cards(panel)[0].settled)

    def test_a_worlds_own_check_does_the_same(self):
        self.say(PRIMAL)
        rows = [[entry.id, entry.label, entry.enabled] for entry in (S_PLUS, off(SPY), PRIMAL)]
        picker = SimpleNamespace(value=lambda: tuple(map(tuple, rows)),
                                 set_mods=lambda mods: rows.__setitem__(slice(None), [list(mod) for mod in mods]))
        tab = SimpleNamespace(picker=picker, can_edit=True, source=("web", {"worldId": "w1", "name": "Island"}))
        panel = mods_doctor.DoctorPanel(mods_doctor.WorldTabSubject(tab), self.api, allowance=self.allowance)
        self.addCleanup(panel.deleteLater)
        self.press(self.cards(panel)[0])
        self.assertEqual([(row[0], row[2]) for row in rows], [(PRIMAL.id, True), (S_PLUS.id, True), (SPY.id, False)])
        self.assertEqual(self.shown[0].plan.rows[0][1], "Primal Fear moves from 3 to 1")
        self.assertTrue(self.cards(panel)[0].settled)

    def test_show_in_list_goes_to_the_mod_that_moves(self):
        self.say(SPY, end="last")
        panel = self.doctor(mods=(SPY, S_PLUS, PRIMAL))
        lit = []
        with mock.patch.object(mods_doctor.ListSubject, "show_row", lambda subject, mod_id: lit.append(mod_id) or True):
            panel.show_row(self.cards(panel)[0].finding)
        self.assertEqual(lit, [SPY.id])

    def test_a_name_with_an_ampersand_shows_whole(self):
        mods = (S_PLUS, AMP)
        finding = wants(AMP, mods)
        dialog = mods_doctor.FixDialog(None, mods_ai.plan(finding.fix, mods, about=finding.mod_ids), mods_ai.names(mods))
        card = mods_doctor.FindingCard(finding, mods_ai.names(mods), lambda f: None, order="fits")
        for widget in (dialog, card):
            self.addCleanup(widget.deleteLater)
        labels = [part for part in dialog.findChildren(QLabel) + card.findChildren(QLabel) if "&" in part.text()]
        self.assertIn("Kraken’s Better Dinos & Friends moves from 2 to 1", [part.text() for part in labels])
        self.assertIn("1  Kraken’s Better Dinos & Friends", [part.text() for part in labels])
        for part in labels:
            self.assertEqual((part.textFormat(), part.buddy()), (Qt.TextFormat.PlainText, None))
            self.assertNotIn("&&", part.text())

    def test_the_boxes_show_a_mod_that_goes_a_long_way_in_both(self):
        mods = many(20)
        finding = wants(mods[-1], mods)
        dialog = mods_doctor.FixDialog(None, mods_ai.plan(finding.fix, mods, about=finding.mod_ids), mods_ai.names(mods))
        self.addCleanup(dialog.deleteLater)
        shown = [part.text() for part in dialog.findChildren(QLabel)]
        self.assertIn("20  Mod 20", shown)
        self.assertIn("1  Mod 20", shown)
        self.assertLessEqual(len(mods_doctor.box_rows(mods, 0, 20, (1, 9, 18))), mods_doctor.BOX_ROWS)

    def test_the_card_without_a_fix_fits_every_width(self):
        finding = wants(AMP, (S_PLUS, AMP))
        for width in (420, 760, 1600):
            for order in ("fits", "first", "last", "changed", "missing"):
                card = mods_doctor.FindingCard(finding, {}, lambda f: None, order=order, on_again=lambda f: None,
                                               note=mods_ai.GET_AGAIN)
                card.resize(width, 400)
                card.show()
                APP.processEvents()
                card.resize(width, max(card.sizeHint().height(), card.heightForWidth(width)))
                for _ in range(3):
                    APP.processEvents()
                self.assertEqual(layout_fit.problems(card), [], f"{order} at {width}")
                card.hide()
                card.deleteLater()

    @unittest.skipUnless(os.environ.get("ORDER_SHOTS"), "pictures on request")
    def test_pictures(self):
        def shot(widget, name):
            widget.show()
            for _ in range(6):
                APP.processEvents()
            widget.grab().save(os.path.join(os.environ["ORDER_SHOTS"], name))
            widget.hide()

        def doctor(*mods):
            panel = self.doctor(mods=mods)
            panel.setObjectName("shot")
            panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            panel.setStyleSheet(panel.styleSheet() + " QWidget#shot { background: #14171d; }")
            panel.resize(900, 700)
            return panel
        self.say(PRIMAL)
        panel = doctor(S_PLUS, SPY, STORAGE, AMP, PRIMAL)
        shot(panel, "1-before.png")
        self.press(self.cards(panel)[0])
        shot(self.shown[0], "2-window.png")
        shot(panel, "3-after.png")
        self.say(PRIMAL, ETERNAL, order=False)
        shot(doctor(S_PLUS, PRIMAL, ETERNAL), "4-both-first.png")
        self.say(PRIMAL, order=False)
        shot(doctor(S_PLUS, PRIMAL), "5-check-again.png")
        long = tuple(ModEntry(entry.id, f"{entry.label} with a rather long name & more") for entry in many(20))
        dialog = mods_doctor.FixDialog(None, mods_ai.plan(Fix("reorder", (), (), tuple(reversed(ids(long)))), long),
                                       mods_ai.names(long))
        shot(dialog, "6-many.png")
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
