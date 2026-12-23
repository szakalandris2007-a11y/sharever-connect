"""Mod Doctor's results by source (build26, website main 982b85b), and two Builder answers.

Every finding says which check found it (Rules, Quick AI check, Deep check, Research, Server log), the head says
what the answer was based on ("Read 14 of 16 descriptions · no research · no log") and when each check ran when
the server says so, and an "unknown" answer whose summary starts "Not enough info to judge" is grey, never the
green "No known issues". An order finding can show its mod's row on the list page before anything moves.

All of it is optional on the wire: an older server sends none of it and the screen is as it was.

The Builder: an answer that fails keeps the chat and offers Try again; a pack that wasn't researched says so."""

import re
import unittest
from datetime import datetime, timezone
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel

from sharever_connect import mods_ai, mods_api
from sharever_connect.mods_api import Basis, DoctorResult, Finding, Fix, Source
from sharever_connect.views import mods_builder, mods_doctor, mods_list, mods_page
from tests import layout_fit
from tests.test_mods_builder import BuilderTestCase
from tests.test_mods_doctor import APP, PRIMAL, S_PLUS, STORAGE, WIKI, AiFakeServer, DoctorTestCase
from tests.test_mods_lists_boards import Boards

MARKUP = "<b>bold</b> <a href='https://example.com'>link</a>"
CLOCK = r"(?:[A-Z][a-z]{2} \d{1,2}, )?\d\d:\d\d"   # "12:01" today, "Dec 21, 12:01" another day
NOT_ENOUGH_SUMMARY = "Not enough info to judge: none of these mods has a description to read."


def finding_doc(**extra):
    doc = {"label": "possible_issue", "origin": "ai", "modIds": [PRIMAL.id], "title": "Might clash",
           "detail": "", "fix": None, "sources": []}
    doc.update(extra)
    return doc


def doctor_api(**extra):
    doc = {"checkedAt": "2026-12-23T12:01:00Z", "ai": "used", "aiReason": None, "label": "possible_issue",
           "summary": None, "findings": [finding_doc()], "mods": [], "left": 3}
    doc.update(extra)
    api = mods_api.ModsApi(lambda *args, **kwargs: {})
    api.sent = []
    api._post = lambda path, body, *args, **kwargs: api.sent.append((path, body)) or doc
    return api


