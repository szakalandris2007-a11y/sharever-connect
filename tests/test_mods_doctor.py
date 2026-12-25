"""Mod Doctor's screen against the local fake of sharever.app: the free rules check first, AI only on a press
with its cost on screen, the six labels as icon + word + tone, and fixes that preview before they change a list
or a world's Mods tab. Nothing real is called."""

import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication, QDialog

from sharever_connect import ark_profiles as profiles
from sharever_connect import mods_ai, mods_api
from sharever_connect.components import apply_theme
from sharever_connect.mods_api import ModEntry
from sharever_connect.views import mods_doctor
from tests.fake_mods_server import FakeModsServer

APP = QApplication.instance() or QApplication([])
HERE = Path(__file__).resolve().parent
PRIMAL = ModEntry("839162288", "Primal Fear")
ETERNAL = ModEntry("893735676", "ARK Eternal")
S_PLUS = ModEntry("731604991", "Structures Plus (S+)")
SPY = ModEntry("1404697612", "Awesome Spyglass!")
STORAGE = ModEntry("1609138312", "Dino Storage v2")
WIKI = {"title": "ARK wiki", "url": "https://ark.wiki.gg/wiki/Mod:Primal_Fear", "tier": 3,
        "quote": "Server settings are read from the INI the first time the mod runs."}


def now(owner, key, work, done):
    done(work())


class AiFakeServer(FakeModsServer):
    """The fake with what a real AI answer adds (contract-mods.ts): AI findings with sources, an order fix and a
    turn-off fix. Test-only; the shared fake stays as part A keeps it."""

    def do_mods_doctor(self, body):
        reply = super().do_mods_doctor(body)
        if isinstance(reply, tuple) or reply["ai"] != "used":
            return reply
        ids = [entry["id"] for entry in body["mods"]]
        if "1609138312" in ids and "839162288" in ids:
            reply["findings"].append({"label": "likely_issue", "origin": "ai", "modIds": ["1609138312", "839162288"],
                                      "title": "Dino Storage v2 may not hold some Primal Fear bosses",
                                      "detail": "Three separate reports describe the same thing.",
                                      "fix": {"kind": "disable", "modIds": ["1609138312"]}, "sources": [WIKI]})
        if "731604991" in ids and "839162288" in ids and ids.index("731604991") < ids.index("839162288"):
            order = [mod_id for mod_id in ids if mod_id != "839162288"]
            order.insert(order.index("731604991"), "839162288")
            reply["findings"].append({"label": "documented_conflict", "origin": "rules",
                                      "modIds": ["839162288", "731604991"], "title": "Primal Fear should load first",
                                      "detail": "", "fix": {"kind": "reorder", "modIds": order,
                                                            "order": order},
                                      "sources": []})
        reply["label"] = min((item["label"] for item in reply["findings"]), key=mods_api.LABELS.index,
                             default="no_known_issues")
        return reply


class DoctorTestCase(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        for target in (mods_doctor,):
            patcher = mock.patch.object(target, "read_later", now)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = AiFakeServer(friends={"friend"})
        self.server.names["friend"] = "Bence"
        self.api = mods_api.ModsApi(self.server.post)
        self.allowance = mods_ai.Allowance()
        self.toasts = []

    def doctor(self, mods=(S_PLUS, PRIMAL, STORAGE), mine=True):
        made = self.api.save(name="Ragnarok Primal Fear", mods=list(mods))
        if not mine:
            code, _ = self.api.share(made.id)
            self.server.lists[made.id]["owner"] = "friend"
            self.api.follow(share_code=code)
            made = self.api.get(made.id)
        self.subject = mods_doctor.ListSubject(self.api, made)
        panel = mods_doctor.DoctorPanel(self.subject, self.api, lambda t, b="": self.toasts.append((t, b)),
                                        allowance=self.allowance)
        panel.resize(1000, 900)
        self.addCleanup(panel.deleteLater)
        return panel

    def doctor_calls(self):
        return [body for path, body in self.server.calls if path == "mods/doctor"]


class RulesFirstTests(DoctorTestCase):
    def test_opening_runs_the_free_rules_check_and_nothing_else(self):
        panel = self.doctor()
        calls = self.doctor_calls()
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0]["ai"], False)
        self.assertEqual(self.server.used["doctor"], 0, "the rules check spends nothing")
        self.assertIn("rules ran", panel.meta.text())
        self.assertIn("Rules checks are free", panel.cost.text())
        self.assertIn("Uses 1 of today’s AI checks", panel.cost.text(), "the cost is said before any AI runs")

    def test_a_missing_required_mod_is_a_verified_issue_with_a_fix(self):
        panel = self.doctor(mods=(PRIMAL, S_PLUS))
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        self.assertEqual(card.chip.words, "Verified issue")
        self.assertEqual(card.chip.property("tone"), "error")
        self.assertEqual(card.fix.text(), "Add what is missing…")
        words = [panel.chips.itemAt(i).widget().words for i in range(panel.chips.count())]
        self.assertEqual(words, ["Verified issue  1", "No known issues  1 of 2 mods"])

    def test_clean_and_unknown_mods_are_grouped(self):
        panel = self.doctor(mods=(S_PLUS, SPY))
        groups = [c for c in panel.cards if isinstance(c, mods_doctor.GroupCard)]
        self.assertEqual([g.label for g in groups], ["no_known_issues"])

    def test_an_empty_list_asks_nothing(self):
        subject = SimpleNamespace(name="Empty", mods=(), map_id=None, where="list", can_edit=True, blocked="")
        panel = mods_doctor.DoctorPanel(subject, self.api, allowance=self.allowance)
        self.assertEqual(self.doctor_calls(), [])
        self.assertEqual(panel.status.text(), mods_doctor.NO_MODS)
        self.assertFalse(panel.ai_button.isEnabled())


