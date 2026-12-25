"""build27's AI changes (web f7b4b71 + 4f3e860), against the local fake of sharever.app. Every new field is
optional: a server before it sends none, and the screens are as they were.

* mods/build and mods/doctor may say ``partial``: a calm line, never an error, and everything that came stays.
* The Builder's ``suggestions`` are the buttons under the chat, always the last answer's own (24 Dec: with none,
  only what the pack itself asks for, test_builder_suggestions); ``points`` may be only what changed, or empty.
* Mod Doctor sends what the checked world, list or profile sets (``settings``), a fix of kind "setting" shows
  Open setting (never "Add what is missing…") and opens those settings where they are changed, and a check
  that takes 15 s says Still working….

Nothing real is called."""

import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QWidget

from sharever_connect import mods_ai, mods_api
from sharever_connect.layouts import widget_at
from sharever_connect.mods_api import Finding, ModEntry, ModsError, Settings
from sharever_connect.views import create_world, mods_builder, mods_doctor, settings_editor
from tests.fake_mods_server import FakeModsServer
from tests.test_mods_builder import BuilderTestCase
from tests.test_mods_doctor import APP, PRIMAL, S_PLUS, DoctorTestCase
from tests.test_mods_lists_boards import Boards

del APP   # made by test_mods_doctor
INI = "[ServerSettings]\nXPMultiplier=2\nTamingSpeedMultiplier=3\n"
UNKNOWN_KEY = "SomeModOnlySetting"


def finding_doc(**fix):
    return {"label": "possible_issue", "origin": "rules", "modIds": [PRIMAL.id], "title": "A setting is in the way",
            "detail": "", "fix": fix or None, "sources": []}


def setting_finding(*keys):
    return Finding.read(finding_doc(kind="setting", modIds=[], settingKeys=list(keys)))


def capture(timers):
    """QTimer.singleShot for a test: nothing runs by itself; (ms, run) is kept."""
    return lambda *args: timers.append((args[0], args[-1]))


# The wire -----------------------------------------------------------------------------------------------------------
class Wire(unittest.TestCase):
    def test_suggestions_are_one_line_of_plain_text_each_once_three_at_most(self):
        read = mods_api.read_suggestions
        self.assertEqual(read(["Add a map mod", "Fewer   mods\nplease", "", "   ", "add a MAP mod", 7, None,
                               "x" * 60, "A fourth"]),
                         ("Add a map mod", "Fewer mods please", "A fourth"), "one that is too long is left out, not cut")
        self.assertEqual(read(["x" * 40, "y" * 41, "z " * 200, "  a   " + "b" * 38]), ("x" * 40, "a " + "b" * 38),
                         "measured once it is clean")
        self.assertEqual(read(["Hard\u202eer", "<b>Bold</b>"]), ("Harder", "<b>Bold</b>"))
        for odd in (None, "Fewer mods", 3, {"a": 1}, []):
            self.assertEqual(read(odd), (), odd)

    def test_a_setting_fix_reads_its_keys(self):
        fix = setting_finding("XPMultiplier", "XPMultiplier", " MaxPlayers ", "", 5, "x" * 161, "Bad\x00Key").fix
        self.assertEqual(fix.kind, "setting")
        self.assertEqual(fix.setting_keys, ("XPMultiplier", "MaxPlayers", "BadKey"))
        self.assertEqual(setting_finding().fix.setting_keys, ())
        self.assertEqual(Finding.read(finding_doc(kind="setting", settingKeys="XPMultiplier")).fix.setting_keys, ())
        self.assertEqual(len(setting_finding(*(f"Key{n}" for n in range(50))).fix.setting_keys),
                         mods_api.SETTING_KEYS_MAX)

    def test_only_a_setting_fix_has_keys_and_older_code_builds_a_fix_without(self):
        self.assertEqual(Finding.read(finding_doc(kind="add", modIds=[S_PLUS.id],
                                                  settingKeys=["XPMultiplier"])).fix.setting_keys, ())
        self.assertEqual(mods_api.Fix("remove", (PRIMAL.id,)).setting_keys, ())
        self.assertIn("setting", mods_api.FIX_KINDS)

    def test_a_setting_fix_never_gets_a_fix_button(self):
        self.assertIsNone(mods_ai.fix_button(setting_finding("XPMultiplier").fix))
        self.assertEqual(mods_ai.SETTING_BUTTON[0], "Open setting")

    def test_the_request_takes_settings_inside_its_bounds(self):
        body = {"gameId": "ark_se", "mods": [PRIMAL.to_json()]}
        ok = mods_api.valid_request
        self.assertTrue(ok("mods/doctor", body))
        self.assertTrue(ok("mods/doctor", {**body, "settings": {}}))
        self.assertTrue(ok("mods/doctor", {**body, "settings": {"XPMultiplier": 2.5, "serverPVE": True,
                                                                  "MaxPlayers": 20, "Message": "x" * 500}}))
        self.assertTrue(ok("mods/doctor", {**body, "settings": {f"K{n}": n for n in range(400)}}))
        for bad in ({f"K{n}": n for n in range(401)}, {"": 1}, {"k" * 161: 1}, {"Message": "x" * 501},
                    {"A": None}, {"A": [1]}, {"A": {"b": 1}}, [], "XPMultiplier=2"):
            self.assertFalse(ok("mods/doctor", {**body, "settings": bad}), repr(bad)[:60])

    def test_settings_are_cleaned_before_they_go(self):
        clean = mods_api.doctor_settings
        self.assertEqual(clean({"XPMultiplier": 2.0, "serverPVE": True, "MaxPlayers": 20, "Motd": "Hi",
                                "ServerPassword": "secret", "ServerAdminPassword": "x", "RCONPort": 27020,
                                "SpectatorPassword": "y", "MyModPassword": "z", "Long": "x" * 501, "Nothing": None,
                                "Rows": [1], "": 1, "k" * 161: 1, 5: 1, "Nan": float("nan")}),
                         {"XPMultiplier": 2.0, "serverPVE": True, "MaxPlayers": 20, "Motd": "Hi"})
        self.assertEqual(clean({}), {}, "a profile that sets nothing: everything at ARK's default")
        self.assertIsNone(clean(None), "no settings (a mod list)")
        self.assertIsNone(clean("XPMultiplier=2"))
        self.assertIsNone(clean({f"K{n}": n for n in range(401)}), "never a part of them")

    def test_empty_points_leave_only_the_summary(self):
        answer = mods_api.read_answer({"summary": "Nothing else changed.", "points": []}, "Nothing else changed.")
        self.assertTrue(answer.structured)
        self.assertEqual((answer.summary, answer.points, answer.blocks), ("Nothing else changed.", (), ()))
        one = mods_api.read_answer({"summary": "One swap.", "points": ["Swapped the spyglass."]})
        self.assertEqual(one.points, ("Swapped the spyglass.",))