class Wire(unittest.TestCase):
    """What mods/doctor's answer may carry, and what the app makes of anything else."""

    def test_a_finding_reads_its_source(self):
        for source in ("quick", "deep", "research", "log"):
            self.assertEqual(Finding.read(finding_doc(source=source)).source, source)
        for source in ("rules", "research", "log"):
            self.assertEqual(Finding.read(finding_doc(origin="rules", source=source)).source, source)
        self.assertEqual(mods_api.FINDING_SOURCES, ("rules", "quick", "deep", "research", "log"))

    def test_no_source_is_none_and_an_unknown_one_is_empty(self):
        self.assertIsNone(Finding.read(finding_doc()).source, "an older server")
        self.assertIsNone(Finding.read(finding_doc(source=None)).source)
        for value in ("", "ai", "web", "DEEP", 3, ["deep"], {"kind": "deep"}, True):
            read = Finding.read(finding_doc(source=value))
            self.assertIsNotNone(read, value)
            self.assertEqual(read.source, "", value)
            self.assertEqual(read.title, "Might clash")

    def test_an_ai_answer_is_never_labelled_rules(self):
        self.assertEqual(Finding.read(finding_doc(origin="ai", source="rules")).source, "")

    def test_older_code_still_builds_a_finding_without_a_source(self):
        self.assertIsNone(Finding("possible_issue", "ai", (PRIMAL.id,), "Maybe", "", None, ()).source)

    def test_the_basis_is_read_with_counts_or_yes_and_no(self):
        read = doctor_api(basis={"mods": 16, "withText": 14, "researched": False, "log": False}).doctor([PRIMAL])
        self.assertEqual(read.basis, Basis(16, 14, False, False))
        read = doctor_api(basis={"mods": 16, "withText": 14, "researched": 3, "log": 1}).doctor([PRIMAL])
        self.assertEqual(read.basis, Basis(16, 14, 3, 1))
        read = doctor_api(basis={"mods": 2, "withText": 2, "researched": True, "log": True}).doctor([PRIMAL])
        self.assertEqual(read.basis, Basis(2, 2, True, True))

    def test_a_missing_or_odd_basis_is_left_out(self):
        self.assertIsNone(doctor_api().doctor([PRIMAL]).basis, "an older server")
        for value in (None, [], "14 of 16", 5, {}, {"mods": "16"}, {"withText": -1}, {"mods": True}):
            self.assertIsNone(doctor_api(basis=value).doctor([PRIMAL]).basis, value)
        part = doctor_api(basis={"mods": 16, "withText": "many", "log": "yes"}).doctor([PRIMAL]).basis
        self.assertEqual(part, Basis(16, None, None, None))

    def test_times_per_check_are_read_when_sent(self):
        read = doctor_api(checks={"rules": "2026-12-23T12:00:00Z", "quick": {"at": "2026-12-23T12:01:00Z"},
                                  "deep": None, "other": "2026-12-23T12:09:00Z"}).doctor([PRIMAL])
        self.assertEqual(dict(read.checks), {"rules": "2026-12-23T12:00:00Z", "quick": "2026-12-23T12:01:00Z"})
        for value in (None, [], "12:01", 5, {"quick": 12}, {"quick": {"when": "x"}}, {"quick": ""},
                      {"quick": "x" * 41}):
            self.assertEqual(doctor_api(checks=value).doctor([PRIMAL]).checks, (), value)
        self.assertEqual(doctor_api().doctor([PRIMAL]).checks, ())

    def test_research_time_and_the_latest_of_each_check_are_kept(self):
        read = doctor_api(checks={"rules": "2026-12-23T12:00:00Z", "deep": "2026-12-23T12:03:00Z",
                                  "research": "2026-12-23T12:02:00Z"}).doctor([PRIMAL])
        self.assertEqual(dict(read.checks)["research"], "2026-12-23T12:02:00Z")
        newer = {"quick": "2026-12-23T12:05:00Z", "deep": "2026-12-23T12:03:00Z"}
        older = mock.Mock(checks=(("quick", "2026-12-23T12:01:00Z"), ("research", "2026-12-23T12:02:00Z")))
        times = mods_ai.check_times(older, newer)
        self.assertEqual(times["quick"], "2026-12-23T12:05:00Z", "a late older answer doesn't replace a newer time")
        self.assertEqual(times["research"], "2026-12-23T12:02:00Z")
        self.assertIn("Research", mods_ai.ran_words(times))

    def test_the_answer_remembers_which_check_was_asked_for(self):
        api = doctor_api()
        self.assertEqual(api.doctor([PRIMAL], ai=False).asked, "rules")
        self.assertEqual(api.doctor([PRIMAL], ai=True).asked, "quick")
        self.assertEqual(api.doctor([PRIMAL], ai=True, deep=True).asked, "deep")

    def test_the_labels_are_unchanged_and_there_is_no_verdict(self):
        self.assertEqual(set(mods_api.LABELS), {"verified_issue", "documented_conflict", "likely_issue",
                                                "possible_issue", "no_known_issues", "unknown"})
        self.assertFalse(hasattr(doctor_api(verdict="not_enough_info").doctor([PRIMAL]), "verdict"))

    def test_the_request_is_unchanged(self):
        api = doctor_api()
        api.doctor([PRIMAL], ai=True, deep=True, map_id="TheIsland")
        path, body = api.sent[-1]
        self.assertEqual(path, "mods/doctor")
        self.assertEqual(sorted(body), ["ai", "deep", "gameId", "mapId", "mods"], "nothing new is sent")
        self.assertTrue(mods_api.valid_request("mods/doctor", body))