class SmallScreenTests(DoctorTestCase):
    def test_many_findings_have_one_scroll_bar(self):
        from PySide6.QtCore import QRect
        from sharever_connect.components import Dialog
        mods = tuple(ModEntry(str(9_000_000 + n), f"Mod number {n}") for n in range(8))   # none is on Steam
        subject = SimpleNamespace(name="Trio", mods=mods, map_id=None, where="list", can_edit=True, blocked="")
        self.size = (1920, 1032)
        place = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, *self.size), devicePixelRatio=lambda: 1.0)
        self.enterContext(mock.patch.object(Dialog, "screen", lambda dialog: place, create=True))
        dialog = mods_doctor.DoctorDialog(None, subject, self.api)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        dialog.show()
        self.assertGreaterEqual(len(dialog.panel.cards), 8)
        for self.size in ((1920, 1032), (1092, 566), (1920, 1032), (960, 516)):
            for _ in range(4):
                APP.processEvents()
            dialog.fit()
            self.assertIsNone(dialog.scroller, f"{self.size}: the dialog scrolls and the panel in it too")
            self.assertLessEqual(dialog.height(), self.size[1])


class AiOnPressTests(DoctorTestCase):
    def test_check_with_ai_runs_once_per_press_and_shows_what_is_left(self):
        panel = self.doctor()
        panel.ai_button.click()
        calls = self.doctor_calls()
        self.assertEqual([call["ai"] for call in calls], [False, True])
        self.assertIs(calls[1]["deep"], False)
        self.assertIn("19 AI checks left today", panel.cost.text())
        self.assertIn("AI checked", panel.meta.text())
        ai_cards = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard) and c.finding.origin == "ai"]
        self.assertEqual(len(ai_cards), 1)
        card = ai_cards[0]
        self.assertEqual(card.chip.words, "Likely issue")
        self.assertEqual(card.sources.links[0].text(), "ARK wiki · ark.wiki.gg")
        self.assertEqual(card.fix.text(), "Turn off for now…")

    def test_when_the_allowance_is_used_up_the_button_turns_off_and_says_why(self):
        panel = self.doctor()
        self.server.used["doctor"] = mods_api_limit("doctor")
        panel.ai_button.click()
        self.assertFalse(panel.ai_button.isEnabled())
        self.assertIn("No AI checks left today", panel.notice.text())
        self.assertIn("No AI checks left today", panel.cost.text())
        count = len(self.doctor_calls())
        panel.check_ai()
        self.assertEqual(len(self.doctor_calls()), count, "nothing more is asked once none are left")

    def test_a_429_daily_limit_says_when_more_come(self):
        panel = self.doctor()
        self.server.fail["mods/doctor"] = (429, {"error": "daily_limit", "retryAfterSec": 7200, "limit": 5})
        panel.ai_button.click()
        self.assertIn("No AI checks left today · more in about 2 h", panel.cost.text())

    def test_deep_check_asks_first_and_runs_only_when_confirmed(self):
        panel = self.doctor()
        with mock.patch.object(mods_doctor.DeepDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            panel.deep_button.click()
        self.assertEqual(len(self.doctor_calls()), 1)
        with mock.patch.object(mods_doctor.DeepDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.deep_button.click()
        call = self.doctor_calls()[-1]
        self.assertEqual((call["ai"], call["deep"]), (True, True))

    def test_at_the_monthly_cap_the_ai_buttons_say_one_paused_line(self):
        panel = self.doctor()
        self.server.monthly_cap = True
        panel.ai_button.click()
        self.assertEqual(self.doctor_calls()[-1]["ai"], True)
        self.assertFalse(panel.ai_button.isEnabled())
        self.assertFalse(panel.deep_button.isEnabled())
        self.assertEqual(panel.cost.text(), "Rules checks are free · AI is paused. Everything else works.")
        self.assertFalse(panel.notice.isVisibleTo(panel), "said once, under the buttons")
        self.assertNotIn("isn’t available", panel.cost.text())
        self.assertTrue(any(isinstance(c, mods_doctor.FindingCard) for c in panel.cards) or panel.result is not None,
                        "the rules check is still shown")
        count = len(self.doctor_calls())
        self.assertFalse(panel.check_ai())
        self.assertEqual(len(self.doctor_calls()), count)

    def test_a_monthly_limit_answer_carries_its_date(self):
        panel = self.doctor()
        self.server.monthly_cap = True
        self.server.resumes_at = "2027-01-01"   # sent once website commit 1dfd410 is published
        with mock.patch.object(mods_doctor.DeepDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.deep_button.click()           # a deep check at the cap answers the same 200
        self.assertEqual(self.doctor_calls()[-1]["deep"], True)
        self.assertEqual(panel.cost.text(), "Rules checks are free · AI is paused until 1 January. "
                                            "Everything else works.")
        self.assertIn("AI is paused until 1 January. Everything else works.", panel.cost.text())

    def test_an_ai_finding_without_a_quote_shows_as_a_possible_issue(self):
        reply = self.server.do_mods_doctor
        def unquoted(body):
            doc = reply(body)
            for item in doc.get("findings", []):
                item["sources"] = [dict(source, quote="") for source in item.get("sources", [])]
            return doc
        self.server.do_mods_doctor = unquoted
        panel = self.doctor()
        panel.ai_button.click()
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard) and c.finding.origin == "ai"]
        self.assertEqual(card.chip.words, "Possible issue")
        self.assertEqual(card.sources.quotes, [])

    def test_an_ai_findings_quote_sits_under_its_source(self):
        panel = self.doctor()
        panel.ai_button.click()
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard) and c.finding.origin == "ai"]
        self.assertEqual(card.chip.words, "Likely issue")
        link, quote = card.sources.links[0], card.sources.quotes[0]
        self.assertEqual(quote.text(), f"“{WIKI['quote']}”")
        self.assertIs(link.parentWidget(), quote.parentWidget(), "each quote sits with its own source")
        layout = link.parentWidget().layout()
        self.assertLess(layout.indexOf(link), layout.indexOf(quote))

    def test_a_long_source_wraps_and_a_press_on_any_line_of_it_opens_it(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from sharever_connect.mods_api import Source
        sources = mods_doctor.Sources([Source("Which mods load above Primal Fear & why " * 5, WIKI["url"], 3, "")])
        self.addCleanup(sources.deleteLater)
        link, = sources.links
        self.assertLess(sources.minimumSizeHint().width(), 320, "it never makes its page wider than the window")
        sources.resize(320, sources.heightForWidth(320))
        sources.show()
        APP.processEvents()
        self.assertGreater(link.height(), 3 * link.words.fontMetrics().height())
        self.assertLessEqual(link.geometry().right(), sources.width())
        with mock.patch.object(mods_doctor, "open_source") as opened:
            for at in (link.words.geometry().topLeft() + QPoint(4, 4), QPoint(60, link.height() - 8), QPoint(6, 8)):
                QTest.mouseClick(link, Qt.MouseButton.LeftButton, pos=at)
                self.assertIs(link.childAt(at), None, "the words let the press through")
        self.assertEqual([call.args for call in opened.call_args_list], [(WIKI["url"],)] * 3)
        sources.hide()

    def test_sources_show_each_address_once_with_even_gaps(self):
        from sharever_connect import mods_api
        from sharever_connect.mods_api import Source
        page = "https://steamcommunity.com/sharedfiles/filedetails/?id=839162288"
        sources = mods_doctor.Sources([Source(None, page, 1, "a"), Source("Workshop page", page, 1, "b"),
                                       Source("ARK wiki", WIKI["url"], 3, ""), Source(None, WIKI["url"], 3, "c")])
        self.assertEqual([link.text() for link in sources.links],
                         ["Workshop page · steamcommunity.com", "ARK wiki · ark.wiki.gg"])
        self.assertEqual([quote.text() for quote in sources.quotes], ["“a”"])
        layout = sources.layout()
        self.assertEqual((layout.count(), layout.spacing()), (2, 8))
        self.assertEqual([layout.itemAt(i).widget().layout().spacing() for i in range(2)], [2, 2])
        doc = {"label": "likely_issue", "origin": "ai", "modIds": ["839162288"], "title": "T", "detail": "", "fix": None,
               "sources": [{"url": page, "tier": 1, "quote": "x"}, {"url": page, "tier": 1, "quote": "y"}]}
        self.assertEqual(len(mods_api.Finding.read(doc).sources), 1, "the same address once")

    def test_a_deep_checks_left_counts_deep_checks(self):
        panel = self.doctor()
        self.server.used["deep"] = mods_api_limit("deep") - 1   # the fake allows three deep checks a day
        with mock.patch.object(mods_doctor.DeepDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.deep_button.click()
        self.assertEqual(self.allowance.quota("deep").left, 0)
        self.assertIsNone(self.allowance.quota("ai").left, "a deep check says nothing about AI checks")
        self.assertFalse(panel.deep_button.isEnabled())

    def test_todays_uses_come_from_mods_limits_when_the_server_has_it(self):
        self.server.limits_live = True
        self.server.used["doctor"] = 18
        panel = self.doctor()
        self.assertIs(self.allowance.limits_live, True)
        self.assertIn("2 of 20 AI checks left today", panel.cost.text())   # before any AI use, and free
        self.assertEqual([path for path, _ in self.server.calls if path.startswith("mods/")],
                         ["mods/limits", "mods/doctor"])
        self.assertIs(self.doctor_calls()[0]["ai"], False)

    def test_a_server_without_mods_limits_is_asked_once(self):
        self.doctor()
        self.doctor()
        self.assertEqual([path for path, _ in self.server.calls].count("mods/limits"), 1)
        self.assertIs(self.allowance.limits_live, False)

    def test_a_server_log_is_shown_cleaned_and_goes_only_with_an_ai_check(self):
        panel = self.doctor()
        dialog = mods_doctor.LogDialog(panel, "")
        dialog.paste.setPlainText("[21:40:12] Mod 1999447172: file missing C:\\Users\\Bence\\x.mod\n"
                                  "[21:40:13] Bence joined this ARK!\n[21:40:14] Shutting down")
        self.assertNotIn("Bence", dialog.preview.toPlainText())
        self.assertIn("line about players left out", dialog.size_label.text())
        self.assertIn("of 8 KB", dialog.size_label.text())
        with mock.patch.object(mods_doctor.LogDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
                mock.patch.object(mods_doctor, "LogDialog", side_effect=lambda parent, text: dialog):
            panel.add_log()
        self.assertTrue(panel.log_button.text().startswith("Server log · "))
        panel.check_rules()
        self.assertNotIn("log", self.doctor_calls()[-1], "a rules check never carries the log")
        panel.ai_button.click()
        self.assertIn("Shutting down", self.doctor_calls()[-1]["log"])
        self.assertEqual(panel.server_log, "", "sent once")

    def test_failures_are_calm_lines(self):
        self.server.offline = True
        panel = self.doctor_offline()
        self.assertEqual(panel.status.text(), mods_doctor.ERRORS["network"])
        self.assertTrue(panel.retry.isVisibleTo(panel))
        self.server.offline = False
        panel.retry.click()
        self.assertFalse(panel.status.isVisibleTo(panel))
        self.server.fail["mods/doctor"] = (404, {"error": "not_found"})
        panel.check_rules()
        self.assertEqual(panel.status.text(), mods_doctor.NOT_LIVE)

    def doctor_offline(self):
        made_mods = (S_PLUS,)
        subject = SimpleNamespace(name="Offline", mods=made_mods, map_id=None, where="list", can_edit=True, blocked="")
        panel = mods_doctor.DoctorPanel(subject, self.api, allowance=self.allowance)
        panel.resize(900, 700)
        return panel


def mods_api_limit(key):
    from tests.fake_mods_server import LIMITS
    return LIMITS[key]


class FixTests(DoctorTestCase):
    def accept(self, value=QDialog.DialogCode.Accepted):
        return mock.patch.object(mods_doctor.FixDialog, "exec", return_value=value)

    def test_add_what_is_missing_saves_the_list_at_its_revision_and_checks_again(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        with self.accept():
            card.fix.click()
        save = [body for path, body in self.server.calls if path == "modlists/save"][-1]
        self.assertEqual(save["expectedRevision"], 1)
        self.assertEqual([m["id"] for m in save["mods"]], ["731604991", "893735676", "839162288"])
        self.assertEqual(self.toasts[-1], ("Add", "Saved to the list."))
        self.assertIs(self.doctor_calls()[-1]["ai"], False, "the check after a fix is the free one")
        self.assertFalse(any(isinstance(c, mods_doctor.FindingCard) for c in panel.cards))

    def test_an_add_fix_looks_the_mod_up_on_steam_and_shows_steams_title(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec",
                               lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
            card.fix.click()
        lookups = [body for path, body in self.server.calls if path == "mods/lookup"]
        self.assertEqual(lookups, [{"gameId": "ark_se", "ids": ["893735676"]}])
        self.assertTrue(seen[0].confirm_button.isEnabled())
        self.assertIn("ARK Eternal is added", seen[0].plan.rows[0][1])
        save = [body for path, body in self.server.calls if path == "modlists/save"][-1]
        self.assertIn({"id": "893735676", "label": "ARK Eternal", "enabled": True}, save["mods"])

    def test_an_add_fix_steam_doesnt_know_keeps_add_off_and_changes_nothing(self):
        self.server.steam_gone.add("893735676")   # the fake lookup answers: not found
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        saves = sum(1 for path, _ in self.server.calls if path == "modlists/save")
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec",
                               lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
            card.fix.click()
        dialog, = seen
        self.assertEqual(dialog.confirm_button.text(), "Add")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.reason.text(),
                         "Steam doesn’t know Workshop mod 893735676 as an ARK mod, so it can’t be added.")
        self.assertEqual(sum(1 for path, _ in self.server.calls if path == "modlists/save"), saves, "nothing applied")
        self.assertEqual([e.id for e in self.subject.item.mods], ["731604991", "839162288"])

    def test_an_add_fix_that_couldnt_be_checked_adds_nothing(self):
        for setup in ("lookup_live", "offline"):
            with self.subTest(setup):
                self.server = AiFakeServer()
                self.api = mods_api.ModsApi(self.server.post)
                panel = self.doctor(mods=(S_PLUS, PRIMAL))
                setattr(self.server, setup, setup == "offline")
                card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
                seen = []
                with mock.patch.object(mods_doctor.FixDialog, "exec",
                                       lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
                    card.fix.click()
                self.assertFalse(seen[0].confirm_button.isEnabled())
                self.assertEqual(seen[0].reason.text(), mods_ai.NOT_CHECKED)
                self.assertEqual([path for path, _ in self.server.calls].count("modlists/save"), 1, "only the setup's")

    def test_a_shared_list_stays_shared_after_a_fix(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        self.api.share(self.subject.item.id)
        self.subject.item = self.api.get(self.subject.item.id)
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        with self.accept():
            card.fix.click()
        self.assertEqual(self.server.lists[self.subject.item.id]["visibility"], "link")

    def test_cancel_changes_nothing(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        saves = sum(1 for path, _ in self.server.calls if path == "modlists/save")
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        with self.accept(QDialog.DialogCode.Rejected):
            card.fix.click()
        self.assertEqual(sum(1 for path, _ in self.server.calls if path == "modlists/save"), saves)

    def test_someone_elses_list_is_never_changed(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL), mine=False)
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec",
                               lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
            card.fix.click()
        self.assertEqual(seen[0].detail.text(), mods_doctor.ListSubject.blocked)
        self.assertEqual([path for path, _ in self.server.calls].count("modlists/save"), 1, "only the setup's")

    def test_a_list_changed_meanwhile_is_reloaded_and_nothing_is_saved_over_it(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL))
        stored = self.server.lists[self.subject.item.id]
        stored["revision"] += 1
        stored["history"][stored["revision"]] = {"description": "", "mods": stored["mods"], "settings": None}
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        with self.accept():
            card.fix.click()
        self.assertEqual(self.toasts[-1][0], "Nothing was changed")
        self.assertIn("changed meanwhile", self.toasts[-1][1])
        self.assertEqual(self.subject.item.revision, 2)

    def test_fix_the_order_previews_now_and_after(self):
        panel = self.doctor(mods=(S_PLUS, PRIMAL, ETERNAL))
        panel.ai_button.click()
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard) and c.finding.fix.kind == "reorder"]
        self.assertEqual(card.fix.text(), "Fix the order…")
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec",
                               lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
            card.fix.click()
        self.assertEqual(seen[0].plan.before[0].id, "731604991")
        self.assertEqual(seen[0].plan.after[0].id, "839162288")
        save = [body for path, body in self.server.calls if path == "modlists/save"][-1]
        self.assertEqual([m["id"] for m in save["mods"]], ["839162288", "731604991", "893735676"])

    def damaged(self, panel, mod_id="55555", title="Damaged mod"):
        """A "Download again" finding for a mod Steam still has (its files on a PC are damaged)."""
        result = mods_api.DoctorResult("2026-12-22T10:00:00Z", "skipped", None, "verified_issue", None, (
            mods_api.Finding("verified_issue", "rules", (mod_id,), "Files are damaged", "",
                             mods_api.Fix("redownload", (mod_id,)), ()),),
            (mods_api.ModFacts(mod_id, title, True, True, False, None, ()),), None)
        panel.answered(tuple(panel.mods), False, False, result, None)

    def test_download_again_only_says_how_and_changes_nothing(self):
        panel = self.doctor(mods=(ModEntry("55555", "Damaged mod"),))
        self.damaged(panel)
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        self.assertIsNone(card.fix, "Connect can't do it, so it has no button")
        self.assertEqual(card.note.text(), mods_ai.GET_AGAIN)
        self.assertNotIn("modlists/save", [path for path, _ in self.server.calls[1:]])

    def test_a_mod_not_on_steam_is_never_downloaded_again_only_removed(self):
        panel = self.doctor(mods=(ModEntry("55555", "Gone mod"), S_PLUS))
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard) and c.finding.mod_ids == ("55555",)]
        self.assertEqual(card.finding.title, "Not found on Steam")
        self.assertEqual(card.fix.text(), "Remove from list…")
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec",
                               lambda dialog: seen.append(dialog) or QDialog.DialogCode.Accepted):
            card.fix.click()
        self.assertEqual(seen[0].plan.confirm, "Remove")
        self.assertIn("Steam doesn’t have it any more", dict(seen[0].plan.rows)["What changes"])
        save = [body for path, body in self.server.calls if path == "modlists/save"][-1]
        self.assertEqual([m["id"] for m in save["mods"]], [S_PLUS.id])

    def test_download_again_on_a_known_world_has_no_button_either(self):
        from sharever_connect.views.mod_picker import ModPicker
        picker = ModPicker(search=False)
        self.addCleanup(picker.deleteLater)
        picker.set_mods((("55555", "Gone mod", True),))
        tab = SimpleNamespace(picker=picker, can_edit=True, world_id="w1",
                              source=("web", {"worldId": "w1", "name": "Ragnarok Trio"}))
        ctx = SimpleNamespace(client_mods=SimpleNamespace(sync=object()), hosting=None)
        panel = mods_doctor.DoctorPanel(mods_doctor.WorldTabSubject(tab, ctx), self.api,
                                        lambda t, b="": self.toasts.append((t, b)), allowance=self.allowance)
        self.addCleanup(panel.deleteLater)
        self.damaged(panel, title="Gone mod")   # Steam still has it: only Steam can get its files again
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        self.assertIsNone(card.fix)
        self.assertEqual(card.note.text(), mods_ai.GET_AGAIN)
        self.assertEqual([m[0] for m in picker.value()], ["55555"], "the world's list is not changed")

    def test_a_worlds_fix_becomes_an_unsaved_change_in_its_mods_tab(self):
        from sharever_connect.views.mod_picker import ModPicker
        picker = ModPicker(search=False)
        picker.set_mods((("731604991", "Structures Plus (S+)", True), ("839162288", "Primal Fear", True)))
        tab = SimpleNamespace(picker=picker, can_edit=True, source=("web", {"worldId": "w", "name": "Ragnarok Trio",
                                                                             "mapId": "Ragnarok"}))
        subject = mods_doctor.WorldTabSubject(tab)
        self.assertEqual((subject.name, subject.map_id), ("Ragnarok Trio", "Ragnarok"))
        panel = mods_doctor.DoctorPanel(subject, self.api, lambda t, b="": self.toasts.append((t, b)),
                                        allowance=self.allowance)
        self.addCleanup(panel.deleteLater)   # Qt deletes it, like the helper's panels: not Python's collector
        self.assertEqual(self.doctor_calls()[-1]["mapId"], "Ragnarok")
        card, = [c for c in panel.cards if isinstance(c, mods_doctor.FindingCard)]
        with self.accept():
            card.fix.click()
        self.assertEqual([m[0] for m in picker.value()], ["731604991", "893735676", "839162288"])
        self.assertIn("press Save changes", self.toasts[-1][1])
        self.assertNotIn("modlists/save", [path for path, _ in self.server.calls])