class Requests(unittest.TestCase):
    def setUp(self):
        self.server = FakeModsServer()
        self.api = mods_api.ModsApi(self.server.post)

    def bodies(self):
        return [body for path, body in self.server.calls if path == "mods/doctor"]

    def test_the_settings_go_with_the_check_only_when_there_are_some(self):
        self.api.doctor([PRIMAL], ai=False)
        self.assertNotIn("settings", self.bodies()[-1])
        self.api.doctor([PRIMAL], ai=False, settings={"XPMultiplier": 2.0, "ServerPassword": "secret"})
        self.assertEqual(self.bodies()[-1]["settings"], {"XPMultiplier": 2.0})
        self.api.doctor([PRIMAL], ai=False, settings={})
        self.assertEqual(self.bodies()[-1]["settings"], {})

    def test_the_fake_refuses_settings_outside_the_bounds(self):
        body = {"gameId": "ark_se", "mods": [PRIMAL.to_json()], "ai": False}
        for bad in ({f"K{n}": n for n in range(401)}, {"k" * 161: 1}, {"A": "x" * 501}, {"A": None}, ["A"]):
            with self.assertRaises(ModsError) as caught:
                self.server.post("mods/doctor", {**body, "settings": bad})
            self.assertEqual((caught.exception.code, caught.exception.field), ("invalid_request", "settings"))

    def test_a_server_before_it_is_asked_again_without_them_and_not_sent_them_again(self):
        self.server.doctor_settings_live = False
        result = self.api.doctor([PRIMAL], ai=False, settings={"XPMultiplier": 2.0})
        self.assertEqual(result.ai, "skipped")
        first, second = self.bodies()
        self.assertIn("settings", first)
        self.assertNotIn("settings", second)
        self.api.doctor([PRIMAL], ai=False, settings={"XPMultiplier": 2.0})
        self.assertEqual(len(self.bodies()), 3)
        self.assertNotIn("settings", self.bodies()[-1])

    def test_another_refusal_is_not_asked_again(self):
        self.server.fail["mods/doctor"] = (400, {"error": "invalid_request", "field": "mods"})
        with self.assertRaises(ModsError):
            self.api.doctor([PRIMAL], ai=False, settings={"XPMultiplier": 2.0})
        self.assertEqual(len(self.bodies()), 1)
        self.assertFalse(self.api.settings_refused)

    def test_settings_that_would_not_fit_the_body_are_left_out_whole(self):
        big = {f"Key{n:03d}": "x" * 400 for n in range(300)}
        self.api.doctor([PRIMAL], ai=False, settings=big)
        self.assertNotIn("settings", self.bodies()[-1])

    def test_partial_is_read_on_both_routes_and_only_when_true(self):
        self.assertFalse(self.api.doctor([PRIMAL], ai=False).partial, "a server before it")
        self.server.doctor_partial = True
        self.assertTrue(self.api.doctor([PRIMAL], ai=False).partial)
        talk = mods_api.Conversation()
        self.assertFalse(self.api.build(talk, "A small pack", brief={}).partial)
        self.server.build_partial = True
        reply = self.api.build(talk, "Smaller", brief={})
        self.assertTrue(reply.partial)
        self.assertIsNotNone(reply.pack, "what came is kept")
        self.server.build_partial = False
        for odd in ("true", 1, None):
            self.server.build_answer = lambda body, odd=odd: {"reply": "Hi", "partial": odd}
            self.assertFalse(self.api.build(talk, "Again", brief={}).partial, odd)

    def test_the_fake_sends_suggestions_points_and_a_setting_finding(self):
        self.server.build_structured = True
        self.server.build_suggestions = ["Add a map mod", "Fewer mods"]
        self.server.build_points = []
        reply = self.api.build(mods_api.Conversation(), "A small pack", brief={})
        self.assertEqual(reply.suggestions, ("Add a map mod", "Fewer mods"))
        self.assertEqual(reply.answer.points, ())
        self.server.doctor_setting_keys = ["XPMultiplier"]
        found = self.api.doctor([PRIMAL, ModEntry("893735676", "ARK Eternal")], ai=False).findings
        self.assertEqual([item.fix.setting_keys for item in found if item.fix.kind == "setting"],
                         [("XPMultiplier",)])


# The Builder --------------------------------------------------------------------------------------------------------
class Builder(BuilderTestCase):
    def setUp(self):
        super().setUp()
        self.server = FakeModsServer()   # the shared fake's own answer, with build27's fields
        self.api = mods_api.ModsApi(self.server.post)

    def started(self):
        panel = self.builder()
        panel.start_button.click()
        return panel

    @staticmethod
    def said(panel):
        return [control.words for control in panel.suggestion_buttons]

    def bubble(self, panel):
        return panel.findChildren(mods_builder.AnswerBubble)[-1]

    def test_without_suggestions_there_are_none_and_no_gap(self):
        panel = self.started()
        self.assertEqual(self.said(panel), [], "never the fixed three after an answer (24 Dec)")
        self.assertFalse(panel.suggestions.isVisibleTo(panel))
        self.server.build_suggestions = []
        panel.input.setText("Smaller")
        panel.send_button.click()
        self.assertEqual(self.said(panel), [], "an empty list is none")
        self.assertFalse(panel.suggestions.isVisibleTo(panel))

    def test_the_answers_suggestions_take_their_place_and_change_every_turn(self):
        turns = iter((["Add a map mod", "Fewer   mods\nplease", "", "add a map mod", "S+ & more", "A fourth"],
                      ["Easier taming"], None))
        self.server.build_suggestions = lambda body: next(turns)
        panel = self.started()
        self.assertEqual(self.said(panel), ["Add a map mod", "Fewer mods please", "S+ & more"])
        shown = panel.suggestion_buttons
        self.assertEqual(shown[2].text(), "S+ & more", "the & shows as written, never as a shortcut mark")
        self.assertEqual(shown[2].accessibleName(), "S+ & more")
        for control in shown:
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(panel.suggestion_flow.count(), 3)
        panel.input.setText("Smaller")
        panel.send_button.click()
        self.assertEqual(self.said(panel), ["Easier taming"])
        self.assertEqual(panel.suggestion_flow.count(), 1, "the ones before are gone")
        panel.input.setText("Again")
        panel.send_button.click()
        self.assertEqual(self.said(panel), [], "none this turn: not the older answer's")

    def test_a_click_on_a_suggestion_sends_it_at_once(self):
        self.server.build_suggestions = ["Add a map mod"]
        panel = self.started()
        panel.suggestion_buttons[0].click()
        self.assertEqual(len(self.builds()), 2, "sent with the click")
        self.assertEqual(self.builds()[-1]["message"], "Add a map mod")
        self.assertEqual(panel.input.text(), "")

    def test_one_of_the_packs_own_is_sent_the_same_way(self):
        panel = self.started()
        panel.show_suggestions((mods_ai.SAY_SMALLER,))
        panel.suggestion_buttons[0].click()
        self.assertEqual(self.builds()[-1]["message"], mods_ai.SAY_SMALLER)
        self.assertEqual(panel.input.text(), "")

    def test_a_suggestion_waits_in_the_box_while_an_answer_is_on_its_way(self):
        self.server.build_suggestions = ["Add a map mod"]
        panel = self.started()
        panel.busy = True
        panel.suggestion_buttons[0].click()
        self.assertEqual(len(self.builds()), 1, "one message at a time")
        self.assertEqual(panel.input.text(), "Add a map mod", "kept, never lost")

    def test_start_over_brings_the_fixed_ones_back(self):
        self.server.build_suggestions = ["Add a map mod"]
        panel = self.started()
        panel.start_over()
        self.assertEqual(self.said(panel), list(mods_builder.SUGGESTIONS))
        self.assertTrue(panel.partial_line.isHidden())

    def test_a_partial_answer_says_so_calmly_and_keeps_what_came(self):
        self.server.build_partial = True
        panel = self.started()
        self.assertTrue(panel.partial_line.isVisibleTo(panel))
        self.assertEqual(panel.partial_line.text(), "Partly done · research continues in the background")
        self.assertEqual(panel.partial_line.words.property("role"), "small", "a note's grey, not a warning's")
        self.assertEqual(panel.partial_line.words.textFormat(), Qt.TextFormat.PlainText)
        self.assertTrue(panel.failed_row.isHidden(), "not an error")
        self.assertTrue(panel.problem.isHidden())
        self.assertIsNotNone(panel.pack)
        self.assertEqual(panel.pack_line.text().split(" · ")[0], "1 mod")
        self.server.build_partial = False
        panel.input.setText("Smaller")
        panel.send_button.click()
        self.assertTrue(panel.partial_line.isHidden(), "the next answer was whole")

    def test_a_whole_answer_has_no_partial_line(self):
        panel = self.started()
        self.assertTrue(panel.partial_line.isHidden())

    def test_empty_points_show_no_points_and_no_empty_heading(self):
        self.server.build_structured = True
        self.server.build_points = []
        panel = self.started()
        bubble = self.bubble(panel)
        self.assertEqual(bubble.points, [])
        self.assertEqual(bubble.texts, [])
        self.assertEqual(bubble.summary.text(), "A small, safe start: 1 core mod and 2 optional ones.")
        labels = [item.text() for item in bubble.findChildren(QLabel) if item.text()]
        self.assertFalse(any(text.strip().lower().startswith("points") for text in labels))

    def test_points_may_be_only_what_changed(self):
        self.server.build_structured = True
        self.server.build_points = ["Swapped the spyglass for a lighter one."]
        panel = self.started()
        self.assertEqual([part.text() for part in self.bubble(panel).points],
                         ["Swapped the spyglass for a lighter one."])