class Words(unittest.TestCase):
    def ai(self, source=None, sources=()):
        return Finding("possible_issue", "ai", (PRIMAL.id,), "Maybe", "", None, tuple(sources), source)

    def rules(self, source=None):
        return Finding("verified_issue", "rules", (PRIMAL.id,), "Gone", "", None, (), source)

    def test_the_five_labels(self):
        self.assertEqual(mods_ai.source_words(self.rules("rules"), "deep"), "Rules")
        self.assertEqual(mods_ai.source_words(self.ai("quick"), "deep"), "Quick AI check")
        self.assertEqual(mods_ai.source_words(self.ai("deep"), "quick"), "Deep check")
        self.assertEqual(mods_ai.source_words(self.ai("research")), "Research")
        self.assertEqual(mods_ai.source_words(self.rules("log")), "Server log")

    def test_an_unknown_source_has_no_label(self):
        self.assertEqual(mods_ai.source_words(self.ai(""), "deep"), "")
        self.assertEqual(mods_ai.source_words(self.rules(""), "rules"), "")

    def test_an_older_server_is_labelled_from_what_was_asked(self):
        self.assertEqual(mods_ai.source_words(self.rules(), "rules"), "Rules")
        self.assertEqual(mods_ai.source_words(self.rules(), "deep"), "Rules", "rules run with every check")
        self.assertEqual(mods_ai.source_words(self.ai(), "quick"), "Quick AI check")
        self.assertEqual(mods_ai.source_words(self.ai(), "deep"), "Deep check")
        self.assertEqual(mods_ai.source_words(self.ai(), ""), "Quick AI check")

    def test_the_basis_line(self):
        words = mods_ai.basis_words
        self.assertEqual(words(Basis(16, 14, False, False)), "Read 14 of 16 descriptions · no research · no log")
        self.assertEqual(words(Basis(16, 14, 0, 0)), "Read 14 of 16 descriptions · no research · no log")
        self.assertEqual(words(Basis(16, 16, True, True)),
                         "Read 16 of 16 descriptions · research read · server log read")
        self.assertEqual(words(Basis(16, 9, 3, 2)),
                         "Read 9 of 16 descriptions · research on 3 mods · server log read")
        self.assertEqual(words(Basis(1, 1, 1, None)), "Read 1 of 1 description · research on 1 mod")
        self.assertEqual(words(Basis(None, 4, None, False)), "Read 4 descriptions · no log")
        self.assertEqual(words(Basis(16, None, None, None)), "", "a count alone says nothing")
        self.assertEqual(words(None), "")

    def test_when_each_check_ran(self):
        now = datetime(2026, 12, 23, 12, 30, tzinfo=timezone.utc)

        def local(stamp):
            return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().strftime("%H:%M")

        quick, deep, rules = "2026-12-23T12:01:00Z", "2026-12-23T12:03:00Z", "2026-12-23T12:00:00Z"
        self.assertEqual(mods_ai.ran_words({"quick": quick, "deep": deep}, now),
                         f"Quick check {local(quick)} · Deep check {local(deep)}")
        self.assertEqual(mods_ai.ran_words({"deep": deep, "rules": rules, "quick": quick}, now),
                         f"Rules check {local(rules)} · Quick check {local(quick)} · Deep check {local(deep)}")
        self.assertEqual(mods_ai.ran_words({}, now), "")
        self.assertEqual(mods_ai.ran_words(None, now), "")
        self.assertEqual(mods_ai.ran_words({"quick": "yesterday", "deep": None}, now), "", "unreadable: not shown")
        self.assertRegex(mods_ai.clock_words("2026-12-03T12:01:00Z", now), r"^Dec [234], \d\d:\d\d$")

    def test_times_come_only_from_the_server(self):
        plain = DoctorResult("2026-12-23T12:05:00Z", "used", None, "unknown", None, (), (), 3, None, None, (),
                             "quick")
        self.assertEqual(mods_ai.check_times(plain), {}, "no times sent: no line")
        sent = DoctorResult("2026-12-23T12:05:00Z", "cached", None, "unknown", None, (), (), 3, None, None,
                            (("quick", "2026-12-23T12:05:00Z"), ("deep", "2026-12-23T11:00:00Z")), "quick")
        first = mods_ai.check_times(sent)
        self.assertEqual(first, {"quick": "2026-12-23T12:05:00Z", "deep": "2026-12-23T11:00:00Z"})
        self.assertEqual(mods_ai.check_times(plain, first), first, "kept from the earlier answer")

    def test_not_enough_info_needs_the_unknown_label_and_the_summary(self):
        def answer(label, summary):
            return DoctorResult("", "skipped", None, label, summary, (), (), None)

        self.assertTrue(mods_ai.not_enough(answer("unknown", NOT_ENOUGH_SUMMARY)))
        self.assertTrue(mods_ai.not_enough(answer("unknown", "  not enough info to judge…")))
        self.assertFalse(mods_ai.not_enough(answer("unknown", None)))
        self.assertFalse(mods_ai.not_enough(answer("unknown", "Steam has nothing on these.")))
        self.assertFalse(mods_ai.not_enough(answer("no_known_issues", NOT_ENOUGH_SUMMARY)))


class SourcedServer(AiFakeServer):
    """The fake with build26's optional fields on, and AI findings that say their own source."""

    doctor_sources = True
    ai_source = None   # set to force every AI finding's source

    def do_mods_doctor(self, body):
        reply = super().do_mods_doctor(body)
        if isinstance(reply, tuple):
            return reply
        for finding in reply["findings"]:
            if finding["origin"] == "ai":
                finding["source"] = self.ai_source or ("deep" if body.get("deep") else "quick")
            else:
                finding.setdefault("source", "rules")
        return reply