class WorldTabHookTests(DoctorTestCase):
    def tab(self, live=True):
        from sharever_connect.views.world_mods import WorldModsTab
        from tests.test_world_settings_tab import WORLD, FakeSocial
        social = FakeSocial({"worlds/get": ({"worldId": WORLD, "revision": 5, "role": "owner", "canEdit": True,
                                             "mods": [{"id": "839162288", "label": "Primal Fear", "enabled": True}]},
                                            None, None)})
        server = self.server

        class Menu:
            ctx = SimpleNamespace(social=SimpleNamespace(
                features=SimpleNamespace(has=lambda name: live and name == "modlists"),
                client=SimpleNamespace(mods_post=server.post)))

            def call(self, *args):
                return social.call(*args)

        tab = WorldModsTab(("web", {"worldId": WORLD, "name": "Ragnarok Trio"}), Menu().call,
                           lambda *a: self.toasts.append(a))
        self.addCleanup(tab.close)
        return tab

    def test_check_mods_opens_the_doctor_on_the_worlds_own_mods(self):
        tab = self.tab()
        self.assertTrue(tab.doctor.isVisibleTo(tab))
        self.assertEqual(tab.doctor.text(), "Check mods")
        shown = []
        with mock.patch.object(mods_doctor.DoctorDialog, "exec", lambda dialog: shown.append(dialog)):
            tab.doctor.click()
        self.assertEqual(shown[0].panel.subject.where, "world")
        call, = self.doctor_calls()
        self.assertEqual(([m["id"] for m in call["mods"]], call["ai"]), (["839162288"], False))

    def test_the_dialogs_scroll_is_part_of_the_dialog_not_a_darker_well(self):
        """22 Dec (shot 10): the scroll under the header showed a darker rectangle (the window's colour) inside the
        dialog, its content flush against its edges. Now it is the dialog's own colour and the content keeps clear
        of the scroll bar."""
        from PySide6.QtCore import QPoint

        from sharever_connect.theme import color
        tab = self.tab()
        shown = []
        with mock.patch.object(mods_doctor.DoctorDialog, "exec", lambda dialog: shown.append(dialog)):
            tab.doctor.click()
        dialog = shown[0]
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)   # a modal dialog left open blocks the next tests' mouse
        dialog.show()
        dialog.arrival.finish()
        for _ in range(3):
            APP.processEvents()
        scroll = dialog.scroll
        viewport = scroll.viewport()
        picture = dialog.grab().toImage()
        # A spot of the scroll with nothing on it: right of the meta line, at its top
        spot = viewport.mapTo(dialog, QPoint(viewport.width() - 30, 2))
        self.assertEqual(picture.pixelColor(spot).name(), color("dialog").name(), "the dialog's own colour")
        right = dialog.panel.mapTo(viewport, dialog.panel.rect().topRight()).x()
        self.assertLessEqual(right, viewport.width() - mods_doctor.SCROLL_ROOM, "clear of the scroll bar")

    def test_before_sharever_app_has_it_the_button_only_says_so(self):
        tab = self.tab(live=False)
        tab.doctor.click()
        self.assertEqual(self.doctor_calls(), [])
        self.assertEqual(self.toasts[-1][0], "Mod Doctor isn’t ready yet")