# Mod Doctor ---------------------------------------------------------------------------------------------------------
class Held:
    """read_later for a test: the answer waits until the test lets it come."""

    def __init__(self):
        self.jobs = []

    def __call__(self, owner, key, work, done):
        self.jobs.append((work, done))

    def answer(self):
        work, done = self.jobs.pop(0)
        done(work())


class Doctor(DoctorTestCase):
    def cards(self, panel):
        return [card for card in panel.cards if isinstance(card, mods_doctor.FindingCard)]

    def profile(self, **extra):
        made = self.api.save(name="Island rules", kind="world", mods=[PRIMAL, ModEntry("893735676", "ARK Eternal")],
                             settings=Settings(ini=INI, map_id="TheIsland"), **extra)
        return self.api.get(made.id)

    def panel(self, subject, **extra):
        panel = mods_doctor.DoctorPanel(subject, self.api, lambda t, b="": self.toasts.append((t, b)),
                                        allowance=self.allowance, **extra)
        panel.resize(1000, 900)
        self.addCleanup(panel.deleteLater)
        return panel

    def test_a_partial_check_says_so_calmly_and_keeps_every_finding(self):
        self.server.doctor_partial = True
        panel = self.doctor(mods=(PRIMAL, S_PLUS))
        self.assertFalse(panel.partial_line.isHidden())
        self.assertEqual(panel.partial_line.text(), "Partly done · research continues in the background")
        self.assertEqual(panel.partial_line.words.property("role"), "small")
        self.assertTrue(panel.notice.isHidden(), "not a warning")
        self.assertTrue(panel.status.isHidden())
        self.assertTrue(panel.retry.isHidden())
        self.assertEqual([card.title.text() for card in self.cards(panel)], ["Needs another mod"])
        self.server.doctor_partial = False
        panel.check_rules()
        self.assertTrue(panel.partial_line.isHidden(), "the next check was whole")

    def test_a_whole_check_has_no_partial_line(self):
        self.assertTrue(self.doctor().partial_line.isHidden())

    def test_a_profiles_settings_go_with_each_check(self):
        panel = self.panel(mods_doctor.ListSubject(self.api, self.profile()))
        self.assertEqual(self.doctor_calls()[-1]["settings"], {"XPMultiplier": 2.0, "TamingSpeedMultiplier": 3.0})
        panel.check_ai()
        self.assertEqual(self.doctor_calls()[-1]["settings"], {"XPMultiplier": 2.0, "TamingSpeedMultiplier": 3.0})
        self.assertIs(self.doctor_calls()[-1]["ai"], True)

    def test_a_mod_list_sends_no_settings(self):
        self.doctor()
        self.assertNotIn("settings", self.doctor_calls()[-1])

    def test_a_worlds_settings_go_with_its_check_never_a_password(self):
        from sharever_connect.views.mod_picker import ModPicker
        picker = ModPicker(search=False)
        picker.set_mods(((PRIMAL.id, "Primal Fear", True),))
        tab = SimpleNamespace(picker=picker, can_edit=True, source=("web", {"worldId": "w", "name": "Trio"}),
                              settings={"XPMultiplier": 3.0, "serverPVE": True, "ServerPassword": "secret"})
        subject = mods_doctor.WorldTabSubject(tab)
        self.assertFalse(subject.shows_settings, "no world page round this tab")
        self.panel(subject)
        self.assertEqual(self.doctor_calls()[-1]["settings"], {"XPMultiplier": 3.0, "serverPVE": True})
        tab.settings = None
        self.panel(mods_doctor.WorldTabSubject(tab))
        self.assertNotIn("settings", self.doctor_calls()[-1], "not read yet: nothing is guessed")

    def test_a_setting_finding_shows_open_setting_and_never_add_what_is_missing(self):
        card = mods_doctor.FindingCard(setting_finding("XPMultiplier"), {}, lambda f: None, on_setting=lambda f: None)
        self.addCleanup(card.deleteLater)
        self.assertEqual(card.setting.text(), "Open setting")
        self.assertFalse(card.setting.icon().isNull(), "an icon with its words")
        self.assertEqual(card.setting.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertIsNone(card.fix, "no Add what is missing…")
        self.assertIsNone(card.show_row)
        texts = [control.text() for control in card.findChildren(mods_doctor.QWidget) if hasattr(control, "text")
                 and callable(control.text)]
        self.assertNotIn("Add what is missing…", texts)

    def test_no_button_where_the_subject_has_no_settings_to_open(self):
        self.server.doctor_setting_keys = ["XPMultiplier"]
        panel = self.doctor()   # a mod list opened from its card: no settings page behind it
        card = next(card for card in self.cards(panel) if card.finding.fix.kind == "setting")
        self.assertIsNone(card.setting)
        self.assertIsNone(card.fix)
        other = mods_doctor.FindingCard(Finding.read(finding_doc(kind="add", modIds=[S_PLUS.id])), {},
                                        lambda f: None, on_setting=lambda f: None)
        self.addCleanup(other.deleteLater)
        self.assertIsNone(other.setting, "only a setting fix has it")
        self.assertEqual(other.fix.text(), "Add what is missing…")

    def test_a_slow_check_says_still_working_after_fifteen_seconds(self):
        held, clock = Held(), [1000.0]
        with mock.patch.object(mods_doctor, "read_later", held):
            panel = self.panel(mods_doctor.ListSubject(self.api, self.profile()), clock=lambda: clock[0],
                               start=False)
            held.jobs.clear()   # the free read of today's allowance
            self.assertFalse(panel.slow_timer.isActive(), "it ticks only while a check is out")
            panel.check_rules()
            self.assertTrue(panel.slow_timer.isActive())
            self.assertEqual(panel.slow_timer.interval(), 1000)
            self.assertTrue(panel.still_working.isHidden())
            clock[0] += 14
            panel.slow_timer.timeout.emit()
            self.assertTrue(panel.still_working.isHidden(), "not yet")
            clock[0] += 1
            panel.slow_timer.timeout.emit()
            self.assertFalse(panel.still_working.isHidden())
            self.assertEqual(panel.still_working.text(), "Still working…")
            self.assertEqual(mods_builder.STILL_WORKING, panel.still_working.text(), "the Builder's own words")
            self.assertEqual(mods_builder.SLOW_AFTER, 15)
            held.answer()
        self.assertTrue(panel.still_working.isHidden())
        self.assertFalse(panel.slow_timer.isActive())
        self.assertIsNotNone(panel.result)

    def test_a_check_that_fails_stops_waiting_too(self):
        held, clock = Held(), [0.0]
        with mock.patch.object(mods_doctor, "read_later", held):
            panel = self.panel(mods_doctor.ListSubject(self.api, self.profile()), clock=lambda: clock[0],
                               start=False)
            held.jobs.clear()
            panel.check_rules()
            clock[0] += 20
            panel.slow_timer.timeout.emit()
            self.assertFalse(panel.still_working.isHidden())
            self.server.offline = True
            held.answer()
        self.assertTrue(panel.still_working.isHidden())
        self.assertFalse(panel.slow_timer.isActive())
        self.assertFalse(panel.retry.isHidden())


class OpenSettingOnAProfile(Boards):
    """Open setting from a profile's own Check list: back to its page, at its settings editor."""

    def opened(self, mine=True):
        made, screen = self.open_mine(name="Island rules", mods=(S_PLUS, PRIMAL), kind="world",
                                      settings=Settings(ini=INI, map_id="TheIsland"))
        self.back = []
        subject = mods_doctor.ListSubject(self.api, screen.full, screen=screen, back=lambda: self.back.append(True))
        return screen, subject

    def press(self, subject, *keys):
        result = SimpleNamespace(mods=(), findings=())
        panel = SimpleNamespace(busy=None, subject=subject, result=result, window=lambda: None, old_card=lambda _f: False)
        panel.subject_call = lambda name, *args, default=None: getattr(subject, name)(*args)
        timers = []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            went = mods_doctor.DoctorPanel.open_setting(panel, setting_finding(*keys))
        return went, timers

    def test_the_settings_are_lit_in_the_editor_and_nothing_changes(self):
        screen, subject = self.opened()
        self.assertTrue(subject.shows_settings)
        self.assertEqual(subject.settings, {"XPMultiplier": 2.0, "TamingSpeedMultiplier": 3.0})
        went, timers = self.press(subject, "xpmultiplier", "MaxPlayers", UNKNOWN_KEY)
        self.assertTrue(went)
        self.assertEqual(self.back, [True], "back to the profile's page")
        editor = screen.settings_card.editor
        self.assertEqual(editor.picked, ("XPMultiplier", "MaxPlayers"))
        self.assertEqual(editor.found_note.text(), "Only these 2 settings")
        shown = [widget_at(editor.found_layout, index) for index in range(editor.found_layout.count())]
        self.assertEqual([row.setting.key for row in shown], ["XPMultiplier", "MaxPlayers"])
        self.assertTrue(all(row.property("lit") for row in shown))
        self.assertIn("QWidget#settingEditRow", shown[0].styleSheet(), "only the row itself is lit")
        self.assertFalse(screen.dirty(), "nothing changed")
        self.assertEqual(sorted(ms for ms, _run in timers if ms), [settings_editor.HIGHLIGHT_MS])
        for _ms, run in timers:
            run()
        self.assertFalse(any(row.property("lit") for row in shown), "brief")
        self.assertEqual(shown[0].styleSheet(), "")
        self.assertTrue(editor.back_one())
        self.assertFalse(editor.simple.isHidden(), "back to the view it had")

    def test_a_setting_the_editor_does_not_have_opens_it_unlit_with_a_line(self):
        screen, subject = self.opened()
        went, _timers = self.press(subject, UNKNOWN_KEY)
        self.assertTrue(went, "the settings still open")
        self.assertEqual(self.back, [True])
        editor = screen.settings_card.editor
        self.assertEqual(editor.found_note.text(), "This setting isn’t in Connect’s editor yet.")
        self.assertEqual(editor.found_note.textFormat(), Qt.TextFormat.PlainText)
        self.assertFalse(editor.simple.isHidden(), "the view, as it was")
        self.assertFalse(any(row.property("lit") for row in editor.rows.values()))
        self.assertFalse(screen.dirty())

    def test_the_ini_view_goes_back_to_the_editor_first(self):
        screen, subject = self.opened()
        screen.settings_card.show_ini(True)
        self.press(subject, "MaxPlayers")
        self.assertFalse(screen.settings_card.ini_shown())
        self.assertEqual(screen.settings_card.editor.picked, ("MaxPlayers",))

    def test_unsaved_settings_are_what_goes_with_the_check(self):
        screen, subject = self.opened()
        screen.settings_card.texts["ini"].setPlainText("[ServerSettings]\nXPMultiplier=5\n")
        self.assertEqual(subject.settings, {"XPMultiplier": 5.0})

    def test_a_mod_list_or_a_list_without_its_page_has_nothing_to_open(self):
        made, screen = self.open_mine(mods=(S_PLUS, PRIMAL))
        subject = mods_doctor.ListSubject(self.api, screen.full, screen=screen, back=lambda: None)
        self.assertFalse(subject.shows_settings)
        self.assertIsNone(subject.settings)
        self.assertIsNone(subject.open_settings(("XPMultiplier",)))
        bare = mods_doctor.ListSubject(self.api, screen.full)
        self.assertFalse(bare.shows_settings)
        self.assertIsNone(bare.open_settings(("XPMultiplier",)))


class OpenSettingOnAWorld(DoctorTestCase):
    """Open setting from a world's Mods tab: the Doctor's dialog closes and the Settings tab opens there."""

    def settings_tab(self, answer=True):
        from sharever_connect.views.world_settings import WorldSettingsTab
        from tests.test_world_settings_tab import EDITABLE, WORLD

        class Social:
            def __init__(self):
                self.then = None

            def call(self, path, body, then, action):
                if answer:
                    then(dict(EDITABLE), None, None)
                else:
                    self.then = then
                return True

        self.social = Social()
        tab = WorldSettingsTab(("web", {"worldId": WORLD, "mapId": "TheIsland"}), self.social.call, lambda *a: None)
        tab.resize(900, 700)
        self.addCleanup(tab.deleteLater)
        return tab, dict(EDITABLE)

    def light(self, tab, *keys):
        timers = []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            return tab.highlight_settings(keys), timers

    def test_the_row_stands_alone_and_is_lit_for_a_moment(self):
        tab, _reply = self.settings_tab()
        lit, timers = self.light(tab, "maxplayers", UNKNOWN_KEY)
        self.assertEqual(lit, ("MaxPlayers",))
        row = tab.rows["MaxPlayers"]
        self.assertTrue(row.property("lit"))
        self.assertTrue(tab.found.isAncestorOf(row), "in a list of its own")
        self.assertEqual(tab.edits, {}, "nothing changed")
        self.assertFalse(tab.save.isEnabled())
        self.assertEqual([ms for ms, _run in timers if ms], [settings_editor.HIGHLIGHT_MS])
        for _ms, run in timers:
            run()
        self.assertFalse(row.property("lit"), "brief")

    def test_a_setting_the_tab_does_not_have_opens_it_unlit_with_a_line(self):
        tab, _reply = self.settings_tab()
        lit, _timers = self.light(tab, UNKNOWN_KEY, "ServerPassword")
        self.assertEqual(lit, ())
        self.assertFalse(tab.found_note.isHidden())
        self.assertEqual(tab.found_note.text(), "This setting isn’t in Connect’s editor yet.")
        self.assertFalse(any(fold[0].expanded for fold in tab.folds.values()))
        self.assertFalse(any(row.property("lit") for row in tab.rows.values()))

    def test_keys_wait_until_the_world_is_read(self):
        tab, reply = self.settings_tab(answer=False)
        lit, _timers = self.light(tab, "MaxPlayers")
        self.assertIsNone(lit)
        self.assertEqual(tab.wanted, ("MaxPlayers",))
        timers = []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            self.social.then(reply, None, None)
        self.assertIsNone(tab.wanted)
        self.assertTrue(tab.rows["MaxPlayers"].property("lit"))

    def world(self):
        """A world's page as the Mods tab sees it: a parent with the tabs, its Settings tab made when asked."""
        from sharever_connect.views.mod_picker import ModPicker
        test = self

        class Page(QWidget):
            settings_tab = None
            shown = []

            def show_tab(self, key):
                self.shown.append(key)
                if key == "settings" and self.settings_tab is None:
                    self.settings_tab, _reply = test.settings_tab()

        page = Page()
        page.shown = []
        self.addCleanup(page.deleteLater)
        tab = QWidget(page)
        tab.picker = ModPicker(search=False)
        tab.picker.set_mods(((PRIMAL.id, "Primal Fear", True), ("893735676", "ARK Eternal", True)))
        tab.can_edit, tab.source = True, ("web", {"worldId": "w", "name": "Trio"})
        tab.settings = {"XPMultiplier": 3.0}
        return page, tab

    def test_open_setting_closes_the_doctor_and_opens_the_worlds_settings_tab(self):
        page, tab = self.world()
        self.server.doctor_setting_keys = ["MaxPlayers"]
        subject = mods_doctor.WorldTabSubject(tab)
        self.assertTrue(subject.shows_settings)
        dialog = mods_doctor.DoctorDialog(page, subject, self.api)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(self.doctor_calls()[-1]["settings"], {"XPMultiplier": 3.0})
        card = next(card for card in dialog.panel.cards if isinstance(card, mods_doctor.FindingCard)
                    and card.finding.fix.kind == "setting")
        self.assertEqual(card.setting.text(), "Open setting")
        self.assertIsNone(card.fix)
        timers = []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            card.setting.click()
        self.assertEqual(page.shown, ["settings"])
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, "the Doctor is out of the way")
        self.assertTrue(page.settings_tab.rows["MaxPlayers"].property("lit"))
        self.assertEqual([m[0] for m in tab.picker.value()], [PRIMAL.id, "893735676"], "no mod changed")

    def test_the_open_settings_tab_gives_the_check_its_unsaved_values(self):
        page, tab = self.world()
        page.show_tab("settings")
        page.settings_tab.edits["MaxPlayers"] = 30
        sent = mods_api.doctor_settings(mods_doctor.WorldTabSubject(tab).settings)
        self.assertEqual(sent["MaxPlayers"], 30)
        self.assertNotIn("ServerPassword", sent)
        self.assertNotIn("XPMultiplier", sent, "the Settings tab's own, newer than what the Mods tab read")