class Panel(DoctorTestCase):
    def cards(self, panel):
        return [card for card in panel.cards if isinstance(card, mods_doctor.FindingCard)]

    def deep(self, panel):
        with mock.patch.object(mods_doctor.DeepDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.deep_button.click()

    def chips(self, panel):
        return [panel.chips.itemAt(index).widget() for index in range(panel.chips.count())]

    def group(self, panel):
        return next(card for card in panel.cards if isinstance(card, mods_doctor.GroupCard))

    def sourced(self):
        self.server = SourcedServer(friends={"friend"})
        self.api = mods_api.ModsApi(self.server.post)

    # an older server: nothing new in the answer ------------------------------------------------------------
    def test_an_older_answer_labels_every_finding_from_what_was_asked(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE))
        self.assertTrue(self.cards(panel))
        self.assertEqual({card.source.text() for card in self.cards(panel)}, {"Rules"})
        panel.ai_button.click()
        by_origin = {card.finding.origin: card.source.text() for card in self.cards(panel)}
        self.assertEqual(by_origin, {"rules": "Rules", "ai": "Quick AI check"})
        self.deep(panel)
        by_origin = {card.finding.origin: card.source.text() for card in self.cards(panel)}
        self.assertEqual(by_origin, {"rules": "Rules", "ai": "Deep check"})
        for card in self.cards(panel):
            self.assertEqual(card.source.textFormat(), Qt.TextFormat.PlainText)
            self.assertFalse(card.source.isHidden())

    def test_an_older_answer_has_no_time_line_and_no_basis_line(self):
        panel = self.doctor()
        panel.ai_button.click()
        self.assertTrue(panel.ran.isHidden())
        self.assertEqual(panel.ran.text(), "")
        self.assertTrue(panel.basis.isHidden())
        self.assertIn("rules ran", panel.meta.text(), "the head's own line stays")

    def test_a_clean_answer_stays_green(self):
        panel = self.doctor(mods=(S_PLUS,))
        group = self.group(panel)
        self.assertFalse(group.not_enough)
        self.assertEqual(group.chip.words, "No known issues")
        self.assertEqual(group.chip.property("tone"), "success")
        self.assertEqual(group.line.text(), mods_doctor.CLEAN_LINE)
        self.assertEqual([chip.label for chip in self.chips(panel)], ["no_known_issues"])

    # the server with the new fields ------------------------------------------------------------------------
    def test_the_servers_source_is_shown_on_each_finding(self):
        self.sourced()
        panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE))
        panel.ai_button.click()
        by_origin = {card.finding.origin: (card.finding.source, card.source.text()) for card in self.cards(panel)}
        self.assertEqual(by_origin, {"rules": ("rules", "Rules"), "ai": ("quick", "Quick AI check")})
        self.deep(panel)
        ai = next(card for card in self.cards(panel) if card.finding.origin == "ai")
        self.assertEqual((ai.finding.source, ai.source.text()), ("deep", "Deep check"))

    def test_research_and_server_log_findings_say_so(self):
        self.sourced()
        for source, words in (("research", "Research"), ("log", "Server log")):
            self.server.ai_source = source
            panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE))
            panel.ai_button.click()
            ai = next(card for card in self.cards(panel) if card.finding.origin == "ai")
            self.assertEqual(ai.source.text(), words)
            self.assertEqual(panel.result.asked, "quick", "the server's word decides, not what was asked")

    def test_an_unknown_source_shows_no_label(self):
        self.sourced()
        self.server.ai_source = "tea leaves"
        panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE))
        panel.ai_button.click()
        ai = next(card for card in self.cards(panel) if card.finding.origin == "ai")
        self.assertEqual(ai.finding.source, "")
        self.assertTrue(ai.source.isHidden())
        self.assertEqual(ai.source.text(), "")
        self.assertEqual(ai.title.text(), "Dino Storage v2 may not hold some Primal Fear bosses")

    def test_the_servers_times_are_shown(self):
        self.sourced()
        panel = self.doctor()
        self.assertRegex(panel.ran.text(), r"^Rules check " + CLOCK + "$")
        panel.ai_button.click()
        times = dict(panel.result.checks)
        self.assertEqual(sorted(times), ["quick", "rules"])
        self.assertEqual(panel.ran.text(), mods_ai.ran_words(times))
        self.assertRegex(panel.ran.text(), r"^Rules check " + CLOCK + " · Quick check " + CLOCK + "$")
        self.deep(panel)
        self.assertRegex(panel.ran.text(),
                         r"^Rules check " + CLOCK + " · Quick check " + CLOCK + " · Deep check " + CLOCK + "$")
        self.assertFalse(panel.ran.isHidden())
        self.assertEqual(panel.ran.textFormat(), Qt.TextFormat.PlainText)

    def test_the_basis_is_one_small_grey_line(self):
        self.server.doctor_basis = {"mods": 3, "withText": 2, "researched": False, "log": False}
        panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE))
        self.assertFalse(panel.basis.isHidden())
        self.assertEqual(panel.basis.text(), "Read 2 of 3 descriptions · no research · no log")
        self.assertEqual(panel.basis.property("role"), "small")
        self.assertEqual(panel.basis.textFormat(), Qt.TextFormat.PlainText)
        self.server.doctor_basis = {"mods": 3, "withText": 3, "researched": 2, "log": True}
        panel.ai_button.click()
        self.assertEqual(panel.basis.text(), "Read 3 of 3 descriptions · research on 2 mods · server log read")

    def test_not_enough_info_is_grey_and_never_no_known_issues(self):
        self.server.doctor_not_enough = True
        panel = self.doctor(mods=(S_PLUS,))
        self.assertEqual(panel.result.label, "unknown")
        self.assertEqual(panel.result.findings, ())
        group = self.group(panel)
        self.assertTrue(group.not_enough)
        self.assertEqual(group.chip.words, "Not enough info to judge")
        self.assertEqual(group.chip.property("tone"), "neutral")
        self.assertEqual(group.chip.text.property("tone"), "neutral")
        self.assertIn("not a clean result", group.line.text())
        chips = self.chips(panel)
        self.assertEqual([chip.label for chip in chips], ["not_enough_info"])
        self.assertEqual(chips[0].words, "Not enough info to judge  1")
        shown = [child.text() for child in panel.findChildren(QLabel)]
        self.assertFalse([text for text in shown if "No known issues" in text], "nothing green is claimed")
        self.assertFalse([chip for chip in panel.findChildren(mods_doctor.Chip)
                          if chip.property("tone") == "success" and not chip.isHidden()])
        self.assertIn(NOT_ENOUGH_SUMMARY, shown, "the server's own sentence, as plain text")

    def test_unknown_without_that_summary_is_as_before(self):
        real = AiFakeServer.do_mods_doctor

        def unknown(server, body):
            reply = real(server, body)
            reply["label"], reply["summary"] = "unknown", "Steam was slow to answer."
            return reply

        with mock.patch.object(AiFakeServer, "do_mods_doctor", unknown):
            panel = self.doctor(mods=(S_PLUS,))
        self.assertFalse(self.group(panel).not_enough)
        self.assertEqual(self.group(panel).chip.words, "No known issues")

    def test_the_unknown_group_keeps_its_own_words(self):
        card = mods_doctor.GroupCard("unknown", ("123456",), {}, not_enough=True)
        self.addCleanup(card.deleteLater)
        self.assertFalse(card.not_enough)
        self.assertEqual(card.chip.words, "Unknown")