class AscendantTests(DoctorTestCase):
    def test_all_16_mods_of_the_ascendant_pack_are_accounted_for(self):
        gus = (HERE / "fixtures_ascendant_gus.ini").read_text(encoding="utf-8")
        game = (HERE / "fixtures_ascendant_game.ini").read_text(encoding="utf-8")
        profile = profiles.read("", gus + "\n" + game)
        entries = [ModEntry(mod_id, title or "", True) for mod_id, title, *_ in profile.mods]
        panel = self.doctor(mods=entries)
        groups = mods_ai.group(panel.result, panel.checked_mods)
        named = {mod_id for finding in groups.findings for mod_id in finding.mod_ids}
        self.assertLessEqual({entry.id for entry in entries}, named | set(groups.clean) | set(groups.unknown),
                             "every mod has a label")
        self.assertEqual(self.server.used["doctor"], 0)



class SourceLinkTests(unittest.TestCase):
    def test_a_source_shows_its_host_and_one_that_hides_it_is_dropped(self):
        from sharever_connect.mods_api import Source
        good = Source("Steam Workshop", "https://www.SteamCommunity.com/sharedfiles/filedetails/?id=1", 1, "")
        tricky = Source("Steam Workshop", "https://a.com@b.com/x", 1, "")
        plain = Source("Wiki", "http://ark.wiki.gg/x", 3, "")
        no_host = Source("Odd", "https:///x", 3, "")
        sources = mods_doctor.Sources([good, tricky, plain, no_host])
        self.addCleanup(sources.deleteLater)
        self.assertEqual([link.text() for link in sources.links], ["Steam Workshop · steamcommunity.com"])
        self.assertEqual(sources.links[0].accessibleName(), "Open Steam Workshop · steamcommunity.com")
        self.assertEqual(mods_doctor.source_host("https://a.com@b.com/x"), "")
        opened = []
        with mock.patch.object(mods_doctor.QDesktopServices, "openUrl", opened.append):
            mods_doctor.open_source("https://a.com@b.com/x")
            mods_doctor.open_source(good.url)
        self.assertEqual([url.host() for url in opened], ["www.steamcommunity.com"])