class OpenSettingInNewWorld(unittest.TestCase):
    """New world's settings step has the same hook (its editor is the same one)."""

    def view(self):
        from tests.test_create_world import FakeSocial, Harness, discard
        harness = Harness(FakeSocial())
        self.addCleanup(discard, harness.view)
        return harness.view

    def test_how_it_plays_opens_at_the_setting(self):
        view = self.view()
        view.show_part("who")
        before = view.draft
        timers = []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            lit = view.show_settings(("MaxPlayers",))
        self.assertEqual(lit, ("MaxPlayers",))
        self.assertTrue(view.adjust.expanded)
        self.assertTrue(view.editor.rows["MaxPlayers"].property("lit"))
        self.assertEqual(view.draft, before, "nothing in the draft changed")
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            self.assertEqual(view.show_settings((UNKNOWN_KEY,)), ())
        self.assertEqual(view.editor.found_note.text(), "This setting isn’t in Connect’s editor yet.")

    def ready(self):
        view = self.view()
        view.show_part("play")
        return view

    def show(self, view, *keys):
        timers = []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            return view.show_settings(keys), timers

    def test_pve_and_family_sharing_are_their_switches(self):
        """They have no row in the editor (settings_editor.LEFT_OUT): the switch above it is where they change."""
        for key, switch in (("serverPVE", "pve"), ("AllowSharedConnections", "family"), ("serverpve", "pve"),
                            ("ALLOWSHAREDCONNECTIONS", "family")):
            with self.subTest(key):
                view = self.ready()
                view.ensure_editor().finish_simple()   # its cards come in turns of their own, no part of this
                before = view.draft
                row = getattr(view, switch).parentWidget()
                while row.objectName() != "switchRow":
                    row = row.parentWidget()
                seen = []
                with mock.patch.object(settings_editor, "reveal", seen.append):
                    lit, timers = self.show(view, key)
                    self.assertEqual(lit, (row.key,))
                    self.assertTrue(row.property("lit"))
                    self.assertIn("switchRow", row.styleSheet())
                    others = [other for other in view.switch_rows.values() if other is not row]
                    self.assertFalse(any(other.property("lit") for other in others), "only the one it named")
                    self.assertEqual(view.adjust.expanded, switch == "family", "Settings opens only for its own")
                    self.assertEqual(view.draft, before, "nothing changed")
                    self.assertEqual(sorted(ms for ms, _run in timers), [0, settings_editor.HIGHLIGHT_MS])
                    for _ms, run in timers:
                        run()
                self.assertEqual(seen, [row], "scrolled to the switch")
                self.assertFalse(row.property("lit"), "brief")
                self.assertEqual(row.styleSheet(), "")

    def test_a_switch_and_an_editor_setting_are_both_lit(self):
        view = self.ready()
        lit, _timers = self.show(view, "MaxPlayers", "serverPVE", "serverPVE")
        self.assertEqual(sorted(lit), ["MaxPlayers", "serverPVE"])
        self.assertTrue(view.switch_rows["serverpve"].property("lit"))
        self.assertFalse(view.switch_rows["allowsharedconnections"].property("lit"))
        self.assertTrue(view.adjust.expanded)
        self.assertTrue(view.editor.rows["MaxPlayers"].property("lit"))
        self.assertNotEqual(view.editor.found_note.text(), mods_ai.NOT_IN_EDITOR)

    def test_the_line_is_only_for_a_setting_that_is_truly_missing(self):
        view = self.ready()
        lit, _timers = self.show(view, "serverPVE")
        self.assertEqual(lit, ("serverPVE",))
        notes = [found.text() for found in view.findChildren(QLabel)]
        self.assertNotIn(mods_ai.NOT_IN_EDITOR, notes, "it has a switch: it isn't missing")
        lit, _timers = self.show(view, "serverPVE", UNKNOWN_KEY)
        self.assertEqual(lit, ("serverPVE",))
        self.assertTrue(view.switch_rows["serverpve"].property("lit"), "what is here is still shown")
        self.assertEqual(view.editor.found_note.text(), mods_ai.NOT_IN_EDITOR, "the other one is said to be missing")
        lit, _timers = self.show(view, "MaxPlayers")
        self.assertFalse(view.switch_rows["serverpve"].property("lit"), "the last ask's light is gone")

    def test_odd_keys_light_nothing(self):
        view = self.ready()
        lit, _timers = self.show(view, None, 5, "")
        self.assertEqual(lit, ())
        self.assertFalse(any(row.property("lit") for row in view.switch_rows.values()))