AUTHOR = {"title": "Workshop page", "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=839162288",
          "tier": 1, "quote": "Not compatible with Dino Storage v2. Load Primal Fear first."}


class AuthorServer(SourcedServer):
    """Author statements as rule findings: a documented conflict that turns the other mod off, and "wants to
    load first" with an order fix."""

    def do_mods_doctor(self, body):
        reply = super().do_mods_doctor(body)
        if isinstance(reply, tuple):
            return reply
        ids = [entry["id"] for entry in body["mods"]]
        reply["findings"] = [item for item in reply["findings"] if item["fix"]["kind"] != "reorder"]
        if PRIMAL.id in ids and STORAGE.id in ids:
            reply["findings"].append({
                "label": "documented_conflict", "origin": "rules", "source": "rules",
                "modIds": [PRIMAL.id, STORAGE.id],
                "title": "Primal Fear’s author says it clashes with Dino Storage v2",
                "detail": "", "fix": {"kind": "disable", "modIds": [STORAGE.id]}, "sources": [AUTHOR]})
        if PRIMAL.id in ids and ids[0] != PRIMAL.id:
            reply["findings"].append({
                "label": "likely_issue", "origin": "rules", "source": "rules", "modIds": [PRIMAL.id],
                "title": "Primal Fear wants to load first", "detail": "",
                "fix": {"kind": "reorder", "modIds": [PRIMAL.id] + [i for i in ids if i != PRIMAL.id]},
                "sources": [AUTHOR]})
        return reply