class WordsTests(unittest.TestCase):
    def test_no_page_words_use_we_or_i(self):
        import re
        texts = [mods_doctor.TITLE, mods_doctor.AI_NOTE, mods_doctor.FREE, mods_doctor.NOT_LIVE, mods_doctor.NO_MODS,
                 mods_doctor.CLEAN_LINE, mods_doctor.UNKNOWN_LINE,
                 mods_doctor.LOG_SENT, mods_doctor.DEEP_DOES, *mods_doctor.ERRORS.values()]
        for text in texts:
            self.assertIsNone(re.search(r"\b(we|our|us|I|me)\b", text), text)


@unittest.skipUnless(os.environ.get("MODS_SHOTS"), "screenshots on request")
class Screenshots(DoctorTestCase):
    def test_screenshots(self):
        folder = os.environ["MODS_SHOTS"]
        panel = self.doctor(mods=(S_PLUS, PRIMAL, STORAGE, SPY, ModEntry("55555", "Primal Fear Unofficial Extras")))
        panel.ai_button.click()
        from PySide6.QtWidgets import QScrollArea
        holder = QScrollArea()
        holder.setWidgetResizable(True)
        holder.setWidget(panel)
        holder.resize(1100, 1500)
        self.keep = holder
        holder.show()
        for _ in range(5):
            APP.processEvents()
        panel.grab().save(os.path.join(folder, "doctor.png"))
        plan = mods_ai.plan(mods_api.Fix("reorder", ("839162288", "731604991"), (), (PRIMAL.id, S_PLUS.id, STORAGE.id)),
                            (S_PLUS, PRIMAL, STORAGE))
        dialog = mods_doctor.FixDialog(None, plan, mods_ai.names((S_PLUS, PRIMAL, STORAGE)))
        dialog.show()
        APP.processEvents()
        dialog.grab().save(os.path.join(folder, "fix-order.png"))
        dialog.hide()
        plan = mods_ai.plan(mods_api.Fix("disable", ("1609138312",)), (S_PLUS, PRIMAL, STORAGE))
        dialog = mods_doctor.FixDialog(None, plan, mods_ai.names((S_PLUS, PRIMAL, STORAGE)))
        dialog.show()
        APP.processEvents()
        dialog.grab().save(os.path.join(folder, "fix-disable.png"))
        dialog.hide()
        dialog = mods_doctor.LogDialog(None, "[21:40:12] Mod 1999447172: file missing C:\\Users\\Bence\\x.mod\n"
                                             "[21:40:13] Bence joined this ARK!\n[21:40:14] Shutting down")
        dialog.show()
        APP.processEvents()
        dialog.grab().save(os.path.join(folder, "server-log.png"))
        dialog.hide()


if __name__ == "__main__":
    unittest.main()