class CheckModsInNewWorld(DoctorTestCase):
    """New world's Mods card: Check mods (Beta) once it holds two mods, on the step as it stands."""

    def view(self, mods=(S_PLUS, PRIMAL)):
        from tests.test_create_world import FakeSocial, Harness, discard
        self.harness = harness = Harness(FakeSocial())
        self.addCleanup(discard, harness.view)
        harness.view.show_part("play")
        harness.view.mod_picker.set_mods(tuple((entry.id, entry.label, True) for entry in mods))
        return harness.view

    def check(self, view, live=True):
        seen = []
        with mock.patch.object(mods_doctor, "api_for", lambda ctx: self.api if live else None), \
                mock.patch.object(mods_doctor.DoctorDialog, "exec", lambda dialog: seen.append(dialog)):
            view.check_button.click()
        return seen

    def test_the_button_comes_with_the_second_mod(self):
        view = self.view(mods=())
        self.assertTrue(view.check_row.isHidden())
        view.mod_picker.set_mods(((S_PLUS.id, S_PLUS.label, True),))
        self.assertTrue(view.check_row.isHidden(), "one mod has nothing to be checked against")
        self.assertEqual(self.check(view), [], "and a call without the button opens nothing")
        self.assertEqual(self.doctor_calls(), [])
        view.mod_picker.set_mods(((S_PLUS.id, S_PLUS.label, True), (PRIMAL.id, PRIMAL.label, False)))
        self.assertFalse(view.check_row.isHidden(), "a mod switched off still counts: it is in the step")
        self.assertEqual(view.check_button.text().strip(), "Check mods")
        self.assertFalse(view.check_button.icon().isNull(), "an icon, with its word")
        self.assertEqual(view.check_button.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(view.check_beta.text(), "Beta")
        self.assertIs(view.check_beta.parentWidget(), view.check_button.parentWidget(), "the pill beside it")
        self.assertIs(view.check_row.parentWidget(), view.mod_picker.parentWidget(), "in the Mods card")
        view.mod_picker.set_mods(((S_PLUS.id, S_PLUS.label, True),))
        self.assertTrue(view.check_row.isHidden())

    def test_it_checks_the_steps_mods_with_the_steps_settings(self):
        view = self.view()
        view.pve.setChecked(False)
        view.change(edits=(("XPMultiplier", 3.0),))
        dialog, = self.check(view)
        self.assertIsInstance(dialog, mods_doctor.DoctorDialog)
        self.assertIsInstance(dialog.panel.subject, create_world.NewWorldSubject)
        call, = self.doctor_calls()
        self.assertEqual([mod["id"] for mod in call["mods"]], [S_PLUS.id, PRIMAL.id])
        self.assertIs(call["ai"], False, "opening runs the free check only")
        self.assertEqual(call["mapId"], "TheIsland")
        sent = call["settings"]
        self.assertIs(sent["serverPVE"], False, "the switch as it stands now")
        self.assertIs(sent["AllowSharedConnections"], True)
        self.assertEqual(sent["XPMultiplier"], 3.0, "a change made in Every setting")
        self.assertEqual(sent, mods_api.doctor_settings(create_world.draft_settings(view.draft)[0]),
                         "what worlds/create would send, less anything secret")
        self.assertFalse(any("password" in key.casefold() for key in sent))
        self.assertEqual(self.harness.ctx.social.calls, [], "nothing is created by a check")

    def test_the_mods_are_read_when_asked_not_when_opened(self):
        view = self.view()
        dialog, = self.check(view)
        view.mod_picker.set_mods(((PRIMAL.id, PRIMAL.label, True), (S_PLUS.id, S_PLUS.label, True)))
        view.family.setChecked(False)
        self.assertEqual([entry.id for entry in dialog.panel.subject.mods], [PRIMAL.id, S_PLUS.id])
        self.assertIs(dialog.panel.subject.settings["AllowSharedConnections"], False)

    def test_open_setting_comes_back_to_the_step_at_the_switch(self):
        view = self.view()
        self.server.doctor_setting_keys = ["serverPVE", "MaxPlayers"]
        dialog, = self.check(view)
        card = next(card for card in dialog.panel.cards if isinstance(card, mods_doctor.FindingCard)
                    and card.finding.fix.kind == "setting")
        self.assertEqual(card.setting.text(), "Open setting")
        asked = []
        shown = view.show_settings
        timers = []
        with mock.patch.object(view, "show_settings", lambda keys: asked.append(keys) or shown(keys)), \
                mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            card.setting.click()
        self.assertEqual(asked, [("serverPVE", "MaxPlayers")], "through New world's own hook")
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, "the Doctor is out of the way")
        self.assertTrue(view.switch_rows["serverpve"].property("lit"))
        self.assertTrue(view.editor.rows["MaxPlayers"].property("lit"))
        self.assertEqual([mod[0] for mod in view.mod_picker.value()], [S_PLUS.id, PRIMAL.id], "no mod changed")
        self.assertTrue(view.draft.pve, "and no setting")

    def test_a_fix_changes_the_steps_mods_and_says_when(self):
        view = self.view()
        dialog, = self.check(view)
        card = next(card for card in dialog.panel.cards if isinstance(card, mods_doctor.FindingCard)
                    and card.finding.fix.kind == "add")
        seen = []
        with mock.patch.object(mods_doctor.FixDialog, "exec",
                               lambda fix: seen.append(fix) or QDialog.DialogCode.Accepted):
            card.fix.click()
        self.assertIn(mods_ai.NEW_WHEN, repr(seen[0].plan), "not a saved world's or a list's words")
        self.assertNotIn("Save changes", repr(seen[0].plan))
        ids = [mod[0] for mod in view.mod_picker.value()]
        self.assertIn("893735676", ids)
        self.assertEqual([mod[0] for mod in view.draft.mods], ids, "the draft follows")
        self.assertEqual(self.harness.toasts[-1], ("Add", "The new world’s mods changed."))
        self.assertFalse(any(path == "modlists/save" for path, _body in self.server.calls), "no list is saved")
        self.assertEqual(self.harness.ctx.social.calls, [])

    def test_before_sharever_app_has_the_doctor_it_only_says_so(self):
        view = self.view()
        self.assertEqual(self.check(view, live=False), [])
        self.assertEqual(self.harness.toasts[-1][0], "Mod Doctor isn’t ready yet")
        self.assertEqual(self.doctor_calls(), [])

    def test_nothing_opens_while_the_world_is_being_created(self):
        view = self.view()
        view.creating = True
        self.assertEqual(self.check(view), [])
        self.assertEqual(self.doctor_calls(), [])