class AuthorStatements(DoctorTestCase):
    def setUp(self):
        super().setUp()
        self.server = AuthorServer(friends={"friend"})
        self.api = mods_api.ModsApi(self.server.post)

    def card(self, panel, kind):
        return next(card for card in panel.cards if isinstance(card, mods_doctor.FindingCard)
                    and card.finding.fix is not None and card.finding.fix.kind == kind)

    def test_a_documented_conflict_keeps_its_label_and_quote_and_turns_the_other_mod_off(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE))
        card = self.card(panel, "disable")
        self.assertEqual(card.chip.words, "Documented conflict", "a rule finding with a quote keeps its label")
        self.assertEqual(card.source.text(), "Rules")
        self.assertEqual(card.sources.quotes[0].text(), f"“{AUTHOR['quote']}”")
        self.assertEqual(card.sources.quotes[0].textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(card.fix.text(), "Turn off for now…")
        self.assertEqual(card.finding.fix.mod_ids, (STORAGE.id,))
        self.assertIsNone(card.show_row)

    def test_wants_to_load_first_is_an_order_fix_that_moves_nothing_until_pressed(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE))
        card = self.card(panel, "reorder")
        self.assertEqual(card.chip.words, "Likely issue")
        self.assertEqual(card.fix.text(), "Fix the order…")
        with mock.patch.object(mods_doctor.FixDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            card.fix.click()
        self.assertEqual([entry.id for entry in panel.subject.mods], [S_PLUS.id, PRIMAL.id, STORAGE.id])
        with mock.patch.object(mods_doctor.FixDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            card.fix.click()
        self.assertEqual([entry.id for entry in panel.subject.mods], [PRIMAL.id, S_PLUS.id, STORAGE.id])

    def test_a_subject_without_a_list_page_offers_no_show_in_list(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE))
        self.assertIsNone(self.card(panel, "reorder").show_row)


class ShowInList(Boards):
    """The order fix from a list's own Check list: Show in list goes back to the list at that mod's row."""

    def finding(self):
        return Finding("likely_issue", "rules", (PRIMAL.id,), "Primal Fear wants to load first", "",
                       Fix("reorder", (PRIMAL.id, S_PLUS.id)), (), "rules")

    def test_the_row_is_lit_for_a_moment_and_nothing_moves(self):
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL))
        back = []
        subject = mods_doctor.ListSubject(self.api, screen.full, screen=screen, back=lambda: back.append(True))
        self.assertTrue(subject.shows_rows)
        card = mods_doctor.FindingCard(self.finding(), {}, lambda f: None,
                                       on_show=lambda f: subject.show_row(f.fix.mod_ids[0]))
        self.addCleanup(card.deleteLater)
        self.assertEqual(card.show_row.text(), "Show in list")
        self.assertEqual(card.show_row.focusPolicy(), Qt.FocusPolicy.NoFocus)
        before = [entry.id for entry in screen.draft]
        timers = []
        with mock.patch.object(mods_list.QTimer, "singleShot", lambda ms, owner, run: timers.append((ms, run))):
            card.show_row.click()
        self.assertEqual(back, [True], "back to the list's page")
        row, other = screen.rows[PRIMAL.id], screen.rows[S_PLUS.id]
        self.assertTrue(row.property("lit"))
        self.assertIn("QFrame#modRow", row.styleSheet(), "only the row's own frame is lit")
        self.assertFalse(other.property("lit"))
        self.assertEqual([entry.id for entry in screen.draft], before, "nothing moved")
        self.assertFalse(screen.dirty())
        self.assertEqual(sorted(ms for ms, _run in timers), [0, mods_list.HIGHLIGHT_MS])
        for _ms, run in timers:
            run()
        self.assertFalse(row.property("lit"), "brief")
        self.assertEqual(row.styleSheet(), "")

    def test_a_mod_that_is_not_in_the_list_lights_nothing(self):
        made, screen = self.open_mine(mods=(S_PLUS,))
        self.assertFalse(screen.highlight_row(PRIMAL.id))
        self.assertFalse(mods_doctor.ListSubject(self.api, screen.full).shows_rows)
        self.assertFalse(mods_doctor.ListSubject(self.api, screen.full).show_row(S_PLUS.id))

    def test_check_list_hands_the_doctor_the_lists_own_screen(self):
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL))
        shown = []
        self.view.ai = mock.MagicMock(api=self.api)
        self.view.ai.show.side_effect = lambda panel, name: shown.append(panel)
        with mock.patch.object(mods_doctor, "read_later", lambda owner, key, work, done: done(work())):
            tool = mods_page.check_tool(screen)
            self.addCleanup(tool.deleteLater)
            tool.click()
        subject = shown[0].subject
        self.assertIs(subject.screen, screen)
        self.assertIs(subject.back, self.view.ai.close)
        shown[0].deleteLater()