def game_default(key):
    """What ARK itself does with a switch's setting when no line sets it."""
    return bool(settings_editor.start_value(settings_editor.switch_settings()[key], {}))


class SwitchesOnAWorld(unittest.TestCase):
    """A world's Settings tab: PvE and Steam Family Sharing are Simple rows as every other, kept by Save changes."""

    def tab(self, update=({"revision": 4}, None, None), **reply):
        from sharever_connect.views.world_settings import WorldSettingsTab
        from tests.test_world_settings_tab import EDITABLE, WORLD, FakeSocial
        self.world = WORLD
        self.social = FakeSocial({"worlds/get": ({**EDITABLE, **reply}, None, None), "worlds/update": update})
        self.toasts = []
        tab = WorldSettingsTab(("web", {"worldId": WORLD, "mapId": "TheIsland"}), self.social.call,
                               lambda *a: self.toasts.append(a))
        tab.resize(900, 700)
        self.addCleanup(tab.deleteLater)
        return tab

    def switch(self, tab, key):
        return next(row.toggle for row in tab.simple_rows if tuple(row.row.keys) == (key,))

    def updates(self):
        return [body for path, body in self.social.calls if path == "worlds/update"]

    def test_they_show_what_the_world_has(self):
        tab = self.tab()
        pve, family = self.switch(tab, "serverPVE"), self.switch(tab, "AllowSharedConnections")
        self.assertTrue(pve.isChecked(), "the world's saved value")
        self.assertEqual(family.isChecked(), game_default("AllowSharedConnections"), "no line: the game's default")
        self.assertTrue(pve.isEnabled())
        self.assertEqual(pve.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(tab.edits, {}, "showing them changes nothing")
        self.assertFalse(tab.save.isEnabled())

    def test_a_press_is_a_change_saved_at_the_worlds_revision(self):
        tab = self.tab()
        self.switch(tab, "serverPVE").click()
        self.assertEqual(tab.edits, {"serverPVE": False})
        self.assertEqual(tab.changes.text(), "1 change not saved yet")
        self.assertEqual(self.updates(), [], "nothing goes before Save changes")
        tab.save.click()
        self.assertEqual(self.updates(), [{"worldId": self.world, "expectedRevision": 3,
                                           "settings": {"serverPVE": False}}])
        self.assertEqual(tab.revision, 4)
        self.assertEqual(tab.edits, {})
        self.assertIs(tab.base["serverPVE"], False)
        self.assertFalse(self.switch(tab, "serverPVE").isChecked(), "it stays where it was put")
        self.assertEqual(self.toasts[-1][0], "Settings saved")

    def test_family_sharing_goes_the_same_way_with_a_row_changed_beside_it(self):
        tab = self.tab()
        family = self.switch(tab, "AllowSharedConnections")
        was = family.isChecked()
        family.click()
        tab.take("MaxPlayers", 20)
        tab.save.click()
        self.assertEqual(self.updates()[-1]["settings"], {"AllowSharedConnections": not was, "MaxPlayers": 20})
        self.assertEqual(self.updates()[-1]["expectedRevision"], 3)
        self.assertNotIn("ServerPassword", self.updates()[-1]["settings"])

    def test_pressed_back_it_is_no_change(self):
        tab = self.tab()
        pve = self.switch(tab, "serverPVE")
        pve.click()
        pve.click()
        self.assertEqual(tab.edits, {})
        self.assertFalse(tab.save.isEnabled())
        tab.save_changes()
        self.assertEqual(self.updates(), [])

    def test_discard_puts_the_switch_back(self):
        tab = self.tab()
        self.switch(tab, "serverPVE").click()
        tab.discard_changes()
        self.assertTrue(self.switch(tab, "serverPVE").isChecked())
        self.assertEqual(tab.edits, {})

    def test_only_the_owner_changes_them(self):
        for reply in ({"canEdit": False}, {"role": "admin"}, {"role": "member", "canEdit": False}):
            with self.subTest(reply):
                tab = self.tab(**reply)
                pve = self.switch(tab, "serverPVE")
                self.assertFalse(pve.isEnabled(), "shown, not changed")
                self.assertTrue(pve.isChecked())
                tab.write({"serverPVE": False})
                self.assertEqual(tab.edits, {}, "a press that got through changes nothing")
                self.assertTrue(pve.isChecked())
                tab.save_changes()
                self.assertEqual(self.updates(), [])

    def test_a_stale_revision_keeps_the_press_for_the_next_save(self):
        from tests.test_world_settings_tab import STALE_REPLY
        tab = self.tab(update=STALE_REPLY)
        self.switch(tab, "serverPVE").click()
        tab.save.click()
        self.assertEqual(tab.edits, {"serverPVE": False}, "nothing was saved, nothing is lost")
        self.assertFalse(self.switch(tab, "serverPVE").isChecked())
        self.assertIs(tab.base["serverPVE"], True)

    def test_a_refused_save_keeps_it_too(self):
        tab = self.tab(update=(None, "Not allowed.", "forbidden"))
        self.switch(tab, "serverPVE").click()
        tab.save.click()
        self.assertEqual(tab.edits, {"serverPVE": False})
        self.assertEqual(self.toasts[-1][0], "Settings weren’t saved")

    def test_open_setting_lights_their_rows_not_the_missing_line(self):
        tab, timers = self.tab(), []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            lit = tab.highlight_settings(("serverpve", UNKNOWN_KEY))
        self.assertEqual(lit, ("serverPVE",))
        self.assertTrue(tab.rows["serverPVE"].property("lit"))
        self.assertNotEqual(tab.found_note.text(), mods_ai.NOT_IN_EDITOR, "it isn't missing")
        self.assertEqual(tab.edits, {}, "nothing changed")


def new_world(key):
    """What a world made from a profile that doesn't name the switch gets: New world's own start (25 Dec)."""
    from sharever_connect.ark_catalog import NEW_WORLD
    return NEW_WORLD[key] == "True"


class SwitchesOnAProfile(unittest.TestCase):
    """A profile's settings card: the same two switches, writing the profile's own INI lines."""

    def card(self, ini=INI, editable=True):
        from sharever_connect.views.mods_kinds import SettingsCard
        card = SettingsCard("world", Settings(ini=ini, map_id="TheIsland"), editable=editable)
        self.addCleanup(card.deleteLater)
        self.changes = []
        card.changed.connect(lambda: self.changes.append(True))
        return card

    def held(self, card):
        from sharever_connect.views.mods_kinds import read_settings
        value = card.value()
        return read_settings(value.ini, value.game_ini)[0]

    def test_they_show_what_the_profile_sets_else_what_a_new_world_gets(self):
        card = self.card()
        for key, toggle in card.switches.toggles.items():
            self.assertEqual(toggle.isChecked(), new_world(key), key)
            self.assertEqual(toggle.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(card.switches.toggles["serverPVE"].accessibleName(), "Players can’t attack each other for this profile")
        self.assertEqual(self.changes, [], "showing them changes nothing")
        self.assertEqual(card.value().ini, INI)
        card = self.card(INI + "serverPVE=True\nAllowSharedConnections=True\n")
        self.assertTrue(all(toggle.isChecked() for toggle in card.switches.toggles.values()))

    def test_a_press_writes_the_line_and_pressing_back_takes_it_out(self):
        for key in ("serverPVE", "AllowSharedConnections"):
            with self.subTest(key):
                card = self.card()
                toggle = card.switches.toggles[key]
                default = new_world(key)
                toggle.click()
                self.assertEqual(self.held(card)[key], not default)
                self.assertEqual(self.held(card)["XPMultiplier"], 2.0, "the other lines stay")
                self.assertEqual(len(self.changes), 1, "the profile has a change to save")
                toggle.click()
                self.assertNotIn(key, self.held(card), "the loaded profile had no such line: none is left")
                self.assertEqual(card.value().ini.replace("\r", "").strip(), INI.strip())

    def test_changed_and_put_back_the_text_is_the_loaded_one(self):
        """An empty profile kept "[ServerSettings]", and a text without a last line end got one: a change to save
        where nothing had changed."""
        texts = ("", INI.rstrip("\n"), "; notes\n\n" + INI + "\n[Other]\n", INI + "serverPVE=False")
        for text in texts:
            with self.subTest(text=text):
                card = self.card(text)
                was = card.value()
                toggle = card.switches.toggles["serverPVE"]
                toggle.click()
                self.assertNotEqual(card.value().ini, was.ini)
                toggle.click()
                self.assertEqual(card.value(), was)
                card.editor.take("HarvestAmountMultiplier", 4.0)
                self.assertIn("HarvestAmountMultiplier=4", card.value().ini)
                card.editor.take("HarvestAmountMultiplier", None)
                self.assertEqual(card.value(), was)

    def test_a_line_the_profile_had_is_rewritten_never_removed(self):
        card = self.card(INI + "serverPVE=True\n")
        toggle = card.switches.toggles["serverPVE"]
        toggle.click()
        self.assertIs(self.held(card)["serverPVE"], False)
        toggle.click()
        self.assertIs(self.held(card)["serverPVE"], True)

    def test_the_editors_next_change_keeps_the_switchs_line(self):
        card = self.card()
        key = "serverPVE"
        card.switches.toggles[key].click()
        card.editor.take("XPMultiplier", 5.0)
        held = self.held(card)
        self.assertEqual(held["XPMultiplier"], 5.0)
        self.assertEqual(held[key], not new_world(key), "the editor didn't take the switch's line for a removed one")
        card.show_ini(True)
        card.show_ini(False)
        self.assertEqual(card.switches.toggles[key].isChecked(), not new_world(key))
        self.assertEqual(self.held(card), held, "back from View as INI: the same")

    def test_a_line_typed_in_the_ini_view_moves_the_switch(self):
        card = self.card()
        card.show_ini(True)
        card.texts["ini"].setPlainText(INI + "serverPVE=%s\n" % (not new_world("serverPVE")))
        card.show_ini(False)
        self.assertEqual(card.switches.toggles["serverPVE"].isChecked(), not new_world("serverPVE"))

    def test_someone_elses_profile_has_no_switches(self):
        card = self.card(INI + "serverPVE=True\n", editable=False)
        self.assertIsNone(card.switches)
        self.assertIn("PvE: On", card.summary.text(), "what it sets is read, as before")
        timers = []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            self.assertEqual(card.highlight_settings(("serverPVE",)), ())

    def test_open_setting_lights_the_switch_not_the_missing_line(self):
        card = self.card()
        timers, seen = [], []
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)), \
                mock.patch.object(settings_editor, "reveal", seen.append):
            lit = card.highlight_settings(("AllowSharedConnections",))
            row = card.switches.rows["allowsharedconnections"]
            self.assertEqual(lit, ("AllowSharedConnections",))
            self.assertTrue(row.property("lit"))
            self.assertNotEqual(card.editor.found_note.text(), mods_ai.NOT_IN_EDITOR)
            self.assertFalse(card.editor.simple.isHidden(), "the editor stays on its view")
            for _ms, run in timers:
                run()
        self.assertEqual(seen, [row])
        self.assertFalse(row.property("lit"), "brief")
        self.assertEqual(self.changes, [], "nothing changed")
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            lit = card.highlight_settings(("serverPVE", "XPMultiplier"))
        self.assertEqual(lit, ("serverPVE", "XPMultiplier"))
        self.assertTrue(card.switches.rows["serverpve"].property("lit"))
        self.assertTrue(card.editor.rows["XPMultiplier"].property("lit"))
        with mock.patch.object(settings_editor.QTimer, "singleShot", capture(timers)):
            lit = card.highlight_settings(("serverPVE", UNKNOWN_KEY))
        self.assertEqual(lit, ("serverPVE",))
        self.assertEqual(card.editor.found_note.text(), mods_ai.NOT_IN_EDITOR, "only the one that is truly missing")


if __name__ == "__main__":
    unittest.main()