class Safe(unittest.TestCase):
    def test_other_peoples_text_stays_plain(self):
        source = Source.read(dict(WIKI, title=MARKUP, quote=MARKUP))
        finding = Finding("possible_issue", "ai", (PRIMAL.id,), MARKUP, MARKUP, Fix("reorder", (PRIMAL.id,)),
                          (source,), "deep")
        card = mods_doctor.FindingCard(finding, {PRIMAL.id: MARKUP}, lambda f: None, asked="deep",
                                       on_show=lambda f: None)
        group = mods_doctor.GroupCard("no_known_issues", (PRIMAL.id,), {PRIMAL.id: MARKUP}, not_enough=True)
        for widget in (card, group):
            self.addCleanup(widget.deleteLater)
            labels = widget.findChildren(QLabel)
            self.assertTrue(labels)
            for child in labels:
                if child.text():
                    self.assertEqual(child.textFormat(), Qt.TextFormat.PlainText, child.text())
        self.assertEqual(card.source.text(), "Deep check")

    def test_the_new_words_say_no_we(self):
        basis = mods_ai.basis_words(Basis(16, 14, 3, True)) + mods_ai.basis_words(Basis(16, 14, False, False))
        words = [mods_ai.NOT_ENOUGH, mods_ai.NOT_ENOUGH_LINE, basis, mods_builder.NO_ANSWER,
                 mods_builder.NOT_RESEARCHED, *mods_ai.CHECK_WORDS.values(),
                 *(text for _key, text in mods_ai.RAN_WORDS)]
        for text in words:
            self.assertIsNone(re.search(r"\b(we|us|our)\b", text, re.I), text)

    def test_the_new_lines_fit_a_narrow_and_a_wide_panel(self):
        source = Source.read(WIKI)
        finding = Finding("likely_issue", "rules", (PRIMAL.id, STORAGE.id), "Primal Fear wants to load first",
                          "Its author says so on the Workshop page.", Fix("reorder", (PRIMAL.id, STORAGE.id)),
                          (source,), "research")
        for width in (520, 1000, 3000):
            card = mods_doctor.FindingCard(finding, {}, lambda f: None, on_show=lambda f: None)
            group = mods_doctor.GroupCard("no_known_issues", (S_PLUS.id, PRIMAL.id), {}, not_enough=True)
            for widget in (card, group):
                widget.resize(width, 600)
                widget.show()
                for _ in range(3):
                    APP.processEvents()
                widget.resize(width, max(widget.sizeHint().height(), widget.heightForWidth(width)))
                for _ in range(3):
                    APP.processEvents()
                self.assertEqual(layout_fit.problems(widget), [], f"{type(widget).__name__} at {width}")
                widget.hide()
                widget.deleteLater()


class BuilderAnswers(BuilderTestCase):
    def count(self, panel):
        return len(panel.findChildren(mods_builder.Bubble))

    def started(self):
        self.server.conversations.clear()   # each of these is its own day: never the three-packs limit
        self.server.used["build"] = 0
        self.allowance = mods_ai.Allowance()
        panel = self.builder()
        before = len(self.builds())
        panel.start_button.click()
        self.assertEqual(len(self.builds()), before + 1)
        return panel

    def test_a_server_error_keeps_the_chat_and_offers_try_again(self):
        panel = self.started()
        before, builds = self.count(panel), len(self.builds())
        self.server.fail["mods/build"] = (500, {"error": "server_error"})
        panel.input.setText("Add more dinos")
        panel.send_button.click()
        self.assertEqual(self.count(panel), before + 1, "the player's message stays, and no answer is made up")
        self.assertFalse(panel.failed_row.isHidden())
        self.assertEqual(panel.failed_line.text(), "The Builder couldn’t answer. Try again.")
        self.assertEqual(panel.failed_line.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(panel.retry_button.text(), "Try again")
        self.assertEqual(panel.retry_button.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertIsNotNone(panel.pack, "the pack so far stays")
        turns = panel.conversation.turns
        panel.retry_button.click()
        self.assertEqual(len(self.builds()), builds + 2, "the failed call and the retry")
        self.assertEqual(self.builds()[-1]["message"], "Add more dinos", "the same message once more")
        self.assertTrue(panel.failed_row.isHidden())
        self.assertEqual(self.count(panel), before + 2, "its answer joins; the message isn't written twice")
        self.assertEqual(panel.conversation.turns, turns + 1)

    def test_a_dropped_answer_is_the_same_failure(self):
        for dropped in ({"reply": "", "questions": [], "warnings": [], "pack": None, "left": 5},
                        {"reply": "   ", "pack": None}, {"reply": None, "pack": None}, {"pack": {"name": "x"}},
                        {}):
            panel = self.started()
            before = self.count(panel)
            history = list(panel.conversation.history)
            self.server.fail["mods/build"] = (200, dropped)
            panel.input.setText("Make it harder")
            panel.send_button.click()
            self.assertFalse(panel.failed_row.isHidden(), dropped)
            self.assertEqual(panel.failed_line.text(), mods_builder.NO_ANSWER)
            self.assertEqual(self.count(panel), before + 1)
            self.assertEqual(list(panel.conversation.history), history, "nothing joined the conversation")
            self.assertEqual(panel.input.text(), "", "the message is in the chat, not back in the box")

    def test_a_failed_first_answer_keeps_the_message_too(self):
        panel = self.builder()
        self.server.fail["mods/build"] = (500, {"error": "server_error"})
        panel.start_button.click()
        self.assertFalse(panel.failed_row.isHidden())
        shown = self.count(panel)
        self.assertGreaterEqual(shown, 1)
        self.assertIsNone(panel.pack)
        panel.retry_button.click()
        self.assertTrue(panel.failed_row.isHidden())
        self.assertIsNotNone(panel.pack)
        self.assertEqual(self.count(panel), shown + 1, "the answer joins; the first message isn't written twice")

    def test_start_over_clears_the_failure(self):
        panel = self.started()
        self.server.fail["mods/build"] = (500, {"error": "server_error"})
        panel.input.setText("Add more dinos")
        panel.send_button.click()
        panel.start_over()
        self.assertTrue(panel.failed_row.isHidden())
        self.assertFalse(panel.try_again())

    def test_no_network_still_puts_the_message_back_in_the_box(self):
        panel = self.started()
        with mock.patch.object(self.api, "build", side_effect=mods_api.ModsError("network")):
            panel.input.setText("Add more dinos")
            panel.send_button.click()
        self.assertTrue(panel.failed_row.isHidden())
        self.assertEqual(panel.input.text(), "Add more dinos")

    def test_a_pack_with_a_list_of_mods_not_researched_says_so(self):
        panel = self.started()
        self.assertEqual(panel.pack_note.text(), "Not researched")
        self.assertFalse(panel.pack_note.isHidden())
        self.assertEqual(panel.pack_note.property("role"), "small")

    def test_not_researched_true_says_so_too(self):
        with self.patched(lambda reply: reply.update(research={"done": [], "notResearched": True})):
            panel = self.started()
        self.assertFalse(panel.pack_note.isHidden())
        from tests.fake_mods_server import FakeModsServer
        plain = FakeModsServer()
        plain.build_none_researched = True   # the shared fake's own switch for it
        reply = mods_api.ModsApi(plain.post).build(mods_api.Conversation(), "hi", brief={})
        self.assertTrue(reply.none_researched)
        self.assertEqual(reply.not_researched, ())
        self.assertFalse(mods_api.ModsApi(FakeModsServer().post).build(mods_api.Conversation(), "hi",
                                                                      brief={}).none_researched)

    def patched(self, change):
        kind = type(self.server)
        real = kind.do_mods_build

        def route(server, body):
            reply = real(server, body)
            if isinstance(reply, dict):
                change(reply)
            return reply

        return mock.patch.object(kind, "do_mods_build", route)

    def test_a_researched_pack_has_no_note(self):
        for value in ([], None, "no", 0, {}, False):
            with self.patched(lambda reply, value=value: reply.update(
                    research={"done": ["731604991"], "notResearched": value})):
                self.assertTrue(self.started().pack_note.isHidden(), value)
        with self.patched(lambda reply: reply.pop("research")):
            self.assertTrue(self.started().pack_note.isHidden(), "an older server")

    def test_the_pack_may_carry_the_note_itself(self):
        def inside(reply):
            reply.pop("research", None)
            reply["pack"]["research"] = {"notResearched": True}

        with self.patched(inside):
            self.assertFalse(self.started().pack_note.isHidden())



class OriginWords(unittest.TestCase):
    """An AI finding asks to check its sources only when sources came with it (web 4f3e860)."""

    def words(self, finding):
        card = mods_doctor.FindingCard(finding, {}, lambda f: None)
        self.addCleanup(card.deleteLater)
        return [child.text() for child in card.findChildren(QLabel)]

    def test_no_sources_no_check_its_sources(self):
        texts = self.words(Finding.read(finding_doc(sources=[])))
        self.assertIn(mods_doctor.AI_ORIGIN_BARE, texts)
        self.assertNotIn(mods_doctor.AI_ORIGIN, texts)

    def test_with_sources_it_asks_to_check_them(self):
        from dataclasses import replace
        page = "https://steamcommunity.com/sharedfiles/filedetails/?id=839162288"
        finding = replace(Finding.read(finding_doc()), sources=(Source("Workshop page", page, 1, "a"),))
        self.assertIn(mods_doctor.AI_ORIGIN, self.words(finding))

if __name__ == "__main__":
    unittest.main()
